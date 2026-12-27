# Dellivery NDR Rescue

A chat agent that contacts customers after a failed delivery (NDR), agrees a fix with them in English, Hinglish, Hindi or Tamil, and writes it back to the TMS safely.

- **Live:** https://65-2-75-187.sslip.io (EC2 in Mumbai, Caddy with Let's Encrypt; CloudFront is scripted but waits on AWS account verification)
- **Ops console:** `/ops` (the password is in the submission form, not this repo)
- **Eval hooks:** `POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages`
- **Discovery note:** [docs/discovery.md](docs/discovery.md) · **Build plan:** [ROADMAP.md](ROADMAP.md)

## How it works

```
TMS ──poll + webhook──▶ ingest ──▶ shipments ──▶ engine (state machine) ──▶ outbox ──▶ TMS writes
                                                   │   ▲
                         customer chat / eval API ─┘   └─ rules first; LLM (Bedrock: Nova Lite, or Claude Haiku when enabled) only on masked text
                                                   └──▶ ops console: queue, takeover, timeline, metrics
```

| Part | File | Notes |
|---|---|---|
| TMS client | `app/tms/client.py` | One client per API key, rolling limit of 28/min with priority for customer actions, retries on 5xx and timeouts (0.5–8 s + jitter), obeys `Retry-After` on 429, does not retry other 4xx, follows `next_page` |
| Outbox | `app/tms/outbox.py` | Saves the write with a UUID key **before** sending, reuses the same key on every retry, enforces UNIQUE(conversation, outcome_version, action), reads the shipment before a reattempt, and a background worker resends pending rows |
| Engine | `app/agent/engine.py` | `OPENED → COLLECTING → CONFIRMING → WRITING → RESOLVED`, plus `NEEDS_OPS`, `CLOSED`, `OPTED_OUT`. Nothing is written before the customer says "yes", except opt-out |
| Rules | `app/agent/rules.py`, `address.py` | STOP, abuse, yes/no, dates (aaj/kal/parso, आज/कल/परसों, இன்று/நாளை, weekdays, dates), slots, clock times, pincodes, landmarks |
| LLM | `app/agent/llm.py` | Gets masked text only and returns JSON (`intent, day, slot, language, is_abusive`). The code validates it. It never writes replies |
| Replies | `app/agent/templates.py` | Every sentence exists in 4 languages, so the bot cannot promise something we didn't write |
| Masking | `app/agent/mask.py` | `[PHONE] [NAME] [ADDRESS] [PINCODE]`, plus the known values from the shipment |
| Brands | `app/brands.yaml` | Tone, languages, allowed actions and ops contact per brand |
| Console | `app/web/routes.py` | Filters, Needs-ops queue, takeover and handback, merged agent + TMS timeline (UTC and IST), idempotency keys and try counts, metrics |

### Design choices
- **Code decides, the LLM only understands.** Most sample messages are handled by rules. The LLM is a fallback, which keeps cost and latency low and makes replies predictable.
- **Confirm before writing.** Turn 1 usually contains the whole answer, so it produces the confirmation, and "Yes, correct" in turn 2 triggers the write. "Yes" counts as confirmation only in `CONFIRMING`.
- **After an address or prepaid change** the TMS status stays `NDR`, so we write that change first and then ask for a slot.
- **Idempotency key per outcome version**, not built from the payload. If a customer goes A → B → A, the third booking gets a new key, and a lost response is retried with the same key.
- **Evaluator keys stay in memory only.** The database stores only a hash reference.

## Run locally

```bash
python -m pip install -r requirements-dev.txt
cp .env.example .env        # fill in TMS_BASE_URL, TMS_API_KEY, CONSOLE_PASSWORD
python -m uvicorn app.main:app --reload
python -m pytest -q         # 47 tests against a fake TMS that behaves like the sandbox
```

## Deploy (AWS, one command)

Needs the AWS CLI configured with an admin-like user and a filled-in `.env`:

```bash
bash deploy/aws_up.sh         # IAM role (Bedrock Haiku only + SSM), SG (CloudFront IPs only), EC2 + Docker + Caddy, CloudFront
bash deploy/aws_redeploy.sh   # after each git push: git pull + rebuild over SSM, no SSH
```

CloudFront: all methods allowed, caching off, origin timeout 60 s, HTTPS. Port 80 on the instance is open only to CloudFront's origin-facing IP range.

## Tests (`tests/`)
Lost response leads to one booking only · two "yes" messages lead to one booking · 500 ×3 then success · 429 `Retry-After` · 4xx not retried · pagination · Sunday, 4 days ahead and near-midnight dates · 5-digit, invalid and unserviceable pincodes · STOP then silence · "stop wasting my time" is not an opt-out · "Discount do toh le lunga" leads to no write · slot change before and after booking (new key) · takeover silences the agent · LLM payload has no PII · Hindi and Tamil script replies.

## Eval results
- **300/300 sample conversations (100%)**, rules only, LLM off: [docs/eval_results.md](docs/eval_results.md) (`python evals/run_samples.py`). Expect lower on unseen phrasing; the LLM fallback exists for that.
- **₹ per rescued shipment: ₹0.00 LLM cost** on the samples (no LLM call needed). With Nova Lite as fallback, about ₹0.005 per call, still far under ₹10. WhatsApp fees are extra.
- **Live sandbox: 11/11 scenarios** through the public URL (`python evals/live_check.py --base https://65-2-75-187.sslip.io`).
- LLM: Bedrock Nova Lite (`ap-southeast-2`) is configured, but the AWS account is still being verified, so calls fail fast and the bot asks a clarifying question instead.

## Limits
- Opt-out is stored per shipment (TMS `opt-out` and our state) and, for the real feed, per phone number within that tenant. Evaluator and sandbox conversations skip the phone-level block because the sandbox gives every generated NDR the same test phone.
- No real WhatsApp. The `/chat/{token}` page stands in for it.
- Real delivery success needs courier results, which the sandbox doesn't provide. "Rescued" means a rescue action was written.
- Evaluator API keys are lost if the server restarts (by design). Pending writes for those keys wait until the key is used again.
- The cost per rescue counts LLM (and voice) spend only. WhatsApp fees would be extra.
