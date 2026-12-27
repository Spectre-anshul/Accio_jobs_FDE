"""Normalise TMS NDR events and upsert shipments keyed by (tenant, awb)."""
from __future__ import annotations

import json

from app.db import DB, loads, now_utc

LANG_MAP = {
    "en": "en", "english": "en", "eng": "en",
    "hi": "hi", "hindi": "hi", "hin": "hi",
    "ta": "ta", "tamil": "ta", "tam": "ta",
    "hinglish": "hinglish", "hi-latn": "hinglish",
}


def _first(*vals):
    for v in vals:
        if v not in (None, "", [], {}):
            return v
    return None


def normalize_ndr(e: dict) -> dict:
    cust = e.get("customer") if isinstance(e.get("customer"), dict) else {}
    addr = _first(e.get("address"), e.get("delivery_address"), e.get("shipping_address"), cust.get("address")) or {}
    if isinstance(addr, str):
        addr = {"line1": addr}
    customer = {
        "name": _first(cust.get("name"), e.get("customer_name")),
        "phone": _first(cust.get("phone"), cust.get("mobile"), e.get("customer_phone"), e.get("phone")),
        "preferred_language": _first(cust.get("preferred_language"), e.get("preferred_language")),
    }
    item = _first(e.get("item"), e.get("item_name"), e.get("product"), e.get("product_name"))
    if isinstance(item, dict):
        item = _first(item.get("name"), item.get("title"))
    if not item and isinstance(e.get("items"), list) and e["items"]:
        first = e["items"][0]
        item = first.get("name") if isinstance(first, dict) else str(first)
    order = e.get("order") if isinstance(e.get("order"), dict) else {}
    item = item or _first(order.get("item"), order.get("product"))
    brand = _first(e.get("brand"), e.get("brand_name"), e.get("merchant"), order.get("brand"))
    if isinstance(brand, dict):
        brand = brand.get("name")
    lang = customer["preferred_language"]
    lang = LANG_MAP.get(str(lang).strip().lower()) if lang else None
    return {
        "ndr_id": str(_first(e.get("ndr_id"), e.get("id")) or ""),
        "awb": str(e.get("awb") or e.get("awb_number") or ""),
        "brand": brand or "your store",
        "reason_code": str(_first(e.get("reason_code"), e.get("reason"), e.get("ndr_reason")) or "CUSTOMER_NOT_REACHABLE").upper(),
        "remark": _first(e.get("courier_remark"), e.get("remark"), e.get("remarks")) or "",
        "attempt_no": _first(e.get("attempt_no"), e.get("attempt_number"), e.get("attempt")),
        "attempted_at": _first(e.get("attempted_at"), e.get("attempt_at"), e.get("created_at")),
        "customer": customer,
        "address": addr,
        "item": item or "order",
        "preferred_language": lang,
        "tms_status": e.get("status"),
        "payment_mode": _first(e.get("payment_mode"), order.get("payment_mode")),
        "raw": e,
    }


def upsert_shipment(db: DB, tenant: str, n: dict) -> tuple[dict, bool]:
    """Returns (shipment_row, is_new_ndr). Same ndr_id again = no-op."""
    existing = db.one("SELECT * FROM shipments WHERE tenant=? AND awb=?", (tenant, n["awb"]))
    ts = now_utc()
    if existing and existing["ndr_id"] == n["ndr_id"]:
        if n.get("tms_status") and n["tms_status"] != existing["tms_status"]:
            db.ex("UPDATE shipments SET tms_status=?, updated_at=? WHERE id=?", (n["tms_status"], ts, existing["id"]))
        return load_shipment(db, tenant, n["awb"]), False
    vals = (n["ndr_id"], n["brand"], n["reason_code"], n["remark"], n["attempt_no"], n["attempted_at"],
            json.dumps(n["customer"], ensure_ascii=False), json.dumps(n["address"], ensure_ascii=False), n["item"],
            n["preferred_language"], n.get("tms_status"), json.dumps(n["raw"], ensure_ascii=False, default=str))
    if existing:
        db.ex("UPDATE shipments SET ndr_id=?, brand=?, reason_code=?, remark=?, attempt_no=?, attempted_at=?,"
              " customer_json=?, address_json=?, item=?, preferred_language=?, tms_status=?, raw_json=?, updated_at=?"
              " WHERE id=?", (*vals, ts, existing["id"]))
    else:
        db.ex("INSERT INTO shipments (ndr_id, brand, reason_code, remark, attempt_no, attempted_at, customer_json,"
              " address_json, item, preferred_language, tms_status, raw_json, tenant, awb, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (*vals, tenant, n["awb"], ts, ts))
    db.add_event(tenant, n["awb"], None, "ndr_received",
                 {"ndr_id": n["ndr_id"], "reason": n["reason_code"], "attempt_no": n["attempt_no"],
                  "attempted_at": n["attempted_at"], "remark": n["remark"]})
    return load_shipment(db, tenant, n["awb"]), True


def load_shipment(db: DB, tenant: str, awb: str) -> dict | None:
    r = db.one("SELECT * FROM shipments WHERE tenant=? AND awb=?", (tenant, awb))
    if not r:
        return None
    r["customer"] = loads(r.pop("customer_json"), {})
    r["address"] = loads(r.pop("address_json"), {})
    return r
