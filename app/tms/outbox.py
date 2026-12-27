"""Idempotent write-backs (ROADMAP section 3, "Outbox").

1. The write is saved with a fresh UUID idempotency key *before* it is sent.
2. UNIQUE(conversation_id, outcome_version, action) stops a double "yes" creating two writes.
3. Every resend of the same row uses the same key.
4. On success: status done + timeline event.
5. If retries run out: the row stays pending for the background worker.
6. A changed mind gets a new outcome_version, hence a new key.
7. Before a reattempt we read the shipment; if next_attempt already matches, we skip.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid

from app.db import DB, loads, now_utc
from app.tms.client import TMSError, get_client, has_key

log = logging.getLogger("outbox")

ACTIONS = {"reattempt", "address", "payment-mode", "rto", "opt-out"}


def enqueue(db: DB, *, conversation_id: str, tenant: str, awb: str, key_ref: str, action: str,
            payload: dict, outcome_version: int) -> dict:
    assert action in ACTIONS, action
    ts = now_utc()
    with db.tx() as c:
        c.execute(
            "INSERT OR IGNORE INTO outbox (conversation_id, tenant, awb, key_ref, action, payload_json,"
            " idempotency_key, outcome_version, status, tries, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,'pending',0,?,?)",
            (conversation_id, tenant, awb, key_ref, action, json.dumps(payload, ensure_ascii=False),
             str(uuid.uuid4()), outcome_version, ts, ts),
        )
        row = c.execute(
            "SELECT * FROM outbox WHERE conversation_id=? AND outcome_version=? AND action=?",
            (conversation_id, outcome_version, action),
        ).fetchone()
    row = dict(row)
    db.add_event(tenant, awb, conversation_id, "write_queued",
                 {"action": action, "idempotency_key": row["idempotency_key"], "outcome_version": outcome_version})
    return row


def _matches_next_attempt(shipment: dict, payload: dict) -> bool:
    na = shipment.get("next_attempt")
    if not na:
        return False
    s = json.dumps(na).lower() if not isinstance(na, str) else na.lower()
    date = str(payload.get("date", "")).lower()
    slot = str(payload.get("slot", "")).lower()
    return bool(date) and date in s and (not slot or slot in s)


_send_locks: dict[int, asyncio.Lock] = {}


async def send(db: DB, row: dict) -> dict:
    """Send one outbox row (same key every time). Returns the updated row."""
    lock = _send_locks.setdefault(row["id"], asyncio.Lock())
    async with lock:
        row = db.one("SELECT * FROM outbox WHERE id=?", (row["id"],)) or row
        if row["status"] != "pending":
            return row
        if not has_key(row["key_ref"]):
            return row
        client = get_client(row["key_ref"])
        payload = loads(row["payload_json"], {})
        ctx = (row["tenant"], row["awb"], row["conversation_id"])
        key = row["idempotency_key"]

        if row["action"] == "reattempt":
            try:
                ship = await client.get_shipment(row["awb"])
                if _matches_next_attempt(ship, payload):
                    _finish(db, row, "done", {"skipped": True, "shipment": _slim(ship)})
                    db.add_event(*ctx, "write_skipped_already_booked",
                                 {"action": "reattempt", "idempotency_key": key, "next_attempt": ship.get("next_attempt")})
                    return db.one("SELECT * FROM outbox WHERE id=?", (row["id"],))
            except TMSError as e:
                log.info("pre-read of shipment failed (%s); sending anyway with same key", e.code)

        async def on_retry(n: int, why: str) -> None:
            db.ex("UPDATE outbox SET tries=tries+1, last_error=?, updated_at=? WHERE id=?", (why, now_utc(), row["id"]))
            db.add_event(*ctx, "write_retried", {"action": row["action"], "idempotency_key": key, "try": n, "error": why})

        db.ex("UPDATE outbox SET tries=tries+1, updated_at=? WHERE id=?", (now_utc(), row["id"]))
        db.add_event(*ctx, "write_tried", {"action": row["action"], "idempotency_key": key, "payload": _safe_payload(row["action"], payload)})
        try:
            resp = await client.action(row["awb"], row["action"], payload, key, on_retry=on_retry)
        except TMSError as e:
            if e.retryable:
                db.ex("UPDATE outbox SET last_error=?, updated_at=? WHERE id=?",
                      (f"{e.status} {e.code}", now_utc(), row["id"]))
                db.add_event(*ctx, "write_pending", {"action": row["action"], "idempotency_key": key, "error": f"{e.status} {e.code}"})
            else:
                db.ex("UPDATE outbox SET status='failed', last_error=?, updated_at=? WHERE id=?",
                      (f"{e.status} {e.code}: {e.message}", now_utc(), row["id"]))
                db.add_event(*ctx, "write_failed", {"action": row["action"], "idempotency_key": key,
                                                   "status": e.status, "code": e.code, "message": e.message})
        else:
            _finish(db, row, "done", resp if isinstance(resp, dict) else {"raw": resp})
            final = db.one("SELECT tries FROM outbox WHERE id=?", (row["id"],))
            db.add_event(*ctx, "write_succeeded", {"action": row["action"], "idempotency_key": key,
                                                  "tries": final["tries"] if final else None,
                                                  "tms_status": (resp or {}).get("status") if isinstance(resp, dict) else None})
        return db.one("SELECT * FROM outbox WHERE id=?", (row["id"],))


def _finish(db: DB, row: dict, status: str, resp: dict) -> None:
    db.ex("UPDATE outbox SET status=?, response_json=?, updated_at=? WHERE id=?",
          (status, json.dumps(resp, ensure_ascii=False), now_utc(), row["id"]))


def _slim(ship: dict) -> dict:
    return {k: ship.get(k) for k in ("status", "next_attempt", "opted_out")}


def _safe_payload(action: str, payload: dict) -> dict:
    # never put the raw address in the timeline
    if action == "address":
        return {"fields": sorted(payload.keys())}
    return payload


async def submit(db: DB, **kw) -> dict:
    row = enqueue(db, **kw)
    if row["status"] != "pending":
        return row
    return await send(db, row)


def cancel_pending(db: DB, conversation_id: str, reason: str = "opted_out") -> int:
    return db.ex("UPDATE outbox SET status='cancelled', last_error=?, updated_at=? "
                 "WHERE conversation_id=? AND status='pending' AND action!='opt-out'",
                 (reason, now_utc(), conversation_id))


async def retry_pending(db: DB, on_done=None) -> int:
    """Background worker body: resend pending rows with the same key."""
    rows = db.q("SELECT * FROM outbox WHERE status='pending' AND tries < 60 ORDER BY id LIMIT 20")
    n = 0
    for row in rows:
        conv = db.one("SELECT opted_out FROM conversations WHERE id=?", (row["conversation_id"],))
        if conv and conv["opted_out"] and row["action"] != "opt-out":
            cancel_pending(db, row["conversation_id"])
            continue
        new = await send(db, row)
        n += 1
        if on_done and new and new["status"] != "pending":
            await on_done(new)
    return n
