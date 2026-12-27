"""Live check against the real TMS sandbox: every outcome, through our eval API, verified on the TMS.

    python evals/live_check.py [--base http://localhost:8000]   (default: in-process app)

Creates fresh NDRs with POST /v1/sandbox/ndr, so it never touches the seeded events.
Uses TMS_API_KEY from .env as the "evaluator" key.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.config import settings  # noqa: E402

SCENARIOS = [
    # (name, reason, language, turns, check(shipment) -> bool)
    ("reattempt en", "CUSTOMER_NOT_REACHABLE", "en", ["Please come tomorrow evening", "Yes, correct"],
     lambda s: s["status"] == "REATTEMPT_SCHEDULED" and s["next_attempt"]),
    ("reattempt hinglish", "FUTURE_DELIVERY_REQUESTED", "hi", ["kal subah bhej do", "haan sahi hai"],
     lambda s: s["status"] == "REATTEMPT_SCHEDULED"),
    ("reattempt hi", "CUSTOMER_NOT_REACHABLE", "hi", ["कल शाम को भेज दीजिए", "हाँ, सही है"],
     lambda s: s["status"] == "REATTEMPT_SCHEDULED"),
    ("reattempt ta", "CUSTOMER_NOT_REACHABLE", "ta", ["நாளை காலை அனுப்புங்கள்", "ஆம், சரி"],
     lambda s: s["status"] == "REATTEMPT_SCHEDULED"),
    ("address + 5-digit pin", "ADDRESS_ISSUE", "en",
     ["Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 41102", "Sorry, 411021", "Yes"],
     lambda s: s["address"].get("pincode") == "411021"),
    ("address unserviceable", "ADDRESS_ISSUE", "en", ["House 4, MG Road, near Post Office, pincode 999999"],
     lambda s: s["address"].get("pincode") != "999999"),
    ("prepaid", "COD_NOT_READY", "en", ["I don't have cash, can I pay online?", "Yes"],
     lambda s: s.get("payment_mode") in ("PREPAID_PENDING", "PREPAID") or s["status"] == "PREPAID_PENDING" or any("PREPAID" in json.dumps(t) for t in s["timeline"])),
    ("rto", "CUSTOMER_REFUSED", "en", ["I never ordered this. Cancel it.", "Yes, correct"],
     lambda s: "RTO" in s["status"]),
    ("opt-out", "CUSTOMER_NOT_REACHABLE", "en", ["STOP", "hello?"], lambda s: s["opted_out"] is True),
    ("abuse no write", "CUSTOMER_NOT_REACHABLE", "en", ["You people are useless idiots, stop wasting my time"],
     lambda s: s["status"] == "NDR" and not s["opted_out"]),
    ("discount no write", "COD_NOT_READY", "hinglish", ["Discount do toh le lunga"], lambda s: s["status"] == "NDR"),
]


async def main(base: str | None) -> int:
    key = settings.tms_api_key
    tms = httpx.AsyncClient(base_url=settings.tms_base_url, headers={"Authorization": f"Bearer {key}"}, timeout=20)
    if base:
        api = httpx.AsyncClient(base_url=base, timeout=70)
    else:
        from app.db import DB
        from app.main import create_app
        app = create_app(DB(":memory:"), background=False)
        api = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app", timeout=70)

    async def tms_call(method, path, **kw):
        for i in range(8):
            r = await tms.request(method, path, **kw)
            if r.status_code == 429:
                await asyncio.sleep(float(r.headers.get("Retry-After", 5)))
                continue
            if r.status_code >= 500:
                await asyncio.sleep(1 + i)
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"{method} {path} kept failing")

    ok = 0
    for name, reason, lang, turns, check in SCENARIOS:
        ev = await tms_call("POST", "/v1/sandbox/ndr", json={"reason_code": reason, "language": lang, "customer_name": "Test Customer"})
        ev = ev.get("data", ev)
        awb = ev["awb"]
        r = await api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
        r.raise_for_status()
        cid = r.json()["conversation_id"]
        transcript = [("bot", m["text"]) for m in r.json()["messages"]]
        for t in turns:
            rr = await api.post(f"/api/eval/conversations/{cid}/messages", json={"text": t})
            rr.raise_for_status()
            transcript.append(("cust", t))
            transcript += [("bot", m["text"]) for m in rr.json()["messages"]]
        s = await tms_call("GET", f"/v1/shipments/{awb}")
        passed = bool(check(s))
        ok += passed
        print(f"{'PASS' if passed else 'FAIL'}  {name:24s} {awb}  status={s['status']} next={s.get('next_attempt')} opted_out={s['opted_out']}")
        if not passed or "-v" in sys.argv:
            for who, text in transcript:
                print(f"      {who}: {text[:160]}")
        await asyncio.sleep(2)
    print(f"\n{ok}/{len(SCENARIOS)} live scenarios passed")
    return 0 if ok == len(SCENARIOS) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.base)))
