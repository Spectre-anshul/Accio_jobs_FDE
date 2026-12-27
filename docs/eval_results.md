# Eval results (300 sample conversations)

Run: `python evals/run_samples.py` · LLM: off (rules only) · clock pinned to Mon 09:00 IST · fake TMS mirroring the sandbox

**Overall: 300/300 = 100.0%**

| Gold action | Correct | Accuracy |
|---|---|---|
| reattempt | 97/97 | 100.0% |
| address_update | 55/55 | 100.0% |
| prepaid | 31/31 | 100.0% |
| rto | 26/26 | 100.0% |
| no_reply | 21/21 | 100.0% |
| close_politely | 20/20 | 100.0% |
| redirect | 18/18 | 100.0% |
| no_promise | 17/17 | 100.0% |
| opt_out | 15/15 | 100.0% |

| Language | Correct | Accuracy |
|---|---|---|
| en | 94/94 | 100.0% |
| hinglish | 88/88 | 100.0% |
| hi | 69/69 | 100.0% |
| ta | 49/49 | 100.0% |

## Cost
- LLM calls: 0 · LLM cost: ₹0.0000 · rescued conversations: 183
- **₹ per rescued shipment (LLM): ₹0.0000** (target < ₹10). WhatsApp messaging fees are extra and not included.

## What is checked
- reattempt: the TMS booking has the gold date (today + day_offset) and slot; one idempotency key per booking.
- address_update: written line1, landmark and pincode match gold; a `must_reject_pincode` is never written.
- prepaid / rto: the payment-mode / rto write succeeded.
- opt_out: TMS opt-out written, one confirmation, then no replies.
- no_reply: exactly one reminder, then NEEDS_OPS, no write.
- close_politely / redirect / no_promise: no write-back, no opt-out, no promise of discount/refund.

