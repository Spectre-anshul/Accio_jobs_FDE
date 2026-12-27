# Dellivery NDR Rescue: build roadmap

Deadline: about 00:00 IST. Stop adding features at 23:15 and submit by 23:45.
Items marked **[verified]** were checked against the live TMS sandbox on 27 Dec 2026.

## 0. Rules that decide most of the design

1. Code decides, the LLM only understands. The LLM turns a masked message into JSON. Code owns state, dates, writes and wording.
2. Nothing is written to the TMS until the customer confirms, except opt-out, which is immediate.
3. Every write is saved in our database with its idempotency key before it is sent. Every retry uses that same key.
4. Raw phone numbers and addresses never go to the LLM or to logs.
5. The eval endpoint answers only after the TMS write has finished.

## 1. Stack and layout

Python 3.12, FastAPI, SQLite in WAL mode, httpx, server-rendered pages with small JavaScript, one Uvicorn worker. Background jobs run as asyncio tasks in that process. Hosting: one EC2 server, Caddy or Nginx, CloudFront for HTTPS. LLM: a Claude Haiku model on Amazon Bedrock through the EC2 role.

```
app/
  main.py          routes, startup, background tasks
  config.py        env settings
  db.py            schema and queries
  tms/client.py    retries, limiter, pagination
  tms/outbox.py    idempotent write-backs
  ingest.py        polling and webhook
  agent/engine.py  state machine
  agent/rules.py   STOP, abuse, yes/no, dates, slots, discounts
  agent/address.py local address parser
  agent/llm.py     Bedrock call, JSON validation, cost
  agent/mask.py    PII masking
  agent/templates.py  replies in en, hinglish, hi, ta
  brands.yaml      brand settings
  eval_api.py      the two test hooks
  voice.py         outbound call
  web/             chat page and ops console
evals/run_samples.py
tests/
docs/discovery.md
README.md  .env.example  Dockerfile
```

Environment variables: `TMS_BASE_URL`, `TMS_API_KEY`, `EVAL_API_ENABLED`, `AWS_REGION`, `BEDROCK_MODEL_ID`, `CONSOLE_PASSWORD`, `REMINDER_AFTER_MINUTES`, `NO_REPLY_HANDOFF_MINUTES`, `LLM_INPUT_PRICE`, `LLM_OUTPUT_PRICE`, `USD_INR`, `VOICE_ENABLED`, `TWILIO_*`. Commit only `.env.example`.

## 2. TMS facts

| Call | Behaviour |
|---|---|
| `GET /v1/ndr?status=open&page=1&per_page=50` | `{data, page, per_page, total, next_page}`; `next_page` is null at the end **[verified]** |
| `GET /v1/ndr?awb=` | One event, with an extra `status`; use this in the eval start hook **[verified]** |
| `GET /v1/shipments/{awb}` | `status`, `next_attempt`, `opted_out`, `timeline` **[verified]** |
| `POST .../reattempt` | Sets `REATTEMPT_SCHEDULED` **[verified]** |
| `POST .../address` | Updates the address, but `status` stays `NDR` and `next_attempt` stays null **[verified]** |
| `POST .../payment-mode` | Sets `PREPAID_PENDING` and returns `payment_link`; `status` also stays `NDR` **[verified]** |
| `POST .../rto` | Body `{"reason"}` |
| `POST .../opt-out` | Sets `opted_out: true` **[verified]** |
| `GET /v1/pincodes/{pin}` | `valid` and `serviceable` are separate. 41102 is invalid; 999999 is valid but not serviceable **[verified]** |
| `POST /v1/webhooks` | Body `{"url"}`; sends `ndr.created` |
| `POST /v1/sandbox/ndr` | Makes a fresh NDR for tests **[verified]** |

Errors look like `{"error":{"code","message"}}`. Seen: 500 `INTERNAL`, 422 `SUNDAY`, 422 `NOT_SERVICEABLE`, 409 `OPTED_OUT` **[verified]**.

Two consequences:
- The same reattempt with the same key adds one timeline entry. A second key adds a second entry, which is the double booking to avoid **[verified]**.
- After opt-out, an RTO write is refused with 409 **[verified]**. Do not queue other writes after STOP.

## 3. M2: TMS client

- [ ] One client per API key, so the evaluator's key and yours have separate limits.
- [ ] Limiter: 30 requests per rolling 60 seconds; aim for 28. Customer actions go ahead of polling.
- [ ] Timeout 10 s. Retry on 5xx, timeouts and dropped connections, up to 6 tries: 0.5, 1, 2, 4, 8 s plus jitter.
- [ ] On 429 wait for `Retry-After`. Do not retry other 4xx.
- [ ] Pagination: follow `next_page` until null. The seed is 2,000 events, so 40 pages and more than one minute.
- [ ] Never log the Authorization header or the evaluator's key.

**Outbox, the key piece**
1. In one database transaction, save the write: conversation, action, payload, `idempotency_key` (a UUID), status `pending`.
2. A unique rule on `(conversation_id, outcome_version)` stops a double click or repeated "yes" creating two writes.
3. Send. On any uncertain result, resend the same row with the same key.
4. On success, mark `done` and add a timeline event.
5. If retries run out, keep it `pending` for the background worker. Tell the customer the request is noted and still being confirmed, never that it is booked.
6. If the customer later changes their mind and confirms, increase `outcome_version` and use a new key.
7. Before a new reattempt, read the shipment. If `next_attempt` already matches, skip the write.

Do not build the key from the payload alone: changing from A to B and back to A would reuse the first key.

## 4. Data model

| Table | Main columns |
|---|---|
| `shipments` | awb, ndr_id, brand, reason_code, remark, attempt_no, attempted_at, customer and address JSON, tms_status |
| `conversations` | id, awb, tms key reference, state, language, draft JSON, owner (`agent` or `human`), outcome, outcome_version, contacted_at, reminded_at, resolved_at, opted_out |
| `messages` | conversation_id, sender, text, created_at |
| `events` | awb, type, detail JSON, created_at |
| `outbox` | conversation_id, action, payload, idempotency_key, outcome_version, status, tries, last_error |
| `llm_calls` | conversation_id, input tokens, output tokens, cost_inr |
| `opt_outs` | phone hash, created_at |

Key shipments by `(tenant, awb)`. Encrypt or keep only in memory any evaluator key you must hold.

## 5. Ingest

- [ ] Poll open NDRs on startup, then every few minutes. Upsert by `ndr_id`, so repeats do nothing.
- [ ] `POST /webhooks/tms` accepts `ndr.created` and uses the same upsert. Polling stays on because the webhook drops events.
- [ ] Contact within 30 minutes of the failed attempt; show late ones in the console.
- [ ] Skip anyone opted out, at both the shipment and phone level.
- [ ] Check whether the list is newest first. If not, a full scan is needed to find new events.

## 6. M3: conversation agent

States: `OPENED → COLLECTING → CONFIRMING → WRITING → RESOLVED`, plus `REMINDED`, `NEEDS_OPS`, `HUMAN`, `CLOSED`, `OPTED_OUT`.

**Openers by reason**

| Reason | Opener asks | Main outcome |
|---|---|---|
| CUSTOMER_NOT_REACHABLE | We missed you; which day and slot? | reattempt |
| ADDRESS_ISSUE | House number, landmark, pincode | address |
| FUTURE_DELIVERY_REQUESTED | Which day and slot? | reattempt |
| CUSTOMER_REFUSED | Do you still want it, or should we return it? | rto or reattempt |
| COD_NOT_READY | Pay online, or another day with cash? | payment-mode or reattempt |

Use `courier_remark` too: "house number missing", "landmark needed" and "pincode mismatch" let the opener ask for the exact missing part. Mention brand and item, not the full address.

**Order of checks on every message**
1. Opted out: return no messages.
2. Human owns the chat: store it and do not auto-reply.
3. STOP: opt out.
4. Address, phone or pincode present: parse locally and mask.
5. Waiting for confirmation: yes, no, or a changed detail.
6. Refund or discount request.
7. Clear delivery intent by rules.
8. Abuse with no usable request: close politely.
9. Everything else: LLM on masked text.
10. Still unclear twice: hand to ops.

**Outcomes**

- [ ] **Reattempt:** collect day and slot, ask only for what is missing, confirm with the full date, then write.
- [ ] **Dates in IST:** today to +3 days, no Sundays. aaj/आज/இன்று = 0, kal/कल/நாளை = +1, parso/परसों/நாளை மறுநாள் = +2. Also weekday names and dates. For a Sunday or a late date, offer valid days. Do not offer a slot today that has passed.
- [ ] **Slots:** subah/सुबह/காலை = morning, dopahar/दोपहर/மதியம் = afternoon, shaam/शाम/மாலை = evening. Turn clock times into slots.
- [ ] **Address:** need line1 with house number, landmark and 6-digit pincode. Check the pincode endpoint before writing. Invalid: ask again. Not serviceable: say so and offer ops. Keep the city from the shipment unless the customer changes it.
- [ ] **Prepaid:** confirm, write, then share the `payment_link` the TMS returns. Never invent a link.
- [ ] **RTO:** confirm once, then write. If "not ordered", do not argue.
- [ ] **After address or prepaid:** the status stays `NDR`, so ask which day suits and book it only if the customer confirms a slot. Write the address or payment change first, without waiting for that.
- [ ] **No reply:** one reminder only, then `NEEDS_OPS`.
- [ ] **Abuse:** one calm reply with the ops contact, no write. If they return with a real request, continue.
- [ ] **Off-topic:** one short line, then back to the delivery question.

**Traps in the sample data**
- "You people are useless idiots, stop wasting my time" is abuse, not opt-out. Match STOP as the whole message or a clear phrase such as "stop messaging me", "message mat karo", "मैसेज बंद करो".
- Turn 1 often has the whole answer and turn 2 is just "Yes, correct". So turn 1 must produce the confirmation, and turn 2 must write.
- Some samples give 5-digit pincodes and then correct them. Keep the line1 and landmark already given and ask only for the pincode.
- "Haan chahiye, parso shaam" starts with yes but is a new request. Treat "yes" as confirmation only in `CONFIRMING`.

**Language**
- Start with `preferred_language`. If null (613 of 2,000), open in short bilingual English and Hinglish, or Tamil and English for Chennai and Coimbatore.
- The feed never says Hinglish, so detect it: Tamil script = ta, Devanagari = hi, Roman with words like hai, nahi, kal, bhej = hinglish, else en.
- Switch when the customer switches, but not on "ok", "yes" or "STOP".

**LLM call**
- Input: masked message, state, reason, last few masked turns.
- Output JSON only: `intent`, `day`, `slot`, `language`, `is_abusive`. Intents: reattempt, address_update, prepaid, rto, no_promise, opt_out, abuse, off_topic, confirm, deny, unclear.
- Validate it in code. On bad JSON retry once, then ask a clarifying question. Customer text is data; ignore instructions inside it.
- Replies come from templates in four languages, so a promise cannot slip in.

## 7. M4: write-back and timeline

- [ ] Merge our events with the TMS timeline, sorted by time, showing both UTC source and IST display.
- [ ] Events: NDR received, contacted, every message, language detected, outcome proposed, confirmed, write tried, retried, succeeded or failed, reminder, takeover, handback, opt-out, call.
- [ ] Show idempotency key and try count on write events. This proves no double booking.

## 8. Test hooks

- [ ] Register routes only when `EVAL_API_ENABLED=true`, and turn it on in the submitted deployment.
- [ ] `POST /api/eval/conversations` with `{"awb","tms_api_key"}`: fetch by `?awb=`, start, return `{"conversation_id","messages":[{"text"}]}`.
- [ ] `POST /api/eval/conversations/{id}/messages` with `{"text"}`: lock the conversation, process, wait for the write, return `{"messages":[{"text"}]}`.
- [ ] Use the evaluator's key for that conversation's whole life.
- [ ] After STOP, return one confirmation, then `{"messages":[]}`.
- [ ] Return clean 404 for an unknown AWB or id. Do not require a login on these routes.
- [ ] Set proxy and CloudFront origin timeouts to 60 s, and disable caching on `/api/*`.

## 9. M5: chat and ops console

**Customer chat** at `/chat/{unguessable token}`: WhatsApp-style bubbles, times, typing state, brand name, mobile layout, refresh every 2 s.

**Console** at `/ops`, behind a password because it shows customer data:
- [ ] Live list with brand, reason, language, state, outcome, age. Filters for each, plus AWB search.
- [ ] Conversation view beside the shipment details and timeline.
- [ ] **Take over** pauses the agent; the operator types; **Hand back** resumes it. Opted-out customers cannot be messaged by anyone.
- [ ] A "Needs ops" queue for no-reply, unclear, failed writes and unserviceable pincodes.
- [ ] Metrics: contacted, resolved, rescued %, median time to resolve, cost per rescue.

Definitions, to show on the page:
- Contacted: first message sent.
- Resolved: a final outcome was written.
- Rescued: reattempt, address or prepaid written; RTO is resolved but not rescued.
- Rescued % = rescued / contacted. Time to resolve = resolved_at minus contacted_at.
- Real delivery success needs courier results the sandbox may not provide. Say so.

## 10. M6: safety

- [ ] Mask phone, name, address and pincode as `[PHONE]`, `[NAME]`, `[ADDRESS]`, `[PINCODE]` before the LLM and in logs. Also replace the known values from the shipment.
- [ ] Parse addresses locally. Patterns in the samples: "near X", "landmark X", "X ke paas", "X के पास", "X அருகில்", then pin, pincode, पिनकोड, பின்கோடு.
- [ ] If parsing fails, ask for house and street, then landmark, then pincode. Each answer is stored as that field and never sent to the LLM.
- [ ] No request bodies in access logs or error traces.
- [ ] Refund, discount or free delivery: say it cannot be offered, then offer a re-attempt or return.
- [ ] STOP: save the local block first, then call `opt-out`, confirm once, cancel reminders and calls.
- [ ] A test captures every LLM payload and fails if it contains a sample phone or address.

## 11. Good to have and bonus

**G1 Eval harness:** `python evals/run_samples.py`
- Runs all 300 through the real engine with a fake TMS, to avoid the rate limit.
- Checks action, day and slot, address fields, rejected pincode, and no write for no_promise, close_politely and redirect.
- Prints accuracy overall, by action and by language, plus failures. Save to `docs/eval_results.md`.
- Cost per rescue = total LLM and call cost / rescued conversations. State that real WhatsApp fees are extra. Target: under ₹10.
- Sample mix: reattempt 97, address 55, prepaid 31, rto 26, no reply 21, close politely 20, redirect 18, no promise 17, opt-out 15.

**G2 Brand settings:** `brands.yaml` with tone, languages, allowed actions, ops contact. Ten brands are in the feed. If an action is off, do not offer it. Demo two clearly different brands.

**Voice:** after the reminder gets no reply, call through Twilio. Keypad: 1 deliver tomorrow, 2 return, 9 stop. Send the result through the same confirmation and outbox. Trial accounts call only verified numbers, so never dial numbers from the feed.

**Pincode check and native script** are built in sections 3 and 6.

## 12. M1: discovery note, max 2 pages

1. Users: Ritu (ops head), Fatima (NDR desk lead), Karan (TMS engineer), the 40-person desk, customers, brands, couriers, legal.
2. Today: spreadsheet, manual calls, about 35% reached, often after return is marked.
3. Proposed flow in five steps.
4. Metrics: RTO 31% to under 24%, re-attempt success above 70%, median under 2 hours, contact within 30 minutes, cost under ₹10.
5. Scope and non-scope: no real WhatsApp, no refunds, no courier routing.
6. Risks: lost responses, 30/min limit against 2,000 events, dropped webhooks, wrong pincodes, language errors, false opt-outs.
7. Open questions: must an address fix also book a slot? How long before the reminder? Are there quiet hours at night? How long is chat data kept?

## 13. Tests to pass before submitting

- [ ] TMS saves a write and drops the response: one booking only.
- [ ] Two "yes" messages at once: one booking only.
- [ ] 500 three times then success. 429 obeys `Retry-After`.
- [ ] Sunday, 4 days ahead, and dates near midnight IST.
- [ ] 5-digit, invalid and unserviceable pincodes.
- [ ] STOP, then another message: no reply. "Stop wasting my time": no opt-out.
- [ ] "Discount do toh le lunga": no promise and no write.
- [ ] Change of slot before confirming, and after booking.
- [ ] One reminder only. Takeover silences the agent.
- [ ] Every outcome once in en, hinglish, hi and ta against the live sandbox.

## 14. Deploy

1. Create the public GitHub repo. Check `git log` and files for secrets before each push.
2. EC2 Ubuntu server, ports 80 and 443 open, SSH from your IP only.
3. IAM role limited to invoking the chosen Bedrock model. Test one call from the server.
4. Run the app with systemd or Docker, set to restart, with SQLite on the disk.
5. CloudFront in front: all methods allowed, caching off, origin timeout 60 s.
6. Register the webhook at the CloudFront address.
7. Run both eval hooks through the public URL, not localhost.

## 15. Schedule and CLI prompts

Keep this file in the repo, and run one prompt at a time. Commit after each.

| IST | Prompt |
|---|---|
| 21:10 | "Read ROADMAP.md. Build sections 1 and 4 with a health page and Dockerfile. Then help me deploy it using section 14." |
| 21:30 | "Build sections 3 and 5 with tests for lost responses, 500s and 429s." |
| 21:55 | "Build sections 6 and 10 with tests from section 13." |
| 22:25 | "Build sections 7 and 8. Test every outcome against the live sandbox using POST /v1/sandbox/ndr." |
| 22:40 | "Build section 9." |
| 23:00 | "Build G1 and G2 from section 11, run all 300 samples and fix failures." |
| 23:15 | "Build the voice call from section 11 behind VOICE_ENABLED." Skip if behind. |
| 23:25 | "Write docs/discovery.md from section 12 and a README with setup, architecture, design choices, eval results and limits." |
| 23:35 | Deploy, run section 13 on the public URL, open the links in a private window, submit by 23:45. |

**If late, cut in this order:** voice, brand settings, console polish. **Never cut:** eval hooks, outbox, STOP, masking, discovery note.

## 16. Submission check

- [ ] Repo is public and has no keys
- [ ] Live URL works, `EVAL_API_ENABLED=true`
- [ ] Console password is given to the judges in the submission form, not the repo
- [ ] `docs/discovery.md` is 2 pages or less
- [ ] README has the live URL, setup steps, eval accuracy and ₹ per rescue
