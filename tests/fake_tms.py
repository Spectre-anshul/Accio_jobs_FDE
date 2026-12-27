"""In-memory fake of the TMS sandbox, built from the behaviour verified in ROADMAP section 2.

Supports failure injection: 5xx, 429 with Retry-After, and "write saved but response dropped".
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import httpx


class FakeTMS:
    def __init__(self) -> None:
        self.ndrs: dict[str, dict] = {}
        self.ships: dict[str, dict] = {}
        self.idem: dict[str, tuple[int, dict]] = {}
        self.fail_queue: list[tuple[str, int, str, dict]] = []  # (path-substring, status, code, headers)
        self.drop_after_write: set[str] = set()  # actions whose next response is dropped after saving
        self.calls: list[tuple[str, str]] = []
        self.write_calls: list[tuple[str, str, str | None]] = []
        self.n = 0

    # ---- seeding
    def add_ndr(self, awb: str, reason: str = "CUSTOMER_NOT_REACHABLE", lang: str | None = "en", name: str = "Ritu Sharma",
                phone: str = "9876543210", city: str = "Mumbai", remark: str = "", brand: str = "Zuno",
                item: str = "running shoes", **extra) -> dict:
        self.n += 1
        ev = {"ndr_id": f"NDR{self.n:05d}", "awb": awb, "brand": brand, "reason_code": reason, "courier_remark": remark,
              "attempt_no": 1, "attempted_at": datetime.now(timezone.utc).isoformat(),
              "customer": {"name": name, "phone": phone, "preferred_language": lang},
              "address": {"line1": "12 Old Street", "landmark": "Old Temple", "city": city, "pincode": "400001"},
              "item": item, "payment_mode": "COD"}
        ev.update(extra)
        self.ndrs[awb] = ev
        self.ships[awb] = {"awb": awb, "status": "NDR", "next_attempt": None, "opted_out": False,
                           "timeline": [{"at": ev["attempted_at"], "event": "NDR", "reason": reason}]}
        return ev

    def fail(self, path_sub: str, status: int, code: str = "INTERNAL", times: int = 1, headers: dict | None = None):
        for _ in range(times):
            self.fail_queue.append((path_sub, status, code, headers or {}))

    def timeline_count(self, awb: str, event: str) -> int:
        return sum(1 for t in self.ships[awb]["timeline"] if t["event"] == event)

    # ---- transport
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.calls.append((req.method, path))
        for i, (sub, status, code, headers) in enumerate(self.fail_queue):
            if sub in path:
                self.fail_queue.pop(i)
                return httpx.Response(status, json={"error": {"code": code, "message": code}}, headers=headers)
        body = json.loads(req.content) if req.content else {}
        key = req.headers.get("Idempotency-Key")
        try:
            status, data = self.route(req.method, path, req.url.params, body, key)
        except _Err as e:
            return httpx.Response(e.status, json={"error": {"code": e.code, "message": e.code}})
        action = path.rsplit("/", 1)[-1]
        if req.method == "POST" and action in self.drop_after_write:
            self.drop_after_write.discard(action)
            raise httpx.ReadTimeout("response dropped", request=req)
        return httpx.Response(status, json=data)

    def route(self, method, path, params, body, key):
        parts = path.strip("/").split("/")
        if method == "GET" and path == "/v1/ndr":
            if params.get("awb"):
                ev = self.ndrs.get(params["awb"])
                if not ev:
                    raise _Err(404, "NOT_FOUND")
                return 200, {**ev, "status": self.ships[ev["awb"]]["status"]}
            page, per = int(params.get("page", 1)), int(params.get("per_page", 50))
            items = list(self.ndrs.values())
            chunk = items[(page - 1) * per: page * per]
            nxt = page + 1 if page * per < len(items) else None
            return 200, {"data": chunk, "page": page, "per_page": per, "total": len(items), "next_page": nxt}
        if parts[:2] == ["v1", "pincodes"]:
            pin = parts[2]
            if len(pin) != 6 or pin == "411020" or pin.startswith("0"):
                return 200, {"pincode": pin, "valid": False, "serviceable": False}
            return 200, {"pincode": pin, "valid": True, "serviceable": pin != "999999"}
        if parts[:2] == ["v1", "shipments"]:
            awb = parts[2]
            ship = self.ships.get(awb)
            if not ship:
                raise _Err(404, "NOT_FOUND")
            if method == "GET":
                return 200, ship
            action = parts[3]
            self.write_calls.append((awb, action, key))
            if key and key in self.idem:
                return self.idem[key]
            res = self.apply(ship, action, body)
            if key:
                self.idem[key] = res
            return res
        raise _Err(404, "NOT_FOUND")

    def apply(self, ship, action, body):
        now = datetime.now(timezone.utc).isoformat()
        if ship["opted_out"] and action != "opt-out":
            raise _Err(409, "OPTED_OUT")
        if action == "reattempt":
            d = date.fromisoformat(body["date"])
            if d.weekday() == 6:
                raise _Err(422, "SUNDAY")
            ship["status"] = "REATTEMPT_SCHEDULED"
            ship["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            ship["timeline"].append({"at": now, "event": "REATTEMPT_SCHEDULED", **body})
        elif action == "address":
            if body.get("pincode") == "999999":
                raise _Err(422, "NOT_SERVICEABLE")
            ship["address"] = body
            ship["timeline"].append({"at": now, "event": "ADDRESS_UPDATED"})
        elif action == "payment-mode":
            ship["payment_mode"] = "PREPAID_PENDING"
            ship["timeline"].append({"at": now, "event": "PREPAID_PENDING"})
            return 200, {"status": "NDR", "payment_mode": "PREPAID_PENDING", "payment_link": f"https://pay.example/{ship['awb']}"}
        elif action == "rto":
            ship["status"] = "RTO_INITIATED"
            ship["timeline"].append({"at": now, "event": "RTO", "reason": body.get("reason")})
        elif action == "opt-out":
            ship["opted_out"] = True
            ship["timeline"].append({"at": now, "event": "OPTED_OUT"})
        else:
            raise _Err(404, "NOT_FOUND")
        return 200, {"status": ship["status"], "next_attempt": ship["next_attempt"], "opted_out": ship["opted_out"]}


class _Err(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
