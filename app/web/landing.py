"""Public landing page with live metrics, a 'try it as a customer' demo, and Twilio voice webhooks."""
from __future__ import annotations

import time
from html import escape as e

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import voice
from app.shipments import normalize_ndr, upsert_shipment
from app.tms.client import DEFAULT_REF, TMSError, get_client, has_key
from app.web.routes import authed, metrics

REASONS = [
    ("CUSTOMER_NOT_REACHABLE", "Courier couldn't reach me"),
    ("ADDRESS_ISSUE", "Courier couldn't find my address"),
    ("COD_NOT_READY", "I didn't have cash ready"),
    ("CUSTOMER_REFUSED", "I refused it at the door"),
    ("FUTURE_DELIVERY_REQUESTED", "I asked for a later delivery"),
]
LANGS = [("en", "English"), ("hi", "हिन्दी (Hindi)"), ("ta", "தமிழ் (Tamil)"), ("", "Unknown → bilingual opener")]
TRY_LINES = {
    "CUSTOMER_NOT_REACHABLE": ["kal shaam bhej do", "Yes, correct", "Sunday morning?", "STOP"],
    "ADDRESS_ISSUE": ["Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 41102", "Sorry, 411021", "पता गलत है। House 14, 2nd Cross, SBI ATM के पास, पिनकोड 999999"],
    "COD_NOT_READY": ["Can I pay online?", "Discount do toh le lunga", "नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?"],
    "CUSTOMER_REFUSED": ["I never ordered this. Cancel it.", "Haan chahiye, parso shaam", "இந்த பொருளை நான் ஆர்டர் செய்யவே இல்லை"],
    "FUTURE_DELIVERY_REQUESTED": ["Friday 5 baje", "நாளை காலை அனுப்புங்கள்", "You people are useless idiots, stop wasting my time"],
}
_last_demo = [0.0]

CSS = """
*{box-sizing:border-box}body{margin:0;font:15px/1.55 Inter,system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#0f172a;background:#f6f7fb}
a{color:#1d4ed8;text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1120px;margin:0 auto;padding:0 22px}
nav{display:flex;justify-content:space-between;align-items:center;padding:18px 0}
nav b{font-size:17px;letter-spacing:-.01em}nav .links a{margin-left:18px;color:#334155;font-weight:500}
.hero{background:radial-gradient(1200px 400px at 10% -10%,#dbeafe 0,transparent 60%),radial-gradient(900px 400px at 100% 0,#dcfce7 0,transparent 55%),#fff;border-bottom:1px solid #e5e7eb}
.hero .grid{display:grid;grid-template-columns:1.15fr .85fr;gap:36px;padding:34px 0 46px;align-items:center}
h1{font-size:42px;line-height:1.1;letter-spacing:-.03em;margin:8px 0 14px}h1 em{font-style:normal;color:#16a34a}
.lead{font-size:17px;color:#334155;max-width:560px}
.tag{display:inline-block;background:#eef2ff;color:#3730a3;border-radius:99px;padding:3px 12px;font-size:12.5px;font-weight:600}
.btn{display:inline-block;background:#16a34a;color:#fff;border:0;border-radius:10px;padding:12px 18px;font-weight:600;font-size:15px;cursor:pointer}
.btn:hover{background:#15803d;text-decoration:none}.btn.ghost{background:#fff;color:#0f172a;border:1px solid #cbd5e1}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:14px;padding:20px;box-shadow:0 1px 2px rgba(15,23,42,.04)}
.try label{display:block;font-size:13px;font-weight:600;color:#475569;margin:10px 0 4px}
.try select{width:100%;padding:10px;border:1px solid #cbd5e1;border-radius:9px;font:inherit;background:#fff}
.phone{background:#efeae2;border-radius:12px;padding:12px;margin-top:14px;font-size:13.5px}
.bub{background:#fff;border-radius:8px;padding:7px 10px;margin:5px 0;max-width:90%;box-shadow:0 1px .5px rgba(0,0,0,.1)}
.bub.me{background:#d9fdd3;margin-left:auto}
.stats{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin:-26px 0 30px}
.stat{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:14px}.stat .v{font-size:24px;font-weight:700;letter-spacing:-.02em}.stat .k{font-size:12.5px;color:#64748b}
h2{font-size:24px;letter-spacing:-.02em;margin:34px 0 14px}
.steps{display:grid;grid-template-columns:repeat(5,1fr);gap:12px}.step .n{width:26px;height:26px;border-radius:50%;background:#0f172a;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;margin-bottom:8px}
.step h4{margin:0 0 4px}.step p{margin:0;color:#475569;font-size:13.5px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:16px}
ul.ticks{list-style:none;padding:0;margin:0}ul.ticks li{padding:6px 0 6px 26px;position:relative;color:#334155}ul.ticks li:before{content:"✓";position:absolute;left:0;color:#16a34a;font-weight:700}
.pill{display:inline-block;border:1px solid #cbd5e1;border-radius:99px;padding:2px 10px;font-size:12.5px;margin:3px 4px 3px 0;background:#fff;cursor:pointer}
code{background:#f1f5f9;padding:1px 6px;border-radius:5px;font-size:13px}
footer{color:#64748b;font-size:13px;padding:30px 0 40px}
@media(max-width:900px){.hero .grid,.two{grid-template-columns:1fr}.stats{grid-template-columns:repeat(2,1fr)}.steps{grid-template-columns:1fr 1fr}h1{font-size:32px}}
"""


def make_router() -> APIRouter:
    r = APIRouter()

    @r.get("/", response_class=HTMLResponse)
    async def landing(request: Request, err: str = ""):
        m = metrics(request.app.state.db)
        stat = lambda v, k: f"<div class='stat'><div class='v'>{e(str(v))}</div><div class='k'>{e(k)}</div></div>"  # noqa: E731
        stats = "".join([
            stat(m["contacted"], "customers contacted"), stat(m["resolved"], "outcomes written to TMS"),
            stat(m["rescued"], "shipments rescued"), stat(f"{m['rescued_pct']}%", "rescued / contacted"),
            stat(f"{m['median_minutes_to_resolve']} min" if m["median_minutes_to_resolve"] is not None else "–", "median time to resolve"),
            stat(f"₹{m['cost_per_rescue_inr']:.2f}" if m["cost_per_rescue_inr"] is not None else "₹0.00", "AI cost per rescue"),
        ])
        reasons = "".join(f"<option value='{k}'>{e(v)}</option>" for k, v in REASONS)
        langs = "".join(f"<option value='{k}'>{e(v)}</option>" for k, v in LANGS)
        demo_ok = has_key(DEFAULT_REF)
        errmsg = "<p style='color:#b91c1c;font-size:13px'>The TMS sandbox is busy (rate limit). Try again in a few seconds.</p>" if err else ""
        ideas = "".join(f"<span class='pill'>{e(x)}</span>" for k in ("CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "COD_NOT_READY") for x in TRY_LINES[k][:2])
        html = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dellivery NDR Rescue</title><style>{CSS}</style></head><body>
<div class="hero"><div class="wrap">
<nav><b>📦 Dellivery · NDR Rescue</b><div class="links"><a href="#try">Try it</a><a href="#how">How it works</a><a href="/ops">Ops console</a><a href="https://github.com/Spectre-anshul/Accio_jobs_FDE" target="_blank">GitHub</a></div></nav>
<div class="grid"><div>
<span class="tag">Live pilot · connected to the Dellivery TMS sandbox</span>
<h1>Failed delivery? <em>Fixed in one chat.</em></h1>
<p class="lead">When a courier can't deliver, we message the customer within minutes, in English, Hinglish, Hindi or Tamil. We agree a new slot, a corrected address or online payment, confirm it back, and write it to the TMS exactly once. The NDR desk sees everything and can take over any chat.</p>
<p style="margin-top:22px"><a class="btn" href="#try">Try it as a customer →</a> &nbsp; <a class="btn ghost" href="/ops">Open the ops console</a></p>
</div>
<div class="card try" id="try"><b>Be the customer</b><div style="color:#64748b;font-size:13px">Creates a fresh failed delivery in the TMS sandbox and opens your chat.</div>
<form method="post" action="/demo/start"><label>What went wrong?</label><select name="reason">{reasons}</select>
<label>Customer's language in the feed</label><select name="language">{langs}</select>
<p style="margin:14px 0 0"><button class="btn" style="width:100%" {'disabled' if not demo_ok else ''}>Start chat</button></p></form>{errmsg}
<div class="phone"><div class="bub">Hi Kavya, this is Wakefit delivery support. Our courier tried to deliver your Kurta but couldn't reach you. When should we try again?</div>
<div class="bub me">kal shaam bhej do</div><div class="bub">Confirm kar rahe hain: aapka Kurta Mon, 28 Dec, shaam (4–8 baje) mein dobara deliver karenge. YES/HAAN likhein.</div></div>
</div></div></div></div>
<div class="wrap">
<div class="stats">{stats}</div>
<h2 id="how">How it works</h2>
<div class="steps">
<div class="card step"><div class="n">1</div><h4>Detect</h4><p>Polls the NDR feed (all 2,000+ events, paginated) and listens to the <code>ndr.created</code> webhook. Duplicates are ignored.</p></div>
<div class="card step"><div class="n">2</div><h4>Reach out</h4><p>Opener picked by failure reason and courier remark, in the customer's language, or bilingual when unknown.</p></div>
<div class="card step"><div class="n">3</div><h4>Understand</h4><p>Rules read dates (kal, परसों, நாளை), slots, pincodes, STOP and yes/no. An LLM sees only masked text, and only as a fallback.</p></div>
<div class="card step"><div class="n">4</div><h4>Confirm & write</h4><p>Reads the exact date, slot or address back. On "yes", writes once with an idempotency key saved before sending.</p></div>
<div class="card step"><div class="n">5</div><h4>Hand off</h4><p>One reminder, then a voice call (keypad 1/2/9). Unclear or failed cases go to the ops queue, where a person takes over.</p></div>
</div>
<div class="two" style="margin-top:16px">
<div class="card"><h3 style="margin-top:0">Safe by design</h3><ul class="ticks">
<li>Never double-books: same key on every retry, a unique row per outcome, and the shipment is read before a re-attempt</li>
<li>Phone numbers, names and addresses masked before any AI call</li>
<li>STOP is honoured at once and synced to the TMS; "stop wasting my time" is not an opt-out</li>
<li>No refunds, discounts or free delivery promised: every reply comes from fixed templates</li>
<li>Re-attempts only today to +3 days, no Sundays, no slot that has already passed</li></ul></div>
<div class="card"><h3 style="margin-top:0">Measured</h3><ul class="ticks">
<li><b>300/300</b> sample conversations right (all 9 outcome types, 4 languages): <a href="https://github.com/Spectre-anshul/Accio_jobs_FDE/blob/main/docs/eval_results.md" target="_blank">eval results</a></li>
<li><b>11/11</b> live scenarios against the real TMS sandbox</li>
<li><b>47</b> automated tests: lost responses, 500s, 429s, double "yes", pincodes, opt-out</li>
<li>AI cost per rescue: <b>₹0.00</b> on the samples (target under ₹10)</li></ul>
<p style="margin-bottom:0">Things to type in the demo: {ideas}</p></div></div>
<footer>Built for the Dellivery NDR pilot · <a href="https://github.com/Spectre-anshul/Accio_jobs_FDE/blob/main/docs/discovery.md" target="_blank">discovery note</a> · <a href="/health">health</a> · eval API at <code>/api/eval/conversations</code></footer>
</div></body></html>"""
        return HTMLResponse(html)

    @r.post("/demo/start")
    async def demo_start(request: Request, reason: str = Form("CUSTOMER_NOT_REACHABLE"), language: str = Form("en")):
        if reason not in dict(REASONS) or language not in ("en", "hi", "ta", ""):
            raise HTTPException(400, "bad choice")
        if not has_key(DEFAULT_REF) or time.monotonic() - _last_demo[0] < 3:
            return RedirectResponse("/?err=1#try", 303)
        _last_demo[0] = time.monotonic()
        body = {"reason_code": reason, "customer_name": "Demo Customer"}
        if language:
            body["language"] = language
        try:
            ev = await get_client(DEFAULT_REF).sandbox_ndr(body)
        except TMSError:
            return RedirectResponse("/?err=1#try", 303)
        ev = ev.get("data", ev) if isinstance(ev, dict) else ev
        n = normalize_ndr(ev)
        if not language:
            n["preferred_language"] = None
        db, engine = request.app.state.db, request.app.state.engine
        ship, _ = upsert_shipment(db, DEFAULT_REF, n)
        conv, _ = await engine.start(ship, DEFAULT_REF, channel="demo")
        return RedirectResponse(f"/chat/{conv['token']}", 303)

    # ------------------------------------------------------------ voice webhooks (Twilio)
    def _conv_by_token(request: Request, token: str) -> dict:
        c = request.app.state.db.one("SELECT * FROM conversations WHERE token=?", (token,))
        if not c:
            raise HTTPException(404)
        return c

    async def _check_sig(request: Request) -> dict:
        form = dict(await request.form())
        url = f"{voice.settings.public_base_url}{request.url.path}"
        if not voice.valid_signature(url, {k: str(v) for k, v in form.items()}, request.headers.get("X-Twilio-Signature", "")):
            raise HTTPException(403, "bad signature")
        return form

    @r.post("/voice/twiml/{token}")
    async def voice_twiml(token: str, request: Request):
        await _check_sig(request)
        c = _conv_by_token(request, token)
        engine = request.app.state.engine
        from app.shipments import load_shipment
        ship = load_shipment(request.app.state.db, c["tenant"], c["awb"]) or {}
        lang = c.get("language")
        off = voice.offer()
        kw = engine.ctx(engine.load(c["id"]), ship)
        day = voice.spoken_day(off[0], lang) if off else ""
        slot = voice.SLOT_SPOKEN[voice.vlang(lang)][off[1]] if off else ""
        prompt = voice.say("prompt", lang, brand=kw["brand"], item=kw["item"], day=day, slot=slot)
        action = f"{voice.settings.public_base_url}/voice/gather/{token}"
        body = (f'<Gather numDigits="1" action="{action}" method="POST" timeout="8">{voice.twiml_say(prompt, lang)}</Gather>'
                f'{voice.twiml_say(voice.say("no_input", lang), lang)}<Hangup/>')
        return Response(voice.twiml(body), media_type="application/xml")

    @r.post("/voice/gather/{token}")
    async def voice_gather(token: str, request: Request):
        form = await _check_sig(request)
        c = _conv_by_token(request, token)
        key, kw = await request.app.state.engine.voice_choice(c["id"], str(form.get("Digits", "")))
        lang = c.get("language")
        kw.setdefault("day", "")
        kw.setdefault("slot", "")
        return Response(voice.twiml(voice.twiml_say(voice.say(key, lang, **kw), lang) + "<Hangup/>"), media_type="application/xml")

    @r.post("/ops/c/{cid}/call")
    async def ops_call(cid: str, request: Request):
        if not authed(request):
            return RedirectResponse("/ops/login", 303)
        engine = request.app.state.engine
        async with engine.lock(cid):
            c = engine.load(cid)
            c["draft"].pop("voice_called", None)
            await engine.maybe_call(c)
            engine.save(c)
        return RedirectResponse(f"/ops/c/{cid}", 303)

    return r
