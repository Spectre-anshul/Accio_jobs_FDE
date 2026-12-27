"""TMS client + outbox: retries, 429, pagination, idempotency under failures (ROADMAP 3 and 13)."""
import asyncio

import pytest

from app.db import DB
from app.tms import outbox
from app.tms.client import RateLimiter, TMSError, get_client, register_key


def run(coro):
    return asyncio.run(coro)


def test_500_three_times_then_success(tms):
    tms.add_ndr("AWB1")
    tms.fail("/v1/shipments/AWB1", 500, times=3)
    ref = register_key("k1")
    ship = run(get_client(ref).get_shipment("AWB1"))
    assert ship["status"] == "NDR"
    assert len([c for c in tms.calls if c[1] == "/v1/shipments/AWB1"]) == 4


def test_429_obeys_retry_after(tms):
    tms.add_ndr("AWB1")
    tms.fail("/v1/shipments/AWB1", 429, "RATE_LIMITED", headers={"Retry-After": "7"})
    ref = register_key("k1")
    c = get_client(ref)
    run(c.get_shipment("AWB1"))
    # limiter was blocked for ~Retry-After seconds
    assert c.limiter.blocked_until > 0


def test_4xx_not_retried(tms):
    ref = register_key("k1")
    with pytest.raises(TMSError) as e:
        run(get_client(ref).get_shipment("NOPE"))
    assert e.value.status == 404
    assert len(tms.calls) == 1


def test_retries_exhausted_is_retryable(tms):
    tms.add_ndr("AWB1")
    tms.fail("/v1/shipments/AWB1", 500, times=10)
    ref = register_key("k1")
    with pytest.raises(TMSError) as e:
        run(get_client(ref).get_shipment("AWB1"))
    assert e.value.retryable
    assert len(tms.calls) == 6


def test_pagination_follows_next_page(tms):
    for i in range(120):
        tms.add_ndr(f"AWB{i}")
    ref = register_key("k1")

    async def go():
        return [x async for x in get_client(ref).iter_open_ndrs(per_page=50)]
    items = run(go())
    assert len(items) == 120
    assert len([c for c in tms.calls if c[1] == "/v1/ndr"]) == 3


def test_limiter_caps_low_priority():
    t = [0.0]
    lim = RateLimiter(limit=5, window=60, reserve=2, clock=lambda: t[0])

    async def go():
        for _ in range(3):
            await lim.acquire("low")
        # low is now capped (5-2=3); high still allowed
        await lim.acquire("high")
        await lim.acquire("high")
        assert len(lim.stamps) == 5
    run(go())


def test_separate_limits_per_key(tms):
    a, b = register_key("key-a"), register_key("key-b")
    assert get_client(a) is not get_client(b)
    assert get_client(a).limiter is not get_client(b).limiter


def _row(db, action="reattempt", version=1, payload=None):
    return dict(conversation_id="c1", tenant="t", awb="AWB1", key_ref=register_key("k1"), action=action,
                payload=payload or {"date": "2030-01-08", "slot": "morning"}, outcome_version=version)


def test_lost_response_one_booking_only(tms):
    tms.add_ndr("AWB1")
    tms.drop_after_write.add("reattempt")   # TMS saves the write, response is lost
    db = DB(":memory:")
    row = run(outbox.submit(db, **_row(db)))
    assert row["status"] == "done"
    assert tms.timeline_count("AWB1", "REATTEMPT_SCHEDULED") == 1
    keys = {k for (_, a, k) in tms.write_calls if a == "reattempt"}
    assert len(keys) == 1   # every retry used the same key


def test_double_submit_same_version_one_write(tms):
    tms.add_ndr("AWB1")
    db = DB(":memory:")

    async def go():
        return await asyncio.gather(outbox.submit(db, **_row(db)), outbox.submit(db, **_row(db)))
    a, b = run(go())
    assert a["idempotency_key"] == b["idempotency_key"]
    assert tms.timeline_count("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_retries_exhausted_stays_pending_then_worker_finishes(tms):
    tms.add_ndr("AWB1")
    tms.fail("/v1/shipments/AWB1/reattempt", 500, times=6)
    db = DB(":memory:")
    row = run(outbox.submit(db, **_row(db)))
    assert row["status"] == "pending"
    n = run(outbox.retry_pending(db))
    assert n == 1
    row = db.one("SELECT * FROM outbox WHERE id=?", (row["id"],))
    assert row["status"] == "done"
    assert tms.timeline_count("AWB1", "REATTEMPT_SCHEDULED") == 1


def test_skip_when_next_attempt_already_matches(tms):
    tms.add_ndr("AWB1")
    tms.ships["AWB1"]["next_attempt"] = {"date": "2030-01-08", "slot": "morning"}
    db = DB(":memory:")
    row = run(outbox.submit(db, **_row(db)))
    assert row["status"] == "done"
    assert not [w for w in tms.write_calls if w[1] == "reattempt"]


def test_new_version_new_key(tms):
    db = DB(":memory:")
    a = outbox.enqueue(db, **_row(db, version=1))
    b = outbox.enqueue(db, **_row(db, version=2))
    assert a["idempotency_key"] != b["idempotency_key"]
