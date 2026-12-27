"""SQLite (WAL) schema and small query helpers. One process, one connection."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS shipments (
    id INTEGER PRIMARY KEY,
    tenant TEXT NOT NULL,
    awb TEXT NOT NULL,
    ndr_id TEXT,
    brand TEXT,
    reason_code TEXT,
    remark TEXT,
    attempt_no INTEGER,
    attempted_at TEXT,
    customer_json TEXT,
    address_json TEXT,
    item TEXT,
    preferred_language TEXT,
    tms_status TEXT,
    raw_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (tenant, awb)
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    awb TEXT NOT NULL,
    ndr_id TEXT,
    key_ref TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    channel TEXT NOT NULL DEFAULT 'chat',
    state TEXT NOT NULL,
    language TEXT,
    draft_json TEXT NOT NULL DEFAULT '{}',
    owner TEXT NOT NULL DEFAULT 'agent',
    outcome TEXT,
    outcome_version INTEGER NOT NULL DEFAULT 0,
    unclear_count INTEGER NOT NULL DEFAULT 0,
    needs_ops_reason TEXT,
    contacted_at TEXT,
    reminded_at TEXT,
    resolved_at TEXT,
    last_customer_at TEXT,
    last_agent_at TEXT,
    opted_out INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_conv_awb ON conversations (tenant, awb);
CREATE INDEX IF NOT EXISTS ix_conv_state ON conversations (state);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages (conversation_id, id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    tenant TEXT,
    awb TEXT,
    conversation_id TEXT,
    type TEXT NOT NULL,
    detail_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_events_awb ON events (tenant, awb, id);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    awb TEXT NOT NULL,
    key_ref TEXT NOT NULL,
    action TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    outcome_version INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    tries INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    response_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (conversation_id, outcome_version, action)
);
CREATE INDEX IF NOT EXISTS ix_outbox_status ON outbox (status);
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY,
    conversation_id TEXT,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cost_inr REAL NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS opt_outs (
    phone_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
"""


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.executescript(SCHEMA)
        self._lock = threading.RLock()

    def q(self, sql: str, args: tuple | list = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple | list = ()) -> dict | None:
        with self._lock:
            r = self.conn.execute(sql, args).fetchone()
            return dict(r) if r else None

    def ex(self, sql: str, args: tuple | list = ()) -> int:
        with self._lock:
            cur = self.conn.execute(sql, args)
            return cur.lastrowid or cur.rowcount

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    # ---- events / messages -------------------------------------------------
    def add_event(self, tenant: str | None, awb: str | None, conversation_id: str | None,
                  type_: str, detail: dict | None = None) -> None:
        self.ex(
            "INSERT INTO events (tenant, awb, conversation_id, type, detail_json, created_at) VALUES (?,?,?,?,?,?)",
            (tenant, awb, conversation_id, type_, json.dumps(detail or {}, ensure_ascii=False), now_utc()),
        )

    def add_message(self, conversation_id: str, sender: str, text: str) -> None:
        self.ex(
            "INSERT INTO messages (conversation_id, sender, text, created_at) VALUES (?,?,?,?)",
            (conversation_id, sender, text, now_utc()),
        )


_db: DB | None = None


def get_db() -> DB:
    global _db
    if _db is None:
        from app.config import settings
        _db = DB(settings.db_path)
    return _db


def set_db(db: DB) -> None:
    global _db
    _db = db


def loads(s: str | None, default: Any = None) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except ValueError:
        return default
