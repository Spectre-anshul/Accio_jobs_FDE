# NDR Rescue: discovery note

## 1. Who is involved
| Person or group | What they need from this |
|---|---|
| **Ritu**, ops head | Lower RTO cost. A number she can report weekly. No new compliance risk. |
| **Fatima**, NDR desk lead | Her 40-person desk stops cold-calling and only handles the hard cases. One queue, with the reason each case is there. |
| **Karan**, TMS engineer | Writes that are safe to retry and stay inside the 30 requests a minute limit. Nothing that double-books a courier. |
| **NDR desk** (40 people) | Take over a chat in one click, see the full history, hand it back. |
| **Customers** | A quick, simple message in their own language. Easy to stop. No pressure. |
| **Brands** | Their tone, and only the options they allow (some refuse COD-to-prepaid, some refuse returns over chat). |
| **Couriers** | A reattempt date and slot they can actually make (no Sundays, within 3 days). |
| **Legal** | Opt-out honoured at once. No personal data sent to the LLM. No promises of refunds or discounts. |

## 2. Today
- Failed deliveries (NDRs) land in a spreadsheet. The desk calls customers by hand.
- About **35% are reached**, often after the shipment has already been marked for return, so the call comes too late.
- No consistent record of what the customer said or what was written to the TMS.
- RTO runs at **31%**. Each return costs forward plus reverse shipping, and the sale is lost.

## 3. Proposed flow
1. **Detect.** Poll `GET /v1/ndr` and listen for the `ndr.created` webhook (polling stays on because the webhook drops events). Duplicates are ignored by `ndr_id`.
2. **Contact within 30 minutes.** The first message is chosen by NDR reason and courier remark, in the customer's language (bilingual when unknown).
3. **Understand.** Rules handle dates, slots, pincodes, STOP and yes/no in English, Hinglish, Hindi and Tamil. The LLM sees only masked text, and only when the rules can't tell.
4. **Confirm, then write.** We always read the exact date, slot or address back to the customer. On "yes", the outbox writes to the TMS with an idempotency key it saved first.
5. **Escalate.** One reminder only. Unclear twice, failed writes or an unserviceable pincode go to the "Needs ops" queue, where a person can take over.

## 4. Metrics
| Metric | Today | Target | How we measure |
|---|---|---|---|
| RTO rate | 31% | **< 24%** | RTO writes / NDRs (TMS) |
| Contacted within 30 min | ~0% | **> 95%** | `contacted_at − attempted_at` |
| Reached / replied | ~35% | **> 60%** | conversations with a customer message |
| Rescued % | n/a | **> 50% of contacted** | reattempt, address or prepaid written / contacted |
| Re-attempt success | n/a | **> 70%** | needs courier delivery events (not in the sandbox) |
| Median time to resolve | days | **< 2 h** | `resolved_at − contacted_at` |
| Cost per rescue | desk time | **< ₹10** | LLM (+ voice) spend / rescued; WhatsApp fees extra |
| Wrong bookings | unknown | **0** | duplicate keys per outcome version; ops-flagged errors |

**Week 1 of a real rollout:** run on 10% of NDRs for two brands. Compare RTO and rescue against a holdout. Read 50 transcripts a day for wrong outcomes. Track false opt-outs, how often ops takes over, and the TMS 429 and 5xx rate.

## 5. Scope
**In:** the five NDR reasons, with reattempt, address fix, COD to prepaid, and RTO; 4 languages; opt-out; ops console with takeover; brand settings; eval harness; voice-call bonus.
**Out:** real WhatsApp (a chat page stands in for it), refunds and discounts, courier routing or capacity, payment collection (we only pass on the TMS link), and changing the city.

## 6. Risks and mitigations
| Risk | Mitigation |
|---|---|
| Lost TMS responses lead to double bookings | Key saved before sending, same key on every retry, unique (conversation, version, action), shipment read before a reattempt |
| 30/min limit against 2,000 events | Per-key rolling limiter at 28; customer actions take priority over polling; incremental scans |
| Dropped webhooks | Polling continues; upsert by `ndr_id` |
| Wrong pincodes | 6-digit check and TMS pincode lookup before writing; unserviceable goes to ops |
| Language errors | Script and keyword detection; replies only from fixed templates; no switching on "ok" or "yes" |
| False opt-outs ("stop wasting my time") | STOP only as the whole message or a clear phrase; abuse handled separately |
| LLM promises or leaks | The LLM only returns JSON; code writes every reply; PII masked; a test checks the payload |

## 7. Open questions
1. Must an address fix also book a slot, or is the address write enough for the courier?
2. How long before the reminder (now 60 min), and should there be quiet hours at night?
3. How long is chat data kept, and who may see phone numbers in the console?
4. Can brands set different reattempt windows than 3 days, or Sunday delivery?
5. When the courier misses a booked slot, who tells the customer: us or the courier?
