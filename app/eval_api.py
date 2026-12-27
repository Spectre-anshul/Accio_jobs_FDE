"""The two evaluator hooks. Registered only when EVAL_API_ENABLED=true. No login.

The evaluator's TMS key is used for the conversation's whole life and kept in memory only.
Message responses return only after any TMS write has finished.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.shipments import normalize_ndr, upsert_shipment
from app.tms.client import TMSError, get_client, register_key


class StartBody(BaseModel):
    awb: str
    tms_api_key: str


class MessageBody(BaseModel):
    text: str


def make_router() -> APIRouter:
    r = APIRouter(prefix="/api/eval")

    @r.post("/conversations")
    async def start(body: StartBody, request: Request):
        app = request.app
        ref = register_key(body.tms_api_key)
        tenant = ref
        try:
            ev = await get_client(ref).ndr_by_awb(body.awb.strip())
        except TMSError as e:
            if e.status in (404, 400):
                raise HTTPException(404, "unknown awb")
            if e.status in (401, 403):
                raise HTTPException(401, "TMS rejected the api key")
            raise HTTPException(502, f"TMS error {e.code}")
        if not ev:
            raise HTTPException(404, "unknown awb")
        n = normalize_ndr(ev)
        n["awb"] = n["awb"] or body.awb.strip()
        ship, _ = upsert_shipment(app.state.db, tenant, n)
        if ev.get("opted_out"):
            ship["raw_opted_out"] = True
        conv, msgs = await app.state.engine.start(ship, ref, channel="eval")
        return {"conversation_id": conv["id"], "messages": [{"text": m} for m in msgs]}

    @r.post("/conversations/{cid}/messages")
    async def message(cid: str, body: MessageBody, request: Request):
        engine = request.app.state.engine
        if not engine.load(cid):
            raise HTTPException(404, "unknown conversation")
        msgs = await engine.handle(cid, body.text)
        return {"messages": [{"text": m} for m in msgs]}

    return r
