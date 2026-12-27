# Architecture

## Diagram

```mermaid
flowchart LR
    subgraph TMS["Dellivery TMS (sandbox)"]
        FEED["GET /v1/ndr<br/>paginated feed"]
        HOOK["ndr.created webhook"]
        WRITE["POST /v1/shipments/{awb}/…<br/>reattempt · address · payment-mode · rto · opt-out"]
        PIN["GET /v1/pincodes/{pin}"]
    end

    subgraph APP["FastAPI app · 1 Uvicorn worker · EC2 (Docker + Caddy HTTPS)"]
        ING["ingest.py<br/>poll + webhook<br/>upsert by ndr_id"]
        ENG["agent/engine.py<br/>state machine"]
        RULES["rules.py · address.py<br/>dates, slots, STOP, pincodes"]
        MASK["mask.py<br/>[PHONE] [NAME] [ADDRESS] [PINCODE]"]
        LLM["llm.py<br/>JSON-only classifier"]
        TPL["templates.py<br/>en · hinglish · hi · ta"]
        OUT["tms/outbox.py<br/>idempotent writes"]
        CLI["tms/client.py<br/>per-key limiter 28/min<br/>retries · 429 Retry-After"]
        DB[("SQLite WAL")]
        BG["background tasks<br/>poll · outbox retry · reminders · voice"]
    end

    CUST["Customer<br/>/chat/{token}"] --> ENG
    EVAL["Evaluator<br/>/api/eval/…"] --> ENG
    OPS["NDR desk<br/>/ops console"] --> ENG
    FEED --> CLI --> ING --> ENG
    HOOK --> ING
    ENG --> RULES
    ENG -- only if rules can't tell --> MASK --> LLM -.-> BR["Amazon Bedrock<br/>(Nova Lite)"]
    ENG --> TPL
    ENG -- after customer says yes --> OUT --> CLI --> WRITE
    ENG --> PIN
    ENG <--> DB
    OUT <--> DB
    BG --> OUT
    BG --> ENG
    BG -. no reply after reminder .-> TW["Twilio call<br/>keypad 1/2/9"]
```

### One message, end to end
1. Lock the conversation (one `asyncio.Lock` per conversation, so two "yes" messages at once are handled in order).
2. Opted out: store the message, reply nothing. Human owner: store it, reply nothing.
3. STOP: save the local block first, cancel pending writes, confirm once, then send TMS `opt-out`.
4. Parse address, pincode, date, slot, yes/no, discount and intent **locally**.
5. `CONFIRMING` + yes with no new detail: execute. A changed detail: re-confirm.
6. Discount/refund: refuse politely, offer reattempt or return. Undecided: no write. Abuse with nothing usable: close politely.
7. Nothing understood: the LLM gets **masked** text and returns `{intent, day, slot, language, is_abusive}`, which code validates. Unclear twice: ops queue.
8. Ask only for what is missing, validate (IST, today to +3, no Sunday, slot not passed, pincode via TMS), then read the outcome back for confirmation.
9. On "yes": the outbox writes, and the eval API returns only after the write has finished.

## Data model (SQLite, WAL)

| Table | Key columns | Purpose |
|---|---|---|
| `shipments` | `(tenant, awb)` unique, `ndr_id`, brand, reason_code, remark, attempt_no, attempted_at, customer_json, address_json, item | Latest NDR per shipment; same `ndr_id` again does nothing |
| `conversations` | id, tenant, awb, `key_ref`, token, channel (chat/eval/demo), state, language, draft_json, owner (agent/human), outcome, `outcome_version`, contacted_at, reminded_at, resolved_at, opted_out | One chat; `draft_json` holds intent, date, slot, address fields, proposal_version |
| `messages` | conversation_id, sender (customer/agent/operator), text | Transcript |
| `events` | tenant, awb, conversation_id, type, detail_json | Our timeline (merged with the TMS timeline in the console) |
| `outbox` | conversation_id, action, payload_json, **idempotency_key** (unique), **(conversation_id, outcome_version, action)** unique, status, tries, last_error | Every TMS write, saved before sending |
| `llm_calls` | conversation_id, input/output tokens, cost_inr | AI + voice cost, so we can report cost per rescue |
| `opt_outs` | `tenant:phone_hash` | Phone-level STOP for the real feed |

TMS API keys are **never stored**: the DB keeps `key_ref` (a SHA-256 prefix), and the key lives in memory.

## Write-back and idempotency
- A UUID key is generated and saved in the same transaction as the outbox row, **before** the HTTP call.
- Retries (5xx, timeout, dropped connection; 0.5 → 8 s with jitter, up to 6 tries; 429 waits for `Retry-After`) reuse that key, so the TMS deduplicates.
- UNIQUE `(conversation_id, outcome_version, action)` means a repeated "yes" maps to the same row.
- Before a reattempt we read the shipment; if `next_attempt` already matches, we skip the write.
- A changed mind after booking increments `outcome_version`, which gives a new key. Keys are not built from the payload, so going A → B → A does not reuse the first key.
- When retries run out the row stays `pending`. The customer is told "noted, being confirmed" (never "booked"), and the background worker resends with the same key, then messages the customer.

## Trade-offs

| Decision | Why | Cost |
|---|---|---|
| **Rules first, LLM as fallback** | Predictable, ₹0 per rescue, no PII risk, 300/300 on samples | Unseen phrasing falls to the LLM or a clarifying question; rules need upkeep per language |
| **LLM classifies, templates speak** | No invented promises, links or dates; the legal team can review every sentence | Replies are less natural than generated text |
| **Confirm before every write** | A wrong reschedule penalises couriers; read-back catches parse errors | One extra turn |
| **SQLite + one worker** | Simple, durable, enough for a pilot (~2k NDRs/day) | No horizontal scale; would move to Postgres and a queue |
| **Polling + webhook** | The webhook drops events; the feed is oldest-first, so every poll is a full scan (41 pages at ~22/min) | A few minutes of latency for missed webhooks |
| **Per-key limiter, customer actions first** | Polling never starves a customer's write; the evaluator's key gets its own budget | Polling slows under load |
| **Opt-out per shipment always, per phone only for the real feed** | The sandbox gives every generated NDR the same test phone | A real customer with two phones is not linked |
| **Chat page instead of WhatsApp** | No WhatsApp Business account in scope | Real delivery and template approval still to do |
| **Caddy + sslip.io HTTPS** | CloudFront is blocked until AWS verifies the account; the script for it is ready | No CDN; a single instance with an Elastic IP |
