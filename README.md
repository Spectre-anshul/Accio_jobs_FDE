# Dellivery NDR Rescue

A chat agent that contacts customers after a failed delivery (NDR) in English, Hinglish, Hindi or Tamil. It agrees a fix with them (a new slot, a corrected address, online payment, or a return), confirms it, and writes it to the TMS exactly once. The NDR desk watches every chat and can take one over.

| | |
|---|---|
| **Live app** | https://13-126-170-155.sslip.io (try it as a customer from the home page) |
| **Ops console** | https://13-126-170-155.sslip.io/ops |
| **Eval hooks** | `POST /api/eval/conversations` · `POST /api/eval/conversations/{id}/messages` |
| **Architecture** | [ARCHITECTURE.md](ARCHITECTURE.md): diagram, data model, trade-offs |
| **Discovery note** | [docs/discovery.md](docs/discovery.md) |
| **Eval results** | [docs/eval_results.md](docs/eval_results.md): **300/300** sample conversations |

## Test logins

| Where | Login |
|---|---|
| Ops console `/ops` | password **`FDkTtMVxdhQF`** (no username; a demo-only password) |
| Customer chat | no login: click **Start chat** on the home page, or use any `/chat/{token}` link from the console |
| Eval API | no login; send your own TMS sandbox key as `tms_api_key` |

## Feature status

| Area | Status | Notes |
|---|---|---|
| TMS client: per-key 28/min limiter, retries on 5xx and timeouts, 429 `Retry-After`, pagination | ✅ Done | `app/tms/client.py` |
| Idempotent write-back (outbox, key saved before sending, same key on retry, shipment read before reattempt) | ✅ Done | `app/tms/outbox.py`, tested with lost responses and double "yes" |
| Ingest: polling (full scan, the feed is oldest-first) + `ndr.created` webhook, dedupe by `ndr_id` | ✅ Done | Webhook registered on the live URL |
| Agent: reattempt, address (+ pincode check), COD→prepaid (TMS link), RTO, opt-out, reminder → ops | ✅ Done | `app/agent/engine.py` |
| Languages: en, Hinglish, Hindi script, Tamil script; bilingual opener when unknown | ✅ Done | Fixed templates in 4 languages |
| Safety: PII masking before the LLM, STOP vs "stop wasting my time", no refund/discount promises | ✅ Done | A test asserts the LLM payload has no PII |
| Ops console: filters, AWB search, Needs-ops queue, takeover / hand back, merged agent + TMS timeline, idempotency keys, metrics | ✅ Done | `/ops` |
| Eval API (two hooks, returns after the TMS write) | ✅ Done | Live check passes 11/11 through the public URL |
| G1 eval harness, accuracy by action and language, ₹ per rescue | ✅ Done | `python evals/run_samples.py` → 300/300 |
| G2 brand settings (tone, languages, allowed actions, ops contact) | ✅ Done | `app/brands.yaml`; RTO is always allowed |
| Bonus: pincode serviceability check | ✅ Done | Invalid: ask again. Unserviceable: ops queue |
| Bonus: replies in Hindi and Tamil script | ✅ Done | |
| Bonus: outbound voice call (Twilio, keypad 1/2/9) | 🟡 Built, off | `app/voice.py`, behind `VOICE_ENABLED`; needs Twilio credentials. Dials only a verified test number, never feed numbers |
| LLM fallback (Bedrock Nova Lite) | 🟡 Configured, waiting on AWS | The AWS account is still being verified, so calls fail fast and the bot asks a clarifying question. The samples need no LLM |
| CloudFront in front | 🟡 Scripted, waiting on AWS | `deploy/aws_up.sh`; until verification: Caddy + Let's Encrypt on an Elastic IP |

## Setup

```bash
python -m pip install -r requirements-dev.txt
cp .env.example .env          # set TMS_BASE_URL, TMS_API_KEY, CONSOLE_PASSWORD, APP_SECRET
python -m uvicorn app.main:app --reload
python -m pytest -q           # 49 tests against a fake TMS that behaves like the sandbox
python evals/run_samples.py   # 300 sample conversations → docs/eval_results.md
python evals/live_check.py --base https://13-126-170-155.sslip.io   # 11 live scenarios on the real sandbox
```

Get a sandbox key: `POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants {"name": "..."}`.

`.env.example` lists every setting: TMS URL and key, eval switch, Bedrock region and model, console password, reminder and handoff minutes, LLM prices and USD→INR for cost per rescue, voice/Twilio, and the Caddy site address.

### Deploy (AWS)
```bash
bash deploy/aws_up.sh           # IAM role (Bedrock small models + SSM), security group, EC2 + Docker + Caddy, CloudFront
bash deploy/aws_direct_https.sh # if CloudFront is unavailable: HTTPS via Caddy + sslip.io
bash deploy/aws_eip.sh          # fixed Elastic IP so the URL survives restarts
bash deploy/aws_redeploy.sh [--env]   # after a git push: pull + rebuild over SSM (no SSH)
```

## Results
- **Samples:** 300/300 (100%) across reattempt, address, prepaid, rto, no_reply, close_politely, redirect, no_promise and opt_out, in en, hinglish, hi and ta. Rules only, LLM off. Expect lower accuracy on unseen phrasing; the LLM fallback is there for that.
- **₹ per rescued shipment:** ₹0.00 of AI cost on the samples. With Nova Lite as fallback, about ₹0.005 per call. A voice call is estimated at ₹2.50. All far under the ₹10 target. WhatsApp fees would be extra.
- **Live sandbox:** 11/11 scenarios through the public URL.

## Limits
- No real WhatsApp: `/chat/{token}` stands in for it.
- Real delivery success needs courier results, which the sandbox doesn't provide. "Rescued" means a rescue action was written to the TMS.
- Evaluator TMS keys are kept in memory only. After a server restart, pending writes for those keys wait until the key is used again.
- Opt-out is stored per shipment, and per phone (within the tenant) for the real feed. Eval and demo conversations skip the phone-level block because the sandbox gives every generated NDR the same test phone.
- One instance with SQLite: fine for the pilot, not for national scale (see ARCHITECTURE.md).

## AI usage log
| What | AI used | How |
|---|---|---|
| Planning | — | Discovery and `ROADMAP.md` written by me: scope, outbox design, state machine, cut order |
| Code | Claude Code (Claude Opus 5.5) in VS Code | Generated modules section by section from `ROADMAP.md`. I reviewed each step, ran the tests, and made the decisions (e.g. RTO always allowed, per-shipment opt-out for sandbox data, rules before LLM) |
| Debugging against the live sandbox | Claude Code | Found: the feed is oldest-first, every sandbox NDR shares one phone (broke phone-level opt-out), a Wakefit brand rule blocked a return, and Git Bash rewrote AWS paths. Each was fixed with a test |
| Eval harness | Claude Code | Ran all 300 samples; failures (address lead-ins, Tamil "online" suffix, Tamil abuse words, "stop bhejna band karo") were fixed in rules, not by special-casing sample IDs |
| Runtime AI | Amazon Bedrock Nova Lite (fallback) | Masked text only, JSON-only output validated in code; never writes customer-facing text. Currently inactive while AWS verifies the account |
| Docs | Claude Code | README, ARCHITECTURE and the discovery note drafted with AI, then edited by me |
