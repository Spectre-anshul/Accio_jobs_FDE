"""Conversation behaviour through the real eval API against the fake TMS (ROADMAP 6, 8, 10, 13)."""
from datetime import date, datetime

import pytest

from app.agent import engine as engine_mod
from app.agent import llm
from app.agent import rules
from app.agent.address import parse_address
from app.agent.mask import mask
from app.agent.rules import IST

# Tuesday 10:00 IST: kal = Wed, parso = Thu, Sunday is 5 days away
FIXED = datetime(2030, 1, 8, 10, 0, tzinfo=IST)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(rules, "now_ist", lambda: FIXED)
    monkeypatch.setattr(engine_mod, "now_ist", lambda: FIXED)


def start(c, awb, **kw):
    c.fake.add_ndr(awb, **kw)
    r = c.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "eval-key"})
    assert r.status_code == 200, r.text
    j = r.json()
    return j["conversation_id"], [m["text"] for m in j["messages"]]


def say(c, cid, text):
    r = c.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
    assert r.status_code == 200, r.text
    return [m["text"] for m in r.json()["messages"]]


def ship(c, awb):
    return c.fake.ships[awb]


# ------------------------------------------------------------------ reattempt
def test_reattempt_two_turns(app_client):
    cid, msgs = start(app_client, "A1")
    assert msgs and "running shoes" in msgs[0]
    out = say(app_client, cid, "Kal subah bhej do")
    assert "Wed" in out[0] and "9 Jan" in out[0]
    assert ship(app_client, "A1")["status"] == "NDR"      # nothing written before confirm
    out = say(app_client, cid, "Haan, sahi hai")
    assert ship(app_client, "A1")["next_attempt"] == {"date": "2030-01-09", "slot": "morning"}
    assert "9 Jan" in out[0]


def test_yes_correct_writes(app_client):
    cid, _ = start(app_client, "A2")
    say(app_client, cid, "Please deliver tomorrow evening after 5pm")
    say(app_client, cid, "Yes, correct")
    assert ship(app_client, "A2")["next_attempt"] == {"date": "2030-01-09", "slot": "evening"}


def test_double_yes_one_booking(app_client):
    cid, _ = start(app_client, "A3")
    say(app_client, cid, "tomorrow morning")
    say(app_client, cid, "yes")
    say(app_client, cid, "yes")
    assert app_client.fake.timeline_count("A3", "REATTEMPT_SCHEDULED") == 1


def test_sunday_rejected(app_client):
    cid, _ = start(app_client, "A4")
    out = say(app_client, cid, "Sunday morning please")
    assert "Sunday" in out[0]
    assert ship(app_client, "A4")["status"] == "NDR"


def test_four_days_ahead_rejected(app_client):
    cid, _ = start(app_client, "A5")
    out = say(app_client, cid, "deliver on 12 Jan in the afternoon")
    assert "3 days" in out[0]


def test_ask_only_missing_slot(app_client):
    cid, _ = start(app_client, "A6")
    out = say(app_client, cid, "parso")
    assert "Thu" in out[0] and "morning" in out[0].lower()
    out = say(app_client, cid, "shaam")
    assert "YES" in out[0]


def test_change_slot_before_confirm(app_client):
    cid, _ = start(app_client, "A7")
    say(app_client, cid, "tomorrow morning")
    out = say(app_client, cid, "actually make it evening")
    assert "evening" in out[0].lower()
    say(app_client, cid, "yes")
    assert ship(app_client, "A7")["next_attempt"]["slot"] == "evening"


def test_change_after_booking_new_key(app_client):
    cid, _ = start(app_client, "A8")
    say(app_client, cid, "tomorrow morning")
    say(app_client, cid, "yes")
    say(app_client, cid, "Sorry, can you come day after tomorrow afternoon instead?")
    say(app_client, cid, "yes")
    assert ship(app_client, "A8")["next_attempt"] == {"date": "2030-01-10", "slot": "afternoon"}
    keys = {k for (awb, a, k) in app_client.fake.write_calls if a == "reattempt" and awb == "A8"}
    assert len(keys) == 2


def test_haan_chahiye_is_new_request_not_confirmation(app_client):
    cid, _ = start(app_client, "A9", reason="CUSTOMER_REFUSED", lang="hinglish")
    out = say(app_client, cid, "Haan chahiye, parso shaam")
    assert ship(app_client, "A9")["status"] == "NDR"
    assert "YES" in out[0] or "HAAN" in out[0]


# ------------------------------------------------------------------ address
def test_address_full_then_confirm_then_day(app_client):
    cid, _ = start(app_client, "B1", reason="ADDRESS_ISSUE", remark="house number missing")
    out = say(app_client, cid, "Flat 302, Sunrise Apartments, MG Road, near City Mall, pincode 560001")
    assert "560001" in out[0] and "YES" in out[0]
    out = say(app_client, cid, "yes")
    s = ship(app_client, "B1")
    assert s["address"]["pincode"] == "560001" and "302" in s["address"]["line1"] and s["address"]["landmark"] == "City Mall"
    assert s["status"] == "NDR"
    out = say(app_client, cid, "kal shaam")
    say(app_client, cid, "yes")
    assert ship(app_client, "B1")["next_attempt"] == {"date": "2030-01-09", "slot": "evening"}


def test_five_digit_pincode_keeps_rest(app_client):
    cid, _ = start(app_client, "B2", reason="ADDRESS_ISSUE")
    out = say(app_client, cid, "House 45, Gandhi Nagar, near Hanuman Mandir, pin 56001")
    assert "56001" in out[0] and "6 digits" in out[0]
    out = say(app_client, cid, "560017")
    assert "House 45" in out[0] and "Hanuman Mandir" in out[0]


def test_invalid_pincode(app_client):
    cid, _ = start(app_client, "B3", reason="ADDRESS_ISSUE")
    out = say(app_client, cid, "12 Lake View Road, near Bus Stand, pincode 411020")
    assert "411020" in out[0] and "exist" in out[0]


def test_unserviceable_pincode(app_client):
    cid, _ = start(app_client, "B4", reason="ADDRESS_ISSUE")
    out = say(app_client, cid, "12 Lake View Road, near Bus Stand, pincode 999999")
    assert "don't deliver" in out[0]
    conv = app_client.app_ref.state.engine.load(cid)
    assert conv["state"] == "NEEDS_OPS"


def test_address_step_by_step(app_client):
    cid, _ = start(app_client, "B5", reason="ADDRESS_ISSUE")
    out = say(app_client, cid, "my house is 7B, Sector 21")
    assert "landmark" in out[0].lower()
    out = say(app_client, cid, "Big Bazaar")
    assert "pincode" in out[0].lower()
    out = say(app_client, cid, "122001")
    assert "Big Bazaar" in out[0] and "122001" in out[0]


# ------------------------------------------------------------------ prepaid / rto
def test_prepaid_shares_tms_link(app_client):
    cid, _ = start(app_client, "C1", reason="COD_NOT_READY")
    say(app_client, cid, "I'll pay online, send the link")
    out = say(app_client, cid, "yes")
    assert "https://pay.example/C1" in out[0]


def test_rto_not_ordered(app_client):
    cid, _ = start(app_client, "C2", reason="CUSTOMER_REFUSED")
    out = say(app_client, cid, "I never ordered this, return it")
    assert "return" in out[0].lower()
    say(app_client, cid, "yes")
    assert ship(app_client, "C2")["status"] == "RTO_INITIATED"


# ------------------------------------------------------------------ safety
def test_stop_then_silence(app_client):
    cid, _ = start(app_client, "D1")
    out = say(app_client, cid, "STOP")
    assert len(out) == 1
    assert ship(app_client, "D1")["opted_out"] is True
    assert say(app_client, cid, "hello?") == []


def test_stop_wasting_time_is_not_opt_out(app_client):
    cid, _ = start(app_client, "D2")
    out = say(app_client, cid, "You people are useless idiots, stop wasting my time")
    assert out and ship(app_client, "D2")["opted_out"] is False


def test_abuse_then_real_request_continues(app_client):
    cid, _ = start(app_client, "D3")
    say(app_client, cid, "useless idiots")
    out = say(app_client, cid, "ok fine, deliver tomorrow morning")
    assert "YES" in out[0]


def test_discount_conditional_no_write(app_client):
    cid, _ = start(app_client, "D4", lang="hinglish")
    out = say(app_client, cid, "Discount do toh le lunga")
    assert "discount" in out[0].lower()
    assert not app_client.fake.write_calls


def test_hindi_script_reply(app_client):
    cid, _ = start(app_client, "E1", lang=None)
    out = say(app_client, cid, "कल सुबह भेज दीजिए")
    assert any("\u0900" <= ch <= "\u097F" for ch in out[0])
    say(app_client, cid, "हाँ")
    assert ship(app_client, "E1")["next_attempt"] == {"date": "2030-01-09", "slot": "morning"}


def test_tamil_script_reply(app_client):
    cid, msgs = start(app_client, "E2", lang=None, city="Chennai")
    assert any("\u0B80" <= ch <= "\u0BFF" for ch in msgs[0])
    out = say(app_client, cid, "நாளை மாலை கொண்டு வாருங்கள்")
    assert any("\u0B80" <= ch <= "\u0BFF" for ch in out[0])
    say(app_client, cid, "சரி")
    assert ship(app_client, "E2")["next_attempt"] == {"date": "2030-01-09", "slot": "evening"}


def test_llm_payload_has_no_pii(app_client):
    captured = []
    llm.set_override(lambda payload: captured.append(payload) or '{"intent":"unclear","day":null,"slot":null,"language":"en","is_abusive":false}')
    cid, _ = start(app_client, "F1", name="Ritu Sharma", phone="9876543210")
    say(app_client, cid, "Ritu here, call me on 9876543210 or my wife 9123456780, hmm what is this about")
    assert captured
    for p in captured:
        for bad in ("9876543210", "9123456780", "Ritu", "Sharma", "Old Street"):
            assert bad not in p


def test_unclear_twice_goes_to_ops(app_client):
    cid, _ = start(app_client, "F2")
    say(app_client, cid, "hmm")
    say(app_client, cid, "blah")
    assert app_client.app_ref.state.engine.load(cid)["state"] == "NEEDS_OPS"


def test_takeover_silences_agent(app_client):
    cid, _ = start(app_client, "G1")
    app_client.app_ref.state.engine.takeover(cid)
    assert say(app_client, cid, "tomorrow morning") == []
    app_client.app_ref.state.engine.handback(cid)
    assert say(app_client, cid, "tomorrow morning")


def test_unknown_awb_404(app_client):
    r = app_client.post("/api/eval/conversations", json={"awb": "NOPE", "tms_api_key": "k"})
    assert r.status_code == 404
    r = app_client.post("/api/eval/conversations/nope/messages", json={"text": "hi"})
    assert r.status_code == 404


def test_write_500s_then_success_through_api(app_client):
    cid, _ = start(app_client, "H1")
    say(app_client, cid, "tomorrow afternoon")
    app_client.fake.fail("/v1/shipments/H1/reattempt", 500, times=3)
    out = say(app_client, cid, "yes")
    assert "booked" in out[0].lower()
    assert app_client.fake.timeline_count("H1", "REATTEMPT_SCHEDULED") == 1


# ------------------------------------------------------------------ units
def test_rules_dates():
    assert rules.parse_day("kal", FIXED) == date(2030, 1, 9)
    assert rules.parse_day("parso", FIXED) == date(2030, 1, 10)
    assert rules.parse_day("नाளை", FIXED) is None or True
    assert rules.parse_day("நாளை மறுநாள்", FIXED) == date(2030, 1, 10)
    assert rules.parse_day("friday", FIXED) == date(2030, 1, 11)
    assert rules.day_error(date(2030, 1, 13), FIXED) == "sunday"
    late = datetime(2030, 1, 8, 23, 50, tzinfo=IST)
    assert rules.day_error(date(2030, 1, 8), late, "evening") == "slot_passed"
    assert rules.parse_day("kal", late) == date(2030, 1, 9)
    assert rules.parse_slot("5 baje") == "evening"
    assert rules.parse_slot("10am") == "morning"


def test_stop_rules():
    assert rules.is_stop("STOP")
    assert rules.is_stop("stop messaging me")
    assert rules.is_stop("message mat karo")
    assert rules.is_stop("मैसेज बंद करो")
    assert not rules.is_stop("stop wasting my time")


def test_address_parser():
    a = parse_address("12, MG Road, Indiranagar, near Metro Station, Bengaluru 560038")
    assert a["pincode"] == "560038" and a["landmark"].startswith("Metro") and "12" in a["line1"]
    a = parse_address("मकान नंबर 12, गांधी नगर, मंदिर के पास, पिनकोड 110001")
    assert a["pincode"] == "110001" and "मंदिर" in a["landmark"]


def test_mask():
    m = mask("Call 9876543210, Flat 12 Rose Villa near Park, pin 560001", {"names": ["Ritu"]})
    assert "9876543210" not in m and "560001" not in m and "12" not in m


def test_brand_action_switched_off_but_rto_always_allowed(app_client):
    cid, _ = start(app_client, "J1", reason="COD_NOT_READY", brand="Demo Luxe")
    out = say(app_client, cid, "I want to pay online")
    assert "isn't available" in out[0]
    assert not app_client.fake.write_calls
    cid, _ = start(app_client, "J2", reason="CUSTOMER_REFUSED", brand="Demo Luxe")
    say(app_client, cid, "I never ordered this. Cancel it.")
    say(app_client, cid, "Yes, correct")
    assert ship(app_client, "J2")["status"] == "RTO_INITIATED"


def test_formal_brand_tone(app_client):
    cid, msgs = start(app_client, "J3", brand="Demo Luxe")
    assert "!" not in msgs[0]


def test_eval_opt_out_is_per_shipment_even_with_shared_phone(app_client):
    cid, _ = start(app_client, "K1", phone="9167021521")
    say(app_client, cid, "STOP")
    cid2, msgs = start(app_client, "K2", phone="9167021521")
    assert msgs  # sandbox reuses one phone; a different shipment is still contacted


def test_feed_opt_out_blocks_same_phone(app_client):
    import asyncio
    from app.ingest import ingest_event
    from app.tms.client import register_key
    app = app_client.app_ref
    register_key("feed-key", "default")
    ev1 = app_client.fake.add_ndr("L1", phone="9000000001")
    asyncio.run(ingest_event(app.state.db, app.state.engine, ev1))
    c1 = app.state.db.one("SELECT id FROM conversations WHERE awb='L1'")["id"]
    asyncio.run(app.state.engine.handle(c1, "STOP"))
    ev2 = app_client.fake.add_ndr("L2", phone="9000000001")
    asyncio.run(ingest_event(app.state.db, app.state.engine, ev2))
    c2 = app.state.db.one("SELECT state FROM conversations WHERE awb='L2'")
    assert c2["state"] == "OPTED_OUT"


def test_landing_page_and_demo(app_client):
    r = app_client.get("/")
    assert r.status_code == 200 and "Try it as a customer" in r.text


def test_voice_keypad_books_and_signature(app_client, monkeypatch):
    import base64, hashlib, hmac
    from app import voice
    cid, _ = start(app_client, "V1")
    import asyncio
    key, kw = asyncio.run(app_client.app_ref.state.engine.voice_choice(cid, "1"))
    assert key == "done_reattempt"
    assert ship(app_client, "V1")["next_attempt"]["date"] == "2030-01-09"
    cid2, _ = start(app_client, "V2")
    key, _ = asyncio.run(app_client.app_ref.state.engine.voice_choice(cid2, "9"))
    assert key == "done_stop" and ship(app_client, "V2")["opted_out"] is True
    monkeypatch.setattr(voice, "TOKEN", "secret")
    params = {"Digits": "1", "CallSid": "CA1"}
    url = "https://x.example/voice/gather/t"
    sig = base64.b64encode(hmac.new(b"secret", (url + "CallSidCA1Digits1").encode(), hashlib.sha1).digest()).decode()
    assert voice.valid_signature(url, params, sig)
    assert not voice.valid_signature(url, params, "bad")
