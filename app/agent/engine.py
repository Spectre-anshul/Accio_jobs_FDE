"""Conversation state machine. Code owns state, dates, writes and wording.

States: OPENED -> COLLECTING -> CONFIRMING -> WRITING -> RESOLVED,
plus NEEDS_OPS, CLOSED, OPTED_OUT. Reminder is tracked by reminded_at; human ownership by `owner`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import uuid
from datetime import date, datetime

from app.agent import llm
from app.agent.address import find_pincode, has_house_number, parse_address
from app.agent.mask import known_values, mask, phone_hash
from app.agent.rules import (SLOTS, day_error, detect_language, intents_in, is_abusive, is_conditional_promise,
                             is_no, is_stop, is_yes, norm, now_ist, parse_day, parse_slot, valid_days, valid_slots,
                             wants_rto_strongly)
from app.agent.templates import fmt_date, fmt_days, fmt_slot, t
from app.brands import brand_config
from app.db import DB, loads, now_utc
from app.shipments import load_shipment
from app.tms import outbox
from app.tms.client import TMSError, get_client, has_key

log = logging.getLogger("engine")

TAMIL_CITIES = {"chennai", "coimbatore", "madurai", "trichy", "tiruchirappalli", "salem", "tirunelveli", "erode",
                "vellore", "tiruppur", "thoothukudi"}
OPT_OUT_VERSION = 1_000_000  # outbox version reserved for the opt-out write
ACTIVE = ("OPENED", "COLLECTING", "CONFIRMING")


class Engine:
    def __init__(self, db: DB) -> None:
        self.db = db
        self._locks: dict[str, asyncio.Lock] = {}
        self._pin_cache: dict[str, dict] = {}

    def lock(self, cid: str) -> asyncio.Lock:
        return self._locks.setdefault(cid, asyncio.Lock())

    # ------------------------------------------------------------------ persistence
    def load(self, cid: str) -> dict | None:
        c = self.db.one("SELECT * FROM conversations WHERE id=?", (cid,))
        if c:
            c["draft"] = loads(c.pop("draft_json"), {}) or {}
        return c

    def save(self, c: dict) -> None:
        cols = ["state", "language", "owner", "outcome", "outcome_version", "unclear_count", "needs_ops_reason",
                "contacted_at", "reminded_at", "resolved_at", "last_customer_at", "last_agent_at", "opted_out"]
        sets = ", ".join(f"{k}=?" for k in cols)
        self.db.ex(f"UPDATE conversations SET {sets}, draft_json=?, updated_at=? WHERE id=?",
                   [c.get(k) for k in cols] + [json.dumps(c["draft"], ensure_ascii=False, default=str), now_utc(), c["id"]])

    def ev(self, c: dict, type_: str, detail: dict | None = None) -> None:
        self.db.add_event(c["tenant"], c["awb"], c["id"], type_, detail)

    def say(self, c: dict, texts: list[str], sender: str = "agent") -> list[str]:
        for x in texts:
            self.db.add_message(c["id"], sender, x)
        if texts:
            c["last_agent_at"] = now_utc()
        return texts

    def set_state(self, c: dict, state: str, reason: str | None = None) -> None:
        if c["state"] != state:
            self.ev(c, "state_changed", {"from": c["state"], "to": state, **({"reason": reason} if reason else {})})
            c["state"] = state
        if state == "NEEDS_OPS":
            c["needs_ops_reason"] = reason or c.get("needs_ops_reason")

    # ------------------------------------------------------------------ helpers
    def ctx(self, c: dict, ship: dict) -> dict:
        b = brand_config(ship.get("brand"))
        name = (ship.get("customer") or {}).get("name") or ""
        days = valid_days()
        return {
            "name": name.split()[0] if name else "there",
            "brand": b.get("display_name") or ship.get("brand") or "your store",
            "item": ship.get("item") or "order",
            "ops": b.get("ops_contact"),
            "days": fmt_days(days, c.get("language") or "en"),
        }

    def lang(self, c: dict) -> str:
        return c.get("language") or "en"

    def tone(self, text: str, ship: dict) -> str:
        if brand_config(ship.get("brand")).get("tone") == "formal":
            text = text.replace("Done!", "Done.").replace("Ho gaya!", "Ho gaya.").replace("!", ".")
        return text

    def _phone_key(self, ship: dict, channel: str) -> str | None:
        """Phone-level opt-out applies to the real feed only, scoped per tenant.
        Eval/sandbox NDRs all share one test phone number, so there we opt out per shipment."""
        if channel in ("eval", "demo"):
            return None
        h = phone_hash((ship.get("customer") or {}).get("phone"))
        return f"{ship.get('tenant')}:{h}" if h else None

    def is_opted_out_phone(self, ship: dict, channel: str = "chat") -> bool:
        k = self._phone_key(ship, channel)
        return bool(k and self.db.one("SELECT 1 FROM opt_outs WHERE phone_hash=?", (k,)))

    # ------------------------------------------------------------------ start
    async def start(self, ship: dict, key_ref: str, channel: str = "chat") -> tuple[dict, list[str]]:
        cid = "c_" + uuid.uuid4().hex[:20]
        ts = now_utc()
        lang = ship.get("preferred_language")
        opted = self.is_opted_out_phone(ship, channel) or bool(ship.get("raw_opted_out"))
        self.db.ex(
            "INSERT INTO conversations (id, tenant, awb, ndr_id, key_ref, token, channel, state, language, draft_json,"
            " owner, created_at, updated_at, opted_out) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, ship["tenant"], ship["awb"], ship.get("ndr_id"), key_ref, secrets.token_urlsafe(18), channel,
             "OPTED_OUT" if opted else "OPENED", lang, "{}", "agent", ts, ts, 1 if opted else 0),
        )
        c = self.load(cid)
        if opted:
            self.ev(c, "skipped_opted_out", {})
            return c, []
        msgs = [self.tone(self.opener(c, ship), ship)]
        c["contacted_at"] = now_utc()
        self.ev(c, "contacted", {"channel": channel, "language": lang or "bilingual", "late": self._late(ship)})
        self.say(c, msgs)
        self.save(c)
        return c, msgs

    def _late(self, ship: dict) -> bool | None:
        at = ship.get("attempted_at")
        if not at:
            return None
        try:
            dt = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
            return (now_ist() - dt).total_seconds() > 30 * 60
        except ValueError:
            return None

    def opener(self, c: dict, ship: dict) -> str:
        reason = ship.get("reason_code") or "CUSTOMER_NOT_REACHABLE"
        key = f"open_{reason}" if f"open_{reason}" in _OPENERS else "open_CUSTOMER_NOT_REACHABLE"
        langs = [c["language"]] if c.get("language") else self._bilingual(ship)
        parts = []
        for lg in langs:
            cc = dict(c, language=lg)
            kw = self.ctx(cc, ship)
            kw["remark"] = self._remark_hint(ship.get("remark") or "", lg) if reason == "ADDRESS_ISSUE" else ""
            parts.append(t(key, lg, **kw))
        return "\n\n".join(parts)

    def _bilingual(self, ship: dict) -> list[str]:
        city = str((ship.get("address") or {}).get("city") or "").strip().lower()
        if city in TAMIL_CITIES:
            return ["ta", "en"]
        return ["en", "hinglish"]

    def _remark_hint(self, remark: str, lang: str) -> str:
        r = remark.lower()
        hints = {
            "house": {"en": " (the house number was missing)", "hinglish": " (house number missing tha)",
                      "hi": " (मकान नंबर नहीं था)", "ta": " (வீட்டு எண் இல்லை)"},
            "landmark": {"en": " (a landmark is needed)", "hinglish": " (landmark chahiye)",
                         "hi": " (लैंडमार्क चाहिए)", "ta": " (அடையாளம் தேவை)"},
            "pincode": {"en": " (the pincode didn't match)", "hinglish": " (pincode match nahi hua)",
                        "hi": " (पिनकोड मेल नहीं खाया)", "ta": " (பின்கோடு பொருந்தவில்லை)"},
        }
        for k, v in hints.items():
            if k in r:
                return v.get(lang, v["en"])
        return ""

    # ------------------------------------------------------------------ inbound
    async def handle(self, cid: str, text: str) -> list[str]:
        async with self.lock(cid):
            c = self.load(cid)
            if not c:
                raise KeyError(cid)
            ship = load_shipment(self.db, c["tenant"], c["awb"]) or {}
            if c["opted_out"] or c["state"] == "OPTED_OUT":
                self.db.add_message(cid, "customer", text)
                self.ev(c, "message_after_opt_out", {})
                return []
            self.db.add_message(cid, "customer", text)
            c["last_customer_at"] = now_utc()
            self.ev(c, "message_received", {"text": mask(text, known_values(ship))[:300]})
            if c["owner"] == "human":
                self.save(c)
                return []
            if is_stop(text):
                return await self._opt_out(c, ship)
            self._update_language(c, text)
            try:
                replies = await self._step(c, ship, text)
            except Exception:
                log.exception("engine error")
                self.set_state(c, "NEEDS_OPS", "engine_error")
                replies = [t("handoff", self.lang(c), **self.ctx(c, ship))]
            replies = [self.tone(r, ship) for r in replies if r]
            self.say(c, replies)
            self.save(c)
            return replies

    def _update_language(self, c: dict, text: str) -> None:
        lg = detect_language(text)
        if not lg:
            return
        words = norm(text).split()
        script = lg in ("hi", "ta")
        if c.get("language") and not script and len(words) < 2:
            return
        if lg != c.get("language"):
            self.ev(c, "language_detected", {"from": c.get("language"), "to": lg})
            c["language"] = lg

    # ------------------------------------------------------------------ the brain
    async def _step(self, c: dict, ship: dict, text: str) -> list[str]:
        d = c["draft"]
        lg = self.lang(c)
        kw = self.ctx(c, ship)
        now = now_ist()
        reason = ship.get("reason_code") or ""
        brand = brand_config(ship.get("brand"))
        allowed = set(brand.get("allowed_actions") or [])

        if c["state"] == "WRITING":
            return await self._execute(c, ship)

        ints = intents_in(text)
        day = parse_day(text, now)
        slot = parse_slot(text)
        yes, no = is_yes(text), is_no(text)
        abusive = is_abusive(text)

        # ---- address facts (local only, never to LLM)
        addr: dict = {}
        awaiting = d.get("awaiting")
        address_ctx = (reason == "ADDRESS_ISSUE" and not d.get("address_done")) or d.get("intent") == "address" \
            or "address" in ints or awaiting in ("line1", "landmark", "pincode")
        parsed = parse_address(text)
        if address_ctx or (parsed.get("pincode") and (parsed.get("line1") or parsed.get("landmark"))):
            addr = {k: v for k, v in parsed.items() if k in ("line1", "landmark", "pincode", "pincode_bad")}
            if addr.get("line1") and not has_house_number(addr["line1"]) and awaiting != "line1" \
                    and not addr.get("landmark") and not addr.get("pincode"):
                addr.pop("line1")
        if awaiting and not (yes and len(norm(text).split()) <= 2) and not day and not slot:
            plain = text.strip().strip(".")
            if awaiting == "pincode" and not addr.get("pincode") and not addr.get("pincode_bad"):
                pin, raw = find_pincode(text)
                if pin:
                    addr["pincode"] = pin
                elif raw:
                    addr["pincode_bad"] = raw
            elif awaiting == "landmark" and not addr.get("landmark") and 2 <= len(plain) <= 80 and not ints - {"address"}:
                addr["landmark"] = plain
            elif awaiting == "line1" and not addr.get("line1") and 3 <= len(plain) <= 160:
                addr["line1"] = parsed.get("line1") or plain
        if addr.get("pincode"):
            addr.pop("pincode_bad", None)

        # ---- intent by rules
        new_intent = None
        if "rto" in ints and not day and not slot and (wants_rto_strongly(text) or not ({"reattempt"} & ints) or
                                                       any(w in norm(text) for w in ("nahi chahiye", "nhi chahiye", "nahin chahiye", "don't want", "dont want", "not needed", "नहीं चाहिए", "வேண்டாம்"))):
            new_intent = "rto"
        elif "prepaid" in ints:
            new_intent = "prepaid"
        elif addr.get("line1") or addr.get("landmark") or addr.get("pincode") or addr.get("pincode_bad"):
            new_intent = "address"
        elif "address" in ints and not day and not slot:
            new_intent = "address"
        elif day or slot or ("reattempt" in ints and not ("no_promise" in ints or "discount" in ints)):
            new_intent = "reattempt"

        concrete = bool(day or slot or addr or new_intent in ("rto", "prepaid"))

        # ---- waiting for confirmation
        if c["state"] == "CONFIRMING":
            updates = self._diff(d, new_intent, day, slot, addr)
            if not updates and (yes or (new_intent and new_intent == d.get("intent") and concrete)):
                return await self._execute(c, ship)
            if no and not updates:
                d.pop("proposal_version", None)
                self.set_state(c, "COLLECTING")
                self.ev(c, "outcome_rejected", {})
                return [t("what_change", lg, **kw)]
            if not updates:
                if "discount" in ints:
                    return [t("discount_prefix", lg) + t("confirm_again", lg)]
                res = await self._llm(c, ship, text)
                if res and res["intent"] == "confirm":
                    return await self._execute(c, ship)
                if res and res["intent"] == "deny":
                    self.set_state(c, "COLLECTING")
                    return [t("what_change", lg, **kw)]
                return [t("confirm_again", lg)]
            # changed detail: fall through and re-confirm

        # ---- refund / discount (never promised)
        if "discount" in ints and (is_conditional_promise(text) or not concrete):
            self.set_state(c, "COLLECTING")
            self.ev(c, "discount_refused", {})
            return [t("discount_no", lg, **kw)]

        # ---- undecided
        if "no_promise" in ints and not (day or slot or addr) and new_intent not in ("rto", "prepaid"):
            self.set_state(c, "COLLECTING")
            self.ev(c, "no_promise", {})
            return [t("no_promise", lg, **kw)]

        # ---- bare yes / no
        if not new_intent and yes and not no:
            if c["state"] == "RESOLVED":
                return [t("already_done", lg, summary=self._summary(c, lg))]
            if reason == "COD_NOT_READY" and not d.get("intent"):
                return [t("unclear", lg, question=self.opener_question(c, ship))]
            new_intent = d.get("intent") or "reattempt"
        if not new_intent and no and not yes:
            if reason == "CUSTOMER_REFUSED" and c["state"] == "OPENED":
                new_intent = "rto"
            else:
                self.set_state(c, "COLLECTING")
                return [t("what_change", lg, **kw)]

        # ---- abuse with nothing usable
        if abusive and not new_intent and not concrete:
            self.set_state(c, "CLOSED", "abuse")
            self.ev(c, "abuse_closed", {})
            return [t("abuse_close", lg, **kw)]

        # ---- off-topic by rules
        if "off_topic" in ints and not new_intent:
            return [t("off_topic", lg, item=kw["item"], question=self.question(c, ship))]

        # ---- LLM for the rest
        if not new_intent and not concrete:
            res = await self._llm(c, ship, text)
            if res:
                if res.get("language") and not c.get("language"):
                    c["language"] = res["language"]
                    lg = self.lang(c)
                it = res["intent"]
                if it in ("reattempt", "confirm") and (res.get("day") or res.get("slot") or it == "reattempt"):
                    new_intent = "reattempt"
                    day = day or self._llm_day(res.get("day"), now)
                    slot = slot or res.get("slot")
                elif it == "address_update":
                    new_intent = "address"
                elif it == "prepaid":
                    new_intent = "prepaid"
                elif it == "rto":
                    new_intent = "rto"
                elif it == "no_promise":
                    self.set_state(c, "COLLECTING")
                    return [t("no_promise", lg, **kw)]
                elif it == "abuse" or res.get("is_abusive"):
                    self.set_state(c, "CLOSED", "abuse")
                    return [t("abuse_close", lg, **kw)]
                elif it == "off_topic":
                    return [t("off_topic", lg, item=kw["item"], question=self.question(c, ship))]
                elif it == "deny":
                    if reason == "CUSTOMER_REFUSED":
                        new_intent = "rto"
                    else:
                        return [t("what_change", lg, **kw)]
            if not new_intent:
                c["unclear_count"] = (c.get("unclear_count") or 0) + 1
                self.ev(c, "unclear", {"count": c["unclear_count"]})
                if c["unclear_count"] >= 2:
                    self.set_state(c, "NEEDS_OPS", "unclear")
                    return [t("handoff", lg, **kw)]
                return [t("unclear", lg, question=self.question(c, ship))]

        # ---- brand rules
        if new_intent and new_intent != "rto" and new_intent not in allowed:
            self.ev(c, "action_not_allowed", {"action": new_intent, "brand": ship.get("brand")})
            return [t("not_allowed", lg, brand=kw["brand"], question=self.question(c, ship))]

        # ---- merge into draft
        c["unclear_count"] = 0
        if new_intent:
            prev = d.get("intent")
            # a date after an address/prepaid proposal is a follow-up reattempt, not a change of outcome
            if not (new_intent == "reattempt" and prev in ("address", "prepaid") and not d.get(f"{prev}_done")):
                d["intent"] = new_intent
        if new_intent == "rto":
            d["rto_reason"] = "customer_not_ordered" if any(w in norm(text) for w in ("not ordered", "didn't order", "didnt order", "never ordered", "order nahi")) else "customer_refused"
        if day:
            d["date"] = day.isoformat()
        if slot:
            d["slot"] = slot
        for k in ("line1", "landmark", "pincode"):
            if addr.get(k):
                d[k] = addr[k]
        if addr.get("pincode_bad"):
            d["pincode_bad"] = addr["pincode_bad"]
            d.pop("pincode", None)
        elif addr.get("pincode"):
            d.pop("pincode_bad", None)
        prefix = t("discount_prefix", lg) if "discount" in ints else ""
        out = await self._advance(c, ship)
        return [prefix + out[0]] + out[1:] if out else out

    def _diff(self, d: dict, new_intent, day, slot, addr) -> dict:
        u = {}
        if new_intent and new_intent != d.get("intent") and not (new_intent == "reattempt" and d.get("intent") in ("address", "prepaid")):
            u["intent"] = new_intent
        if day and day.isoformat() != d.get("date"):
            u["date"] = day
        if slot and slot != d.get("slot"):
            u["slot"] = slot
        for k in ("line1", "landmark", "pincode", "pincode_bad"):
            if addr.get(k) and addr[k] != d.get(k):
                u[k] = addr[k]
        return u

    def _llm_day(self, word: str | None, now: datetime) -> date | None:
        if not word:
            return None
        m = {"today": "today", "tomorrow": "tomorrow", "day_after": "day after tomorrow"}
        return parse_day(m.get(word, word), now)

    async def _llm(self, c: dict, ship: dict, text: str) -> dict | None:
        known = known_values(ship)
        hist = [f"{m['sender']}: {mask(m['text'], known)[:200]}" for m in
                self.db.q("SELECT sender, text FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 5", (c["id"],))][::-1]
        res = await llm.classify(self.db, c["id"], mask(text, known), c["state"], ship.get("reason_code") or "",
                                 hist[:-1], c["draft"].get("intent") if c["state"] == "CONFIRMING" else None)
        self.ev(c, "llm_classified", {"result": res})
        return res

    # ------------------------------------------------------------------ questions
    def question(self, c: dict, ship: dict) -> str:
        d, lg = c["draft"], self.lang(c)
        kw = self.ctx(c, ship)
        if c["state"] == "CONFIRMING":
            return t("confirm_again", lg)
        aw = d.get("awaiting")
        if aw:
            return t(f"ask_{aw}", lg)
        if d.get("intent") == "address":
            return t("ask_address_all", lg)
        return self.opener_question(c, ship)

    def opener_question(self, c: dict, ship: dict) -> str:
        lg, kw = self.lang(c), self.ctx(c, ship)
        reason = ship.get("reason_code")
        if reason == "CUSTOMER_REFUSED" and not c["draft"].get("intent"):
            return t("rto_or_reattempt", lg, **kw)
        if reason == "ADDRESS_ISSUE" and not c["draft"].get("address_done"):
            return t("ask_address_all", lg)
        if reason == "COD_NOT_READY" and not c["draft"].get("intent"):
            return t("open_COD_NOT_READY", lg, **kw).split(". ", 1)[-1]
        return t("ask_day_slot", lg, **kw)

    # ------------------------------------------------------------------ advance
    async def _advance(self, c: dict, ship: dict) -> list[str]:
        d, lg = c["draft"], self.lang(c)
        kw = self.ctx(c, ship)
        intent = d.get("intent")
        self.set_state(c, "COLLECTING") if c["state"] in ("OPENED", "CONFIRMING", "CLOSED", "RESOLVED", "NEEDS_OPS") else None
        if not intent:
            return [self.opener_question(c, ship)]

        if intent == "address":
            d.pop("awaiting", None)
            if d.get("pincode_bad"):
                d["awaiting"] = "pincode"
                return [t("pincode_bad_format", lg, pin=d["pincode_bad"])]
            if not has_house_number(d.get("line1")):
                d["awaiting"] = "line1"
                if not d.get("landmark") and not d.get("pincode"):
                    return [t("ask_address_all", lg)]
                return [t("ask_line1", lg)]
            if not d.get("landmark"):
                d["awaiting"] = "landmark"
                return [t("ask_landmark", lg)]
            if not d.get("pincode"):
                d["awaiting"] = "pincode"
                return [t("ask_pincode", lg)]
            chk = await self._check_pincode(c, d["pincode"])
            if chk == "invalid":
                bad = d.pop("pincode")
                d["awaiting"] = "pincode"
                return [t("pincode_invalid", lg, pin=bad)]
            if chk == "unserviceable":
                self.set_state(c, "NEEDS_OPS", "pincode_unserviceable")
                return [t("pincode_unserviceable", lg, pin=d["pincode"], ops=kw["ops"])]
            then = self._then(d, lg)
            return [self._propose(c, "confirm_address", lg, address=self._addr_text(d, ship), then=then, **kw)]

        if intent == "prepaid":
            return [self._propose(c, "confirm_prepaid", lg, then=self._then(d, lg), **kw)]

        if intent == "rto":
            return [self._propose(c, "confirm_rto", lg, **kw)]

        # reattempt
        dd = date.fromisoformat(d["date"]) if d.get("date") else None
        slot = d.get("slot")
        if dd:
            err = day_error(dd, slot=slot)
            if err in ("sunday", "too_far", "past"):
                d.pop("date", None)
                return [t(f"bad_day_{err}", lg, days=kw["days"])]
            if err == "slot_passed":
                d.pop("slot", None)
                opts = [fmt_slot(s, lg) for s in valid_slots(dd)]
                nxt = [x for x in valid_days() if x > dd][:2]
                opts += [fmt_date(x, lg).rsplit(" ", 1)[0] for x in nxt]
                if not valid_slots(dd):
                    d.pop("date", None)
                return [t("bad_slot_passed", lg, options=" / ".join(opts))]
        if not dd and not slot:
            return [t("ask_day_slot", lg, **kw)]
        if dd and not slot:
            return [t("ask_slot", lg, date=fmt_date(dd, lg), slots=" / ".join(fmt_slot(s, lg) for s in valid_slots(dd)))]
        if slot and not dd:
            days = [x for x in valid_days() if day_error(x, slot=slot) is None]
            return [t("ask_day", lg, slot=fmt_slot(slot, lg), days=fmt_days(days, lg))]
        return [self._propose(c, "confirm_reattempt", lg, date=fmt_date(dd, lg), slot=fmt_slot(slot, lg), **kw)]

    def _then(self, d: dict, lg: str) -> str:
        if d.get("date") and d.get("slot"):
            dd = date.fromisoformat(d["date"])
            if day_error(dd, slot=d["slot"]) is None:
                return t("then_reattempt", lg, date=fmt_date(dd, lg), slot=fmt_slot(d["slot"], lg)) + " "
            d.pop("date", None)
            d.pop("slot", None)
        return ""

    def _addr_text(self, d: dict, ship: dict) -> str:
        city = (ship.get("address") or {}).get("city")
        parts = [d.get("line1"), f"near {d['landmark']}" if d.get("landmark") else None, city, d.get("pincode")]
        return ", ".join(p for p in parts if p)

    def _propose(self, c: dict, key: str, lg: str, **kw) -> str:
        d = c["draft"]
        d["proposal_version"] = (c.get("outcome_version") or 0) + 1
        d.pop("awaiting", None)
        self.set_state(c, "CONFIRMING")
        self.ev(c, "outcome_proposed", {"intent": d.get("intent"), "date": d.get("date"), "slot": d.get("slot"),
                                        "outcome_version": d["proposal_version"]})
        return t(key, lg, **kw)

    async def _check_pincode(self, c: dict, pin: str) -> str:
        if pin in self._pin_cache:
            res = self._pin_cache[pin]
        else:
            try:
                res = await get_client(c["key_ref"]).pincode(pin)
                self._pin_cache[pin] = res
            except TMSError as e:
                if e.status == 404:
                    res = {"valid": False}
                else:
                    self.ev(c, "pincode_check_failed", {"error": e.code})
                    return "unknown"
        self.ev(c, "pincode_checked", {"valid": res.get("valid"), "serviceable": res.get("serviceable")})
        if res.get("valid") is False:
            return "invalid"
        if res.get("serviceable") is False:
            return "unserviceable"
        return "ok"

    # ------------------------------------------------------------------ write
    def _writes(self, c: dict, ship: dict) -> list[tuple[str, dict]]:
        d = c["draft"]
        intent = d.get("intent")
        w: list[tuple[str, dict]] = []
        if intent == "address":
            addr = {"line1": d.get("line1"), "landmark": d.get("landmark"), "pincode": d.get("pincode")}
            city = (ship.get("address") or {}).get("city")
            if city:
                addr["city"] = city
            w.append(("address", addr))
        elif intent == "prepaid":
            w.append(("payment-mode", {"mode": "prepaid"}))
        elif intent == "rto":
            w.append(("rto", {"reason": d.get("rto_reason") or "customer_refused"}))
        if intent == "reattempt" or (intent in ("address", "prepaid") and d.get("date") and d.get("slot")):
            if d.get("date") and d.get("slot"):
                w.append(("reattempt", {"date": d["date"], "slot": d["slot"]}))
        return w

    async def _execute(self, c: dict, ship: dict) -> list[str]:
        d, lg = c["draft"], self.lang(c)
        kw = self.ctx(c, ship)
        version = d.get("proposal_version") or (c.get("outcome_version") or 0) + 1
        d["proposal_version"] = version
        writes = self._writes(c, ship)
        if not writes:
            return await self._advance(c, ship)
        if c["state"] != "WRITING":
            self.ev(c, "outcome_confirmed", {"intent": d.get("intent"), "outcome_version": version})
        self.set_state(c, "WRITING")
        self.save(c)
        results: dict[str, dict] = {}
        for action, payload in writes:
            row = await outbox.submit(self.db, conversation_id=c["id"], tenant=c["tenant"], awb=c["awb"],
                                      key_ref=c["key_ref"], action=action, payload=payload, outcome_version=version)
            if row["status"] == "pending":
                return [t("write_pending", lg)]
            if row["status"] == "failed":
                return self._write_failed(c, ship, row)
            results[action] = loads(row["response_json"], {}) or {}
        return self._written(c, ship, results)

    def _write_failed(self, c: dict, ship: dict, row: dict) -> list[str]:
        d, lg, kw = c["draft"], self.lang(c), self.ctx(c, ship)
        err = row.get("last_error") or ""
        d.pop("proposal_version", None)
        if "OPTED_OUT" in err:
            c["opted_out"] = 1
            self.set_state(c, "OPTED_OUT")
            return []
        if "SUNDAY" in err:
            d.pop("date", None)
            self.set_state(c, "COLLECTING")
            return [t("bad_day_sunday", lg, days=kw["days"])]
        if "NOT_SERVICEABLE" in err:
            self.set_state(c, "NEEDS_OPS", "pincode_unserviceable")
            return [t("pincode_unserviceable", lg, pin=d.get("pincode", ""), ops=kw["ops"])]
        self.set_state(c, "NEEDS_OPS", "write_failed")
        return [t("write_failed", lg, ops=kw["ops"])]

    def _written(self, c: dict, ship: dict, results: dict[str, dict]) -> list[str]:
        d, lg, kw = c["draft"], self.lang(c), self.ctx(c, ship)
        actions = list(results)
        c["outcome_version"] = d.pop("proposal_version", c.get("outcome_version") or 0)
        prev = [x for x in (c.get("outcome") or "").split("+") if x]
        c["outcome"] = "+".join(dict.fromkeys(prev + actions))
        if not c.get("resolved_at"):
            c["resolved_at"] = now_utc()
        self.ev(c, "outcome_written", {"actions": actions, "outcome_version": c["outcome_version"]})
        link = None
        if "payment-mode" in results:
            r = results["payment-mode"]
            link = r.get("payment_link") or (r.get("data") or {}).get("payment_link") if isinstance(r, dict) else None
            d["prepaid_done"] = True
        if "address" in results:
            d["address_done"] = True
        if "reattempt" in results:
            dd = date.fromisoformat(d["date"])
            d["booked"] = {"date": d["date"], "slot": d["slot"]}
            self.set_state(c, "RESOLVED")
            msg = t("done_reattempt", lg, date=fmt_date(dd, lg), slot=fmt_slot(d["slot"], lg), **kw)
            if link:
                msg = f"{t('done_prepaid', lg, link=link, days='').splitlines()[0]}\n{msg}"
            return [msg]
        if "rto" in results:
            self.set_state(c, "RESOLVED")
            return [t("done_rto", lg, **kw)]
        # address or prepaid written; status stays NDR in TMS -> ask for a slot
        d["intent"] = "reattempt"
        for k in ("date", "slot"):
            d.pop(k, None)
        self.set_state(c, "COLLECTING")
        if "payment-mode" in results:
            return [t("done_prepaid", lg, link=link, **kw) if link else t("done_prepaid_nolink", lg, **kw)]
        return [t("done_address", lg, **kw)]

    def _summary(self, c: dict, lg: str) -> str:
        b = c["draft"].get("booked")
        if b:
            return f"{fmt_date(date.fromisoformat(b['date']), lg)}, {fmt_slot(b['slot'], lg)}"
        return c.get("outcome") or ""

    # ------------------------------------------------------------------ opt-out
    async def _opt_out(self, c: dict, ship: dict) -> list[str]:
        lg = self.lang(c)
        k = self._phone_key(ship, c.get("channel") or "chat")
        if k:
            self.db.ex("INSERT OR IGNORE INTO opt_outs (phone_hash, created_at) VALUES (?,?)", (k, now_utc()))
        c["opted_out"] = 1
        cancelled = outbox.cancel_pending(self.db, c["id"])
        self.set_state(c, "OPTED_OUT", "customer_stop")
        self.ev(c, "opted_out", {"cancelled_writes": cancelled})
        reply = [t("stop_confirm", lg)]
        self.say(c, reply)
        self.save(c)
        if has_key(c["key_ref"]):
            await outbox.submit(self.db, conversation_id=c["id"], tenant=c["tenant"], awb=c["awb"], key_ref=c["key_ref"],
                                action="opt-out", payload={}, outcome_version=OPT_OUT_VERSION)
        return reply

    # ------------------------------------------------------------------ voice (bonus)
    async def voice_choice(self, cid: str, digit: str) -> tuple[str, dict]:
        """Keypad result from the outbound call. Returns (voice template key, kwargs)."""
        from app import voice
        async with self.lock(cid):
            c = self.load(cid)
            ship = load_shipment(self.db, c["tenant"], c["awb"]) or {}
            kw = {"brand": self.ctx(c, ship)["brand"]}
            if c["opted_out"]:
                return "done_stop", kw
            self.db.add_message(cid, "customer", f"[voice keypad] {digit}")
            self.ev(c, "voice_input", {"digit": digit})
            d = c["draft"]
            if digit == "9":
                await self._opt_out(c, ship)
                return "done_stop", kw
            if digit == "1":
                off = voice.offer()
                if not off:
                    return "failed", kw
                d.update(intent="reattempt", date=off[0].isoformat(), slot=off[1])
                kw.update(day=voice.spoken_day(off[0], c.get("language")), slot=voice.SLOT_SPOKEN[voice.vlang(c.get("language"))][off[1]])
                done_key = "done_reattempt"
            elif digit == "2":
                d.update(intent="rto", rto_reason="customer_refused_voice")
                done_key = "done_rto"
            else:
                return "no_input", kw
            d["proposal_version"] = (c.get("outcome_version") or 0) + 1
            self.ev(c, "outcome_confirmed", {"intent": d["intent"], "via": "voice_keypad"})
            msgs = await self._execute(c, ship)
            self.say(c, msgs)
            self.save(c)
            if c["state"] == "RESOLVED":
                return done_key, kw
            if c["state"] == "WRITING":
                return "pending", kw
            return "failed", kw

    async def maybe_call(self, c: dict) -> bool:
        """After the reminder got no reply: one outbound call (verified test number only)."""
        from app import voice
        if not voice.enabled() or c["draft"].get("voice_called") or c["opted_out"]:
            return False
        try:
            sid = await voice.place_call(c["token"])
        except Exception as e:  # noqa: BLE001
            self.ev(c, "voice_call_failed", {"error": type(e).__name__})
            return False
        c["draft"]["voice_called"] = True
        self.db.ex("INSERT INTO llm_calls (conversation_id, input_tokens, output_tokens, cost_inr, created_at) VALUES (?,?,?,?,?)",
                   (c["id"], 0, 0, voice.COST_PER_CALL_INR, now_utc()))
        self.ev(c, "voice_call_placed", {"call_sid": sid, "to": "verified test number"})
        return True

    # ------------------------------------------------------------------ ops
    def takeover(self, cid: str, operator: str = "ops") -> None:
        c = self.load(cid)
        c["owner"] = "human"
        self.ev(c, "takeover", {"operator": operator})
        self.save(c)

    def handback(self, cid: str, operator: str = "ops") -> None:
        c = self.load(cid)
        c["owner"] = "agent"
        if c["state"] == "NEEDS_OPS":
            self.set_state(c, "COLLECTING")
        self.ev(c, "handback", {"operator": operator})
        self.save(c)

    def operator_send(self, cid: str, text: str, operator: str = "ops") -> bool:
        c = self.load(cid)
        if not c or c["opted_out"]:
            return False
        self.db.add_message(cid, "operator", text)
        c["last_agent_at"] = now_utc()
        self.ev(c, "operator_message", {"operator": operator})
        self.save(c)
        return True

    # ------------------------------------------------------------------ background
    async def on_outbox_done(self, row: dict) -> None:
        """Worker finished a write that the customer was told is 'still being confirmed'."""
        if row["action"] == "opt-out":
            return
        async with self.lock(row["conversation_id"]):
            c = self.load(row["conversation_id"])
            if not c or c["state"] != "WRITING" or c["opted_out"]:
                return
            ship = load_shipment(self.db, c["tenant"], c["awb"]) or {}
            msgs = await self._execute(c, ship)
            msgs = [self.tone(m, ship) for m in msgs]
            self.say(c, msgs)
            self.save(c)

    async def run_reminders(self, reminder_min: float, handoff_min: float) -> int:
        n = 0
        now = datetime.fromisoformat(now_utc())
        rows = self.db.q("SELECT id FROM conversations WHERE owner='agent' AND opted_out=0 AND state IN (?,?,?) "
                         "AND channel != 'eval'", ACTIVE)
        for r in rows:
            async with self.lock(r["id"]):
                c = self.load(r["id"])
                if not c or c["state"] not in ACTIVE:
                    continue
                last_agent = datetime.fromisoformat(c["last_agent_at"]) if c.get("last_agent_at") else None
                last_cust = datetime.fromisoformat(c["last_customer_at"]) if c.get("last_customer_at") else None
                if not last_agent or (last_cust and last_cust >= last_agent):
                    continue
                idle = (now - last_agent).total_seconds() / 60
                ship = load_shipment(self.db, c["tenant"], c["awb"]) or {}
                if not c.get("reminded_at"):
                    if idle >= reminder_min:
                        kw = self.ctx(c, ship)
                        msg = self.tone(t("reminder", self.lang(c), question=self.question(c, ship), **kw), ship)
                        c["reminded_at"] = now_utc()
                        self.ev(c, "reminder_sent", {})
                        self.say(c, [msg])
                        self.save(c)
                        n += 1
                else:
                    rem = datetime.fromisoformat(c["reminded_at"])
                    if (not last_cust or last_cust < rem) and (now - rem).total_seconds() / 60 >= handoff_min:
                        await self.maybe_call(c)
                        self.set_state(c, "NEEDS_OPS", "no_reply")
                        self.ev(c, "no_reply_handoff", {})
                        self.save(c)
                        n += 1
        return n


_OPENERS = {k for k in __import__("app.agent.templates", fromlist=["T"]).T if k.startswith("open_")}
