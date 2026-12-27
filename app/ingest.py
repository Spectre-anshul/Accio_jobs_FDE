"""Polling + webhook ingest. Upsert by ndr_id, so repeats do nothing."""
from __future__ import annotations

import logging

from app.agent.engine import Engine
from app.db import DB
from app.shipments import normalize_ndr, upsert_shipment
from app.tms.client import DEFAULT_REF, TMSError, get_client, has_key

log = logging.getLogger("ingest")


async def ingest_event(db: DB, engine: Engine, event: dict, tenant: str = DEFAULT_REF,
                       key_ref: str = DEFAULT_REF, source: str = "poll") -> bool:
    n = normalize_ndr(event)
    if not n["awb"]:
        return False
    if event.get("opted_out"):
        n["raw"]["opted_out"] = True
    ship, is_new = upsert_shipment(db, tenant, n)
    if not is_new:
        return False
    db.add_event(tenant, n["awb"], None, "ndr_ingested", {"source": source})
    open_conv = db.one("SELECT id FROM conversations WHERE tenant=? AND awb=? AND ndr_id=?", (tenant, n["awb"], n["ndr_id"]))
    if open_conv:
        return False
    if event.get("opted_out"):
        ship["raw_opted_out"] = True
    await engine.start(ship, key_ref, channel="chat")
    return True


class Poller:
    def __init__(self, db: DB, engine: Engine) -> None:
        self.db = db
        self.engine = engine
        self.newest_first: bool | None = None
        self.last_run: dict = {}

    async def run_once(self, full: bool = False) -> dict:
        if not has_key(DEFAULT_REF):
            return {"skipped": "no TMS_API_KEY"}
        client = get_client(DEFAULT_REF)
        seen = new = pages = 0

        def stop(items: list[dict]) -> bool:
            nonlocal pages
            pages += 1
            if pages == 1 and len(items) >= 2 and self.newest_first is None:
                a, b = items[0].get("attempted_at"), items[-1].get("attempted_at")
                if a and b:
                    self.newest_first = str(a) >= str(b)
            if full or not self.newest_first:
                return False
            ids = [str(i.get("ndr_id") or i.get("id")) for i in items]
            if not ids:
                return True
            q = "SELECT COUNT(*) AS n FROM shipments WHERE tenant=? AND ndr_id IN (%s)" % ",".join("?" * len(ids))
            return self.db.one(q, [DEFAULT_REF, *ids])["n"] == len(ids)

        try:
            async for ev in client.iter_open_ndrs(priority="low", stop=stop):
                seen += 1
                if await ingest_event(self.db, self.engine, ev, source="poll"):
                    new += 1
        except TMSError as e:
            log.warning("poll failed: %s", e)
            self.last_run = {"error": str(e), "seen": seen, "new": new}
            return self.last_run
        self.last_run = {"seen": seen, "new": new, "pages": pages, "newest_first": self.newest_first}
        log.info("poll: %s", self.last_run)
        return self.last_run
