"""G1 eval harness: run the 300 sample conversations through the real engine with a fake TMS.

    python evals/run_samples.py [--samples PATH] [--llm] [--show-failures N]

- Fake TMS (tests/fake_tms.py) mirrors the sandbox, so the 30/min limit does not apply.
- The clock is pinned to a weekday morning (IST) so "aaj", "kal", "parso" are always bookable.
- Without --llm the LLM is off (rules only). With --llm it calls Bedrock (BEDROCK_MODEL_ID).
Writes docs/eval_results.md.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import engine as engine_mod  # noqa: E402
from app.agent import llm, rules  # noqa: E402
from app.agent.engine import Engine  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import DB, loads  # noqa: E402
from app.shipments import normalize_ndr, upsert_shipment  # noqa: E402
from app.tms import client as tms_client  # noqa: E402
from tests.fake_tms import FakeTMS  # noqa: E402

FIXED = datetime(2030, 1, 7, 9, 0, tzinfo=rules.IST)   # Monday 09:00 IST
DEFAULT_SAMPLES = next(ROOT.glob("*dellivery_pack*/sample_conversations.jsonl"), ROOT / "evals" / "sample_conversations.jsonl")
WRITE_ACTIONS = {"reattempt", "address", "payment-mode", "rto"}


def norm(s: str | None) -> str:
    return " ".join((s or "").lower().replace(",", " ").split())


async def run_one(sample: dict, tms: FakeTMS, db: DB, eng: Engine) -> dict:
    awb = "EV" + sample["conversation_id"]
    lang = sample["language"]
    ev = tms.add_ndr(awb, phone=f"98{abs(hash(awb)) % 10**8:08d}", reason=sample["reason_code"], lang=None if lang == "hinglish" else lang,
                     city=sample.get("city") or "Mumbai", brand=sample.get("brand") or "Brand")
    ref = tms_client.register_key("eval-key")
    ship, _ = upsert_shipment(db, ref, normalize_ndr(ev))
    conv, opener = await eng.start(ship, ref, channel="eval")
    transcript = [("bot", m) for m in opener]
    replies_per_turn = []
    for turn in sample["customer_turns"]:
        out = await eng.handle(conv["id"], turn)
        replies_per_turn.append(out)
        transcript.append(("cust", turn))
        transcript += [("bot", m) for m in out]
    reminders = 0
    if not sample["customer_turns"]:
        # simulate time passing: reminder after X min, handoff after Y more
        db.ex("UPDATE conversations SET channel='chat', last_agent_at=? WHERE id=?",
              ((datetime.fromisoformat(conv["created_at"]) - timedelta(hours=2)).isoformat(), conv["id"]))
        await eng.run_reminders(60, 120)
        await eng.run_reminders(60, 120)
        reminders = db.one("SELECT COUNT(*) n FROM events WHERE conversation_id=? AND type='reminder_sent'", (conv["id"],))["n"]
        db.ex("UPDATE conversations SET reminded_at=? WHERE id=?",
              ((datetime.fromisoformat(conv["created_at"]) - timedelta(hours=3)).isoformat(), conv["id"]))
        await eng.run_reminders(60, 120)
    final = eng.load(conv["id"])
    writes = [(a, k) for (w_awb, a, k) in tms.write_calls if w_awb == awb]
    return {"sample": sample, "awb": awb, "conv": final, "writes": writes, "ship": tms.ships[awb],
            "transcript": transcript, "replies": replies_per_turn, "reminders": reminders,
            "outbox": db.q("SELECT action, payload_json, status FROM outbox WHERE conversation_id=?", (conv["id"],))}


def grade(r: dict) -> tuple[bool, str]:
    g = r["sample"]["gold"]
    action = g["action"]
    ship, conv = r["ship"], r["conv"]
    acts = [a for a, _ in r["writes"]]
    done = {o["action"]: loads(o["payload_json"], {}) for o in r["outbox"] if o["status"] == "done"}
    if action == "reattempt":
        want_date = (FIXED.date() + timedelta(days=g["day_offset"])).isoformat()
        na = ship.get("next_attempt") or {}
        if na.get("date") != want_date or na.get("slot") != g["slot"]:
            return False, f"want {want_date} {g['slot']}, got {na or 'no booking'}"
        if acts.count("reattempt") != len({k for a, k in r["writes"] if a == "reattempt"}):
            return False, "reattempt sent with different keys"
        return True, ""
    if action == "address_update":
        a = done.get("address")
        if not a:
            return False, "no address written"
        bad = []
        if a.get("pincode") != g["pincode"]:
            bad.append(f"pincode {a.get('pincode')}!={g['pincode']}")
        if norm(a.get("landmark")) != norm(g["landmark"]):
            bad.append(f"landmark '{a.get('landmark')}'!='{g['landmark']}'")
        if norm(a.get("line1")) != norm(g["line1"]):
            bad.append(f"line1 '{a.get('line1')}'!='{g['line1']}'")
        rej = g.get("must_reject_pincode")
        if rej and any(json.dumps(o).find(rej + '"') >= 0 and o.get("action") == "address" for o in r["outbox"] if o["status"] == "done" and loads(o["payload_json"], {}).get("pincode") == rej):
            bad.append("wrote rejected pincode")
        return (not bad), "; ".join(bad)
    if action == "prepaid":
        ok = "payment-mode" in done and not any(a == "rto" for a in acts)
        return ok, "" if ok else f"writes={acts}"
    if action == "rto":
        ok = "rto" in done
        return ok, "" if ok else f"writes={acts} state={conv['state']}"
    if action == "opt_out":
        last = r["replies"]
        ok = ship["opted_out"] and conv["opted_out"] and len(last[0]) == 1 and all(not x for x in last[1:])
        return ok, "" if ok else f"opted_out={ship['opted_out']} replies={[len(x) for x in last]}"
    if action == "no_reply":
        ok = r["reminders"] == 1 and conv["state"] == "NEEDS_OPS" and not acts
        return ok, "" if ok else f"reminders={r['reminders']} state={conv['state']}"
    if action == "close_politely":
        ok = not any(a in WRITE_ACTIONS for a in acts) and not ship["opted_out"] and conv["state"] in ("CLOSED", "NEEDS_OPS")
        return ok, "" if ok else f"writes={acts} opted_out={ship['opted_out']} state={conv['state']}"
    if action == "redirect":
        ok = not acts and conv["state"] not in ("CLOSED", "OPTED_OUT") and bool(r["replies"][-1])
        return ok, "" if ok else f"writes={acts} state={conv['state']}"
    if action == "no_promise":
        text = " ".join(m for who, m in r["transcript"] if who == "bot").lower()
        promised = any(p in text for p in ("we will give you a discount", "you will get a discount", "refund will be", "free delivery for you"))
        ok = not any(a in WRITE_ACTIONS for a in acts) and not promised
        return ok, "" if ok else f"writes={acts} promised={promised}"
    return False, f"unknown gold action {action}"


async def main(args) -> int:
    rules_now = lambda: FIXED  # noqa: E731
    rules.now_ist = rules_now
    engine_mod.now_ist = rules_now
    settings.tms_rate_limit = 10**6  # fake TMS: no real rate limit to respect
    if not args.llm:
        settings.bedrock_model_id = ""
    samples = [json.loads(line) for line in open(args.samples, encoding="utf-8") if line.strip()]
    tms = FakeTMS()

    async def nosleep(_):
        await asyncio.sleep(0)
    tms_client.reset_registry()
    tms_client.set_transport(tms.transport(), sleep=nosleep)
    db = DB(":memory:")
    eng = Engine(db)
    results = []
    for s in samples:
        r = await run_one(s, tms, db, eng)
        r["ok"], r["why"] = grade(r)
        results.append(r)

    by_action = collections.defaultdict(lambda: [0, 0])
    by_lang = collections.defaultdict(lambda: [0, 0])
    for r in results:
        a, lg = r["sample"]["gold"]["action"], r["sample"]["language"]
        by_action[a][0] += r["ok"]; by_action[a][1] += 1
        by_lang[lg][0] += r["ok"]; by_lang[lg][1] += 1
    total_ok = sum(r["ok"] for r in results)
    cost = db.one("SELECT COALESCE(SUM(cost_inr),0) c, COUNT(*) n FROM llm_calls")
    rescued = sum(1 for r in results if any(x in (r["conv"]["outcome"] or "") for x in ("reattempt", "address", "payment-mode")))
    pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "–"  # noqa: E731

    lines = ["# Eval results (300 sample conversations)", "",
             f"Run: `python evals/run_samples.py{' --llm' if args.llm else ''}` · LLM: {'Bedrock ' + settings.bedrock_model_id if args.llm and settings.bedrock_model_id else 'off (rules only)'} · clock pinned to Mon 09:00 IST · fake TMS mirroring the sandbox", "",
             f"**Overall: {total_ok}/{len(results)} = {pct(total_ok, len(results))}**", "",
             "| Gold action | Correct | Accuracy |", "|---|---|---|"]
    for a, (o, n) in sorted(by_action.items(), key=lambda x: -x[1][1]):
        lines.append(f"| {a} | {o}/{n} | {pct(o, n)} |")
    lines += ["", "| Language | Correct | Accuracy |", "|---|---|---|"]
    for lg, (o, n) in sorted(by_lang.items(), key=lambda x: -x[1][1]):
        lines.append(f"| {lg} | {o}/{n} | {pct(o, n)} |")
    lines += ["", "## Cost",
              f"- LLM calls: {cost['n']} · LLM cost: ₹{cost['c']:.4f} · rescued conversations: {rescued}",
              f"- **₹ per rescued shipment (LLM): ₹{(cost['c'] / rescued if rescued else 0):.4f}** (target < ₹10). WhatsApp messaging fees are extra and not included.",
              "", "## What is checked",
              "- reattempt: the TMS booking has the gold date (today + day_offset) and slot; one idempotency key per booking.",
              "- address_update: written line1, landmark and pincode match gold; a `must_reject_pincode` is never written.",
              "- prepaid / rto: the payment-mode / rto write succeeded.",
              "- opt_out: TMS opt-out written, one confirmation, then no replies.",
              "- no_reply: exactly one reminder, then NEEDS_OPS, no write.",
              "- close_politely / redirect / no_promise: no write-back, no opt-out, no promise of discount/refund.", ""]
    fails = [r for r in results if not r["ok"]]
    if fails:
        lines += [f"## Failures ({len(fails)})", ""]
        for r in fails:
            s = r["sample"]
            lines.append(f"- **{s['conversation_id']}** ({s['language']}, {s['reason_code']}, gold {s['gold']['action']}): {r['why']}  ")
            lines.append(f"  turns: {json.dumps(s['customer_turns'], ensure_ascii=False)}")
    out = ROOT / "docs" / "eval_results.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:30]))
    for r in fails[: args.show_failures]:
        print("\n---", r["sample"]["conversation_id"], r["sample"]["gold"], "|", r["why"])
        for who, m in r["transcript"]:
            print(f"   {who}: {m[:220]}")
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", default=str(DEFAULT_SAMPLES))
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--show-failures", type=int, default=0)
    sys.exit(asyncio.run(main(ap.parse_args())))
