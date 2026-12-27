"""Customer chat page (/chat/{token}) and password-protected ops console (/ops)."""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import statistics
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from app.config import settings
from app.db import loads
from app.ingest import ingest_event
from app.shipments import load_shipment
from app.tms.client import DEFAULT_REF, TMSError, get_client, has_key

IST = timezone(timedelta(hours=5, minutes=30))
e = html.escape

CSS = """
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1d2433;background:#f4f6fa}
a{color:#2557d6;text-decoration:none}a:hover{text-decoration:underline}
header{background:#14213d;color:#fff;padding:10px 18px;display:flex;gap:18px;align-items:center}
header b{font-size:16px}header a{color:#cfd8ef}main{padding:16px 18px;max-width:1400px;margin:auto}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:14px}
.card{background:#fff;border:1px solid #e2e6ef;border-radius:8px;padding:10px 12px}.card .v{font-size:22px;font-weight:600}
.card .k{color:#5b6475;font-size:12px}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e2e6ef;border-radius:8px;overflow:hidden}
th,td{padding:7px 9px;border-bottom:1px solid #eef1f6;text-align:left;vertical-align:top}th{background:#f8f9fc;font-weight:600;font-size:12px;color:#5b6475}
tr:hover td{background:#fafbff}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:#eef1f6}
.s-RESOLVED{background:#dff5e6;color:#17663a}.s-NEEDS_OPS{background:#ffe7d6;color:#9a3d00}.s-OPTED_OUT{background:#eee;color:#666}
.s-CONFIRMING{background:#e6edff;color:#2244aa}.s-WRITING{background:#fff4c2;color:#7a5b00}.s-CLOSED{background:#f1e6ff;color:#5b2a9a}
form.filters{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}select,input,textarea,button{font:inherit;padding:6px 8px;border:1px solid #cdd3df;border-radius:6px}
button{background:#2557d6;color:#fff;border:0;cursor:pointer}button.sec{background:#fff;color:#2557d6;border:1px solid #2557d6}button.warn{background:#c2410c}
.grid{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:14px}
.panel{background:#fff;border:1px solid #e2e6ef;border-radius:8px;padding:12px}
.msgs{display:flex;flex-direction:column;gap:6px;max-height:60vh;overflow:auto;padding:6px;background:#efeae2;border-radius:6px}
.b{max-width:80%;padding:7px 10px;border-radius:8px;white-space:pre-wrap;box-shadow:0 1px 1px rgba(0,0,0,.08)}
.b.customer{align-self:flex-start;background:#fff}.b.agent{align-self:flex-end;background:#d9fdd3}.b.operator{align-self:flex-end;background:#cfe3ff}
.b small{display:block;color:#667;font-size:11px;margin-top:2px}
.tl{font-size:12.5px}.tl td{padding:5px 7px}.src-tms td:first-child{border-left:3px solid #f59e0b}.src-us td:first-child{border-left:3px solid #2557d6}
code{font-size:12px;background:#f2f4f8;padding:1px 4px;border-radius:4px}.muted{color:#6b7385}.defs{font-size:12px;color:#5b6475}
"""


def page(title: str, body: str, refresh: int | None = None) -> HTMLResponse:
    meta = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title>{meta}<style>{CSS}</style></head><body>
<header><b>Dellivery NDR Rescue</b><a href="/ops">Conversations</a><a href="/ops?queue=needs_ops">Needs ops</a><a href="/ops/metrics">Metrics JSON</a><a href="/ops/logout">Log out</a></header>
<main>{body}</main></body></html>""")


def ist(ts: str | None) -> str:
    if not ts:
        return ""
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(IST).strftime("%d %b %H:%M:%S IST")
    except ValueError:
        return str(ts)


def _sig() -> str:
    return hmac.new(settings.secret.encode(), b"ops-session", hashlib.sha256).hexdigest()


def authed(req: Request) -> bool:
    return bool(settings.console_password) and hmac.compare_digest(req.cookies.get("ops", ""), _sig())


class ChatMsg(BaseModel):
    text: str


def metrics(db) -> dict:
    convs = db.q("SELECT state, outcome, contacted_at, resolved_at FROM conversations WHERE channel != 'eval'")
    allc = db.q("SELECT state, outcome, contacted_at, resolved_at FROM conversations")
    def calc(rows):
        contacted = [r for r in rows if r["contacted_at"]]
        resolved = [r for r in rows if r["resolved_at"]]
        rescued = [r for r in resolved if any(a in (r["outcome"] or "") for a in ("reattempt", "address", "payment-mode"))]
        durs = []
        for r in resolved:
            try:
                durs.append((datetime.fromisoformat(r["resolved_at"]) - datetime.fromisoformat(r["contacted_at"])).total_seconds() / 60)
            except (TypeError, ValueError):
                pass
        return contacted, resolved, rescued, durs
    contacted, resolved, rescued, durs = calc(allc)
    cost = db.one("SELECT COALESCE(SUM(cost_inr),0) AS c, COUNT(*) AS n FROM llm_calls")
    return {
        "contacted": len(contacted),
        "resolved": len(resolved),
        "rescued": len(rescued),
        "rto": sum(1 for r in resolved if "rto" in (r["outcome"] or "")),
        "rescued_pct": round(100 * len(rescued) / len(contacted), 1) if contacted else 0.0,
        "median_minutes_to_resolve": round(statistics.median(durs), 1) if durs else None,
        "needs_ops": sum(1 for r in allc if r["state"] == "NEEDS_OPS"),
        "opted_out": sum(1 for r in allc if r["state"] == "OPTED_OUT"),
        "llm_calls": cost["n"],
        "llm_cost_inr": round(cost["c"], 2),
        "cost_per_rescue_inr": round(cost["c"] / len(rescued), 3) if rescued else None,
        "non_eval_conversations": len(convs),
    }


def make_router() -> APIRouter:
    r = APIRouter()

    # ------------------------------------------------------------ customer chat
    def conv_by_token(req: Request, token: str) -> dict:
        c = req.app.state.db.one("SELECT * FROM conversations WHERE token=?", (token,))
        if not c:
            raise HTTPException(404)
        return c

    @r.get("/chat/{token}", response_class=HTMLResponse)
    async def chat_page(token: str, request: Request):
        c = conv_by_token(request, token)
        ship = load_shipment(request.app.state.db, c["tenant"], c["awb"]) or {}
        return HTMLResponse(CHAT_HTML.replace("__BRAND__", e(ship.get("brand") or "Delivery")).replace("__TOKEN__", e(token)))

    @r.get("/chat/{token}/messages")
    async def chat_messages(token: str, request: Request):
        c = conv_by_token(request, token)
        rows = request.app.state.db.q("SELECT sender, text, created_at FROM messages WHERE conversation_id=? ORDER BY id", (c["id"],))
        return {"messages": [{"sender": m["sender"], "text": m["text"], "time": ist(m["created_at"])[10:16]} for m in rows],
                "state": c["state"]}

    @r.post("/chat/{token}/messages")
    async def chat_send(token: str, body: ChatMsg, request: Request):
        c = conv_by_token(request, token)
        text = body.text.strip()[:1000]
        if not text:
            return {"messages": []}
        msgs = await request.app.state.engine.handle(c["id"], text)
        return {"messages": [{"text": m} for m in msgs]}

    # ------------------------------------------------------------ ops auth
    @r.get("/ops/login", response_class=HTMLResponse)
    async def login_page(err: str = ""):
        msg = "<p style='color:#b91c1c'>Wrong password</p>" if err else ""
        if not settings.console_password:
            msg = "<p style='color:#b91c1c'>CONSOLE_PASSWORD is not set on the server.</p>"
        return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><title>Ops login</title><style>{CSS}</style></head>
<body><main style="max-width:360px;margin-top:12vh"><div class="panel"><h2>Ops console</h2>{msg}
<form method="post" action="/ops/login"><input type="password" name="password" placeholder="Password" style="width:100%" autofocus>
<p><button style="width:100%">Log in</button></p></form></div></main></body></html>""")

    @r.post("/ops/login")
    async def login(password: str = Form("")):
        if settings.console_password and hmac.compare_digest(password, settings.console_password):
            resp = RedirectResponse("/ops", 303)
            resp.set_cookie("ops", _sig(), httponly=True, samesite="lax", max_age=12 * 3600)
            return resp
        return RedirectResponse("/ops/login?err=1", 303)

    @r.get("/ops/logout")
    async def logout():
        resp = RedirectResponse("/ops/login", 303)
        resp.delete_cookie("ops")
        return resp

    def guard(req: Request):
        if not authed(req):
            raise HTTPException(303, headers={"Location": "/ops/login"})

    # ------------------------------------------------------------ ops list
    @r.get("/ops", response_class=HTMLResponse)
    async def ops_list(request: Request, brand: str = "", reason: str = "", language: str = "", state: str = "",
                       outcome: str = "", q: str = "", queue: str = "", channel: str = ""):
        guard(request)
        db = request.app.state.db
        where, args = ["1=1"], []
        if queue == "needs_ops":
            where.append("c.state='NEEDS_OPS'")
        for col, val in (("s.brand", brand), ("s.reason_code", reason), ("c.language", language), ("c.state", state),
                         ("c.channel", channel)):
            if val:
                where.append(f"{col}=?")
                args.append(val)
        if outcome:
            where.append("c.outcome LIKE ?")
            args.append(f"%{outcome}%")
        if q:
            where.append("c.awb LIKE ?")
            args.append(f"%{q.strip()}%")
        rows = db.q(f"""SELECT c.*, s.brand, s.reason_code, s.attempted_at FROM conversations c
                        LEFT JOIN shipments s ON s.tenant=c.tenant AND s.awb=c.awb
                        WHERE {' AND '.join(where)} ORDER BY c.updated_at DESC LIMIT 300""", args)
        opts = lambda col: [x["v"] for x in db.q(f"SELECT DISTINCT {col} AS v FROM conversations c LEFT JOIN shipments s ON s.tenant=c.tenant AND s.awb=c.awb WHERE {col} IS NOT NULL ORDER BY 1")]
        def sel(name, col, cur):
            o = "".join(f"<option {'selected' if v == cur else ''}>{e(str(v))}</option>" for v in opts(col))
            return f"<select name='{name}'><option value=''>{name}: all</option>{o}</select>"
        m = metrics(db)
        cards = "".join(f"<div class='card'><div class='v'>{e(str(v if v is not None else '–'))}</div><div class='k'>{e(k)}</div></div>" for k, v in [
            ("Contacted", m["contacted"]), ("Resolved", m["resolved"]), ("Rescued", m["rescued"]),
            ("Rescued %", f"{m['rescued_pct']}%"), ("Median time to resolve", f"{m['median_minutes_to_resolve']} min" if m["median_minutes_to_resolve"] is not None else None),
            ("Needs ops", m["needs_ops"]), ("Opted out", m["opted_out"]), ("₹ per rescue (LLM)", m["cost_per_rescue_inr"])])
        now = datetime.now(timezone.utc)
        trs = []
        for c in rows:
            try:
                age = now - datetime.fromisoformat(c["created_at"])
                age_s = f"{int(age.total_seconds() // 3600)}h {int(age.total_seconds() % 3600 // 60)}m"
            except ValueError:
                age_s = ""
            late = ""
            if c.get("attempted_at") and c.get("contacted_at"):
                try:
                    gap = datetime.fromisoformat(c["contacted_at"]) - datetime.fromisoformat(str(c["attempted_at"]).replace("Z", "+00:00"))
                    late = " <span class='pill s-NEEDS_OPS' title='contacted >30 min after attempt'>late</span>" if gap.total_seconds() > 1800 else ""
                except (ValueError, TypeError):
                    pass
            trs.append(f"<tr><td><a href='/ops/c/{e(c['id'])}'>{e(c['awb'])}</a>{late}</td><td>{e(c.get('brand') or '')}</td>"
                       f"<td>{e(c.get('reason_code') or '')}</td><td>{e(c.get('language') or '–')}</td>"
                       f"<td><span class='pill s-{e(c['state'])}'>{e(c['state'])}</span>{' 👤' if c['owner'] == 'human' else ''}"
                       f"{' <span class=muted>(' + e(c['needs_ops_reason'] or '') + ')</span>' if c['state'] == 'NEEDS_OPS' else ''}</td>"
                       f"<td>{e(c.get('outcome') or '')}</td><td>{e(c['channel'])}</td><td>{age_s}</td></tr>")
        filters = f"""<form class="filters">{sel('brand', 's.brand', brand)}{sel('reason', 's.reason_code', reason)}
        {sel('language', 'c.language', language)}{sel('state', 'c.state', state)}{sel('channel', 'c.channel', channel)}
        <input name="outcome" placeholder="outcome" value="{e(outcome)}"><input name="q" placeholder="AWB search" value="{e(q)}">
        {'<input type=hidden name=queue value=needs_ops>' if queue else ''}<button>Filter</button><a href="/ops" style="align-self:center">reset</a></form>"""
        demo = "<form method='post' action='/ops/demo' style='display:inline'><button class='sec'>+ New sandbox NDR</button></form>" if has_key(DEFAULT_REF) else ""
        defs = ("<p class='defs'><b>Contacted</b>: first message sent. <b>Resolved</b>: a final outcome was written to the TMS. "
                "<b>Rescued</b>: reattempt, address or prepaid written (RTO is resolved, not rescued). <b>Rescued %</b> = rescued / contacted. "
                "<b>Time to resolve</b> = resolved_at − contacted_at. Real delivery success needs courier results the sandbox does not provide. "
                "₹ per rescue counts LLM cost only; WhatsApp fees would be extra.</p>")
        title = "Needs ops queue" if queue else "Conversations"
        body = f"""<div class="cards">{cards}</div>{defs}<h2 style="display:flex;justify-content:space-between">{title} ({len(rows)}) {demo}</h2>{filters}
        <table><tr><th>AWB</th><th>Brand</th><th>Reason</th><th>Lang</th><th>State</th><th>Outcome</th><th>Channel</th><th>Age</th></tr>{''.join(trs)}</table>"""
        return page(title, body, refresh=20)

    @r.get("/ops/metrics")
    async def ops_metrics(request: Request):
        guard(request)
        return JSONResponse(metrics(request.app.state.db))

    @r.post("/ops/demo")
    async def ops_demo(request: Request):
        guard(request)
        db, engine = request.app.state.db, request.app.state.engine
        try:
            ev = await get_client(DEFAULT_REF).sandbox_ndr()
        except TMSError as ex:
            raise HTTPException(502, f"sandbox error {ex.code}")
        ev = ev.get("data", ev) if isinstance(ev, dict) else ev
        await ingest_event(db, engine, ev, source="sandbox")
        c = db.one("SELECT id FROM conversations WHERE awb=? ORDER BY created_at DESC LIMIT 1", (str(ev.get("awb")),))
        return RedirectResponse(f"/ops/c/{c['id']}" if c else "/ops", 303)

    # ------------------------------------------------------------ conversation view
    @r.get("/ops/c/{cid}", response_class=HTMLResponse)
    async def ops_conv(cid: str, request: Request):
        guard(request)
        db = request.app.state.db
        c = db.one("SELECT * FROM conversations WHERE id=?", (cid,))
        if not c:
            raise HTTPException(404)
        ship = load_shipment(db, c["tenant"], c["awb"]) or {}
        msgs = db.q("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (cid,))
        bubbles = "".join(f"<div class='b {e(m['sender'])}'>{e(m['text'])}<small>{e(m['sender'])} · {ist(m['created_at'])}</small></div>" for m in msgs)
        # timeline: ours + TMS
        evs = db.q("SELECT * FROM events WHERE tenant=? AND awb=? ORDER BY id", (c["tenant"], c["awb"]))
        tl = [(x["created_at"], "us", x["type"], loads(x["detail_json"], {})) for x in evs]
        tms_note = ""
        if has_key(c["key_ref"]):
            try:
                s = await get_client(c["key_ref"]).get_shipment(c["awb"])
                tms_note = f"TMS status <b>{e(str(s.get('status')))}</b>, next_attempt <code>{e(json.dumps(s.get('next_attempt')))}</code>, opted_out <code>{e(str(s.get('opted_out')))}</code>"
                for item in s.get("timeline") or []:
                    ts = item.get("at") or item.get("timestamp") or item.get("created_at") or ""
                    tl.append((str(ts), "tms", str(item.get("event") or item.get("type") or item.get("status") or "tms"),
                               {k: v for k, v in item.items() if k not in ("at", "timestamp", "created_at")}))
            except TMSError as ex:
                tms_note = f"<span class='muted'>TMS timeline unavailable ({e(ex.code)})</span>"
        else:
            tms_note = "<span class='muted'>TMS key for this conversation is not loaded (evaluator keys live in memory only).</span>"

        def key(x):
            try:
                return datetime.fromisoformat(x[0].replace("Z", "+00:00")).astimezone(timezone.utc)
            except (ValueError, AttributeError):
                return datetime.min.replace(tzinfo=timezone.utc)
        tl.sort(key=key)
        tl_rows = "".join(f"<tr class='src-{src}'><td>{e(ist(ts))}<br><span class=muted>{e(str(ts))} UTC</span></td><td>{'TMS' if src == 'tms' else 'agent'}</td>"
                          f"<td><b>{e(typ)}</b><br><code>{e(json.dumps(det, ensure_ascii=False)[:300])}</code></td></tr>" for ts, src, typ, det in tl)
        ob = db.q("SELECT * FROM outbox WHERE conversation_id=? ORDER BY id", (cid,))
        ob_rows = "".join(f"<tr><td>{e(o['action'])}</td><td>v{o['outcome_version']}</td><td><code>{e(o['idempotency_key'])}</code></td>"
                          f"<td>{e(o['status'])}</td><td>{o['tries']}</td><td>{e(o['last_error'] or '')}</td></tr>" for o in ob)
        cust, addr = ship.get("customer") or {}, ship.get("address") or {}
        is_human = c["owner"] == "human"
        controls = ""
        if c["opted_out"]:
            controls = "<p class='muted'>Customer opted out. Nobody can message them.</p>"
        elif is_human:
            controls = f"""<form method="post" action="/ops/c/{e(cid)}/send" style="display:flex;gap:6px;margin-top:8px">
            <input name="text" style="flex:1" placeholder="Type as operator…" autofocus><button>Send</button></form>
            <form method="post" action="/ops/c/{e(cid)}/handback" style="margin-top:6px"><button class="sec">Hand back to agent</button></form>"""
        else:
            controls = f"<form method='post' action='/ops/c/{e(cid)}/takeover' style='margin-top:8px'><button class='warn'>Take over (pause agent)</button></form>"
        chat_link = f"/chat/{c['token']}"
        body = f"""<p><a href="/ops">← back</a></p>
        <h2>{e(c['awb'])} · {e(ship.get('brand') or '')} <span class='pill s-{e(c['state'])}'>{e(c['state'])}</span>
        <span class='pill'>owner: {e(c['owner'])}</span> <span class='pill'>lang: {e(c['language'] or '–')}</span></h2>
        <div class="grid"><div class="panel"><h3>Conversation <a style="font-size:12px" href="{e(chat_link)}" target="_blank">open customer chat ↗</a></h3>
        <div class="msgs">{bubbles}</div>{controls}</div>
        <div class="panel"><h3>Shipment</h3><table class="tl">
        <tr><td>Reason</td><td>{e(ship.get('reason_code') or '')} — {e(ship.get('remark') or '')}</td></tr>
        <tr><td>Attempt</td><td>#{e(str(ship.get('attempt_no') or ''))} at {e(ist(ship.get('attempted_at')))}</td></tr>
        <tr><td>Customer</td><td>{e(cust.get('name') or '')} · {e(cust.get('phone') or '')} · pref {e(str(ship.get('preferred_language') or '–'))}</td></tr>
        <tr><td>Address (feed)</td><td>{e(', '.join(str(v) for v in addr.values() if v))}</td></tr>
        <tr><td>Item</td><td>{e(ship.get('item') or '')}</td></tr>
        <tr><td>Outcome</td><td>{e(c['outcome'] or '–')} (version {c['outcome_version']})</td></tr>
        <tr><td>TMS</td><td>{tms_note}</td></tr></table>
        <h3>Write-backs (outbox)</h3><table class="tl"><tr><th>Action</th><th>Ver</th><th>Idempotency key</th><th>Status</th><th>Tries</th><th>Error</th></tr>{ob_rows}</table>
        </div></div>
        <div class="panel" style="margin-top:14px"><h3>Timeline (agent + TMS, sorted by time)</h3><table class="tl">{tl_rows}</table></div>"""
        return page(f"{c['awb']} · ops", body)

    @r.post("/ops/c/{cid}/takeover")
    async def takeover(cid: str, request: Request):
        guard(request)
        request.app.state.engine.takeover(cid)
        return RedirectResponse(f"/ops/c/{cid}", 303)

    @r.post("/ops/c/{cid}/handback")
    async def handback(cid: str, request: Request):
        guard(request)
        request.app.state.engine.handback(cid)
        return RedirectResponse(f"/ops/c/{cid}", 303)

    @r.post("/ops/c/{cid}/send")
    async def op_send(cid: str, request: Request, text: str = Form("")):
        guard(request)
        if text.strip():
            if not request.app.state.engine.operator_send(cid, text.strip()[:1000]):
                raise HTTPException(403, "customer opted out")
        return RedirectResponse(f"/ops/c/{cid}", 303)

    return r


CHAT_HTML = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__BRAND__ delivery</title><style>
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#d1d7db;height:100vh;display:flex;justify-content:center}
.app{width:100%;max-width:480px;height:100vh;display:flex;flex-direction:column;background:#efeae2}
.top{background:#008069;color:#fff;padding:12px 14px;display:flex;align-items:center;gap:10px}
.av{width:36px;height:36px;border-radius:50%;background:#fff3;display:flex;align-items:center;justify-content:center;font-weight:700}
.top small{display:block;opacity:.85;font-size:12px}
#list{flex:1;overflow:auto;padding:12px 10px;display:flex;flex-direction:column;gap:6px}
.b{max-width:82%;padding:7px 10px 4px;border-radius:8px;white-space:pre-wrap;word-wrap:break-word;box-shadow:0 1px .5px rgba(0,0,0,.13)}
.b.me{align-self:flex-end;background:#d9fdd3}.b.them{align-self:flex-start;background:#fff}
.t{font-size:11px;color:#667781;text-align:right;margin-top:2px}
.bar{display:flex;gap:8px;padding:8px;background:#f0f2f5}.bar input{flex:1;border:0;border-radius:20px;padding:10px 14px;font:inherit}
.bar button{border:0;background:#008069;color:#fff;border-radius:50%;width:42px;height:42px;font-size:18px;cursor:pointer}
#typing{font-size:12px;color:#667781;padding:0 14px 4px;height:16px}
</style></head><body><div class="app">
<div class="top"><div class="av">__BRAND__</div><div><b>__BRAND__ Delivery</b><small>Delivery support · automated assistant</small></div></div>
<div id="list"></div><div id="typing"></div>
<form class="bar" id="f"><input id="i" autocomplete="off" placeholder="Type a message"><button>➤</button></form></div>
<script>
const tok="__TOKEN__";let n=-1;const L=document.getElementById('list');
function esc(s){return s.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
async function load(){try{const r=await fetch('/chat/'+tok+'/messages');const j=await r.json();
 if(j.messages.length!==n){n=j.messages.length;L.innerHTML=j.messages.map(m=>`<div class="b ${m.sender==='customer'?'me':'them'}">${esc(m.text)}<div class="t">${m.time}</div></div>`).join('');L.scrollTop=L.scrollHeight}}catch(e){}}
document.querySelector('.av').textContent=document.querySelector('.av').textContent.trim().slice(0,1);
document.getElementById('f').onsubmit=async ev=>{ev.preventDefault();const i=document.getElementById('i');const text=i.value.trim();if(!text)return;i.value='';
 L.insertAdjacentHTML('beforeend',`<div class="b me">${esc(text)}<div class="t">…</div></div>`);L.scrollTop=L.scrollHeight;
 document.getElementById('typing').textContent='typing…';
 try{await fetch('/chat/'+tok+'/messages',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})})}finally{document.getElementById('typing').textContent='';n=-1;load()}};
load();setInterval(load,2000);
</script></body></html>"""
