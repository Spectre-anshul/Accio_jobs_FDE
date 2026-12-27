"""TMS HTTP client: per-key rate limiter, retries with backoff, pagination.

Rules (ROADMAP section 3):
- one client per API key, so each key has its own 30/min budget (we aim for 28)
- customer actions ("high") go ahead of polling ("low"): polling may use at most limit-reserve
- retry 5xx / timeouts / dropped connections up to 6 tries: 0.5, 1, 2, 4, 8 s + jitter
- 429 waits for Retry-After; other 4xx are not retried
- the Authorization header and keys are never logged
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import time
from collections import deque
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx

from app.config import settings

log = logging.getLogger("tms")

BACKOFF = [0.5, 1, 2, 4, 8]


class TMSError(Exception):
    def __init__(self, status: int, code: str, message: str = "", retryable: bool = False) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable


class RateLimiter:
    """Rolling-window limiter. High priority may use the whole budget; low leaves `reserve` free."""

    def __init__(self, limit: int = 28, window: float = 60.0, reserve: int = 6,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.window = window
        self.reserve = reserve
        self.clock = clock
        self.stamps: deque[float] = deque()
        self.blocked_until = 0.0

    def _prune(self, now: float) -> None:
        while self.stamps and now - self.stamps[0] >= self.window:
            self.stamps.popleft()

    async def acquire(self, priority: str = "high") -> None:
        cap = self.limit if priority == "high" else max(1, self.limit - self.reserve)
        while True:
            now = self.clock()
            if now < self.blocked_until:
                await asyncio.sleep(self.blocked_until - now)
                continue
            self._prune(now)
            if len(self.stamps) < cap:
                self.stamps.append(now)
                return
            # wait until enough old stamps expire to drop below cap
            idx = len(self.stamps) - cap
            wait = self.stamps[idx] + self.window - now
            await asyncio.sleep(max(wait, 0.05))

    def block_for(self, seconds: float) -> None:
        self.blocked_until = max(self.blocked_until, self.clock() + seconds)


RetryHook = Callable[[int, str], Awaitable[None] | None]


class TMSClient:
    def __init__(self, base_url: str, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, max_tries: int = 6,
                 timeout: float = 10.0, limiter: RateLimiter | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.max_tries = max_tries
        self.sleep = sleep
        self.limiter = limiter or RateLimiter(limit=settings.tms_rate_limit)
        self.http = httpx.AsyncClient(base_url=self.base_url, timeout=timeout, transport=transport)

    def _headers(self, idem_key: str | None) -> dict[str, str]:
        scheme = settings.tms_auth_scheme
        value = f"{scheme} {self._api_key}" if scheme else self._api_key
        h = {settings.tms_auth_header: value, "Accept": "application/json"}
        if idem_key:
            h["Idempotency-Key"] = idem_key
        return h

    async def request(self, method: str, path: str, *, params: dict | None = None, json: Any = None,
                      idem_key: str | None = None, priority: str = "high",
                      on_retry: RetryHook | None = None) -> Any:
        last_status, last_code, last_msg = 0, "NETWORK", ""
        tries = 0
        rate_waits = 0
        while tries < self.max_tries:
            await self.limiter.acquire(priority)
            tries += 1
            try:
                r = await self.http.request(method, path, params=params, json=json,
                                            headers=self._headers(idem_key))
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_status, last_code, last_msg = 0, "NETWORK", type(e).__name__
            else:
                if r.status_code == 429 and rate_waits < 10:
                    rate_waits += 1
                    tries -= 1  # a 429 is not a failed try; we just wait
                    wait = _retry_after(r)
                    self.limiter.block_for(wait)
                    log.warning("TMS 429 on %s %s, waiting %.1fs", method, path, wait)
                    if on_retry:
                        res = on_retry(tries, "429")
                        if asyncio.iscoroutine(res):
                            await res
                    continue
                if r.status_code >= 500 or r.status_code == 429:
                    last_status, (last_code, last_msg) = r.status_code, _err(r)
                elif r.status_code >= 400:
                    code, msg = _err(r)
                    raise TMSError(r.status_code, code, msg, retryable=False)
                else:
                    if not r.content:
                        return {}
                    try:
                        return r.json()
                    except ValueError:
                        return {"raw": r.text}
            log.warning("TMS %s %s try %d failed: %s %s", method, path, tries, last_status, last_code)
            if tries < self.max_tries:
                if on_retry:
                    res = on_retry(tries, f"{last_status} {last_code}")
                    if asyncio.iscoroutine(res):
                        await res
                await self.sleep(BACKOFF[min(tries - 1, len(BACKOFF) - 1)] + random.uniform(0, 0.25))
        raise TMSError(last_status, last_code, last_msg or "retries exhausted", retryable=True)

    # ---- endpoints ---------------------------------------------------------
    async def list_ndrs(self, page: int = 1, per_page: int = 50, status: str = "open",
                        priority: str = "low") -> dict:
        return await self.request("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page},
                                  priority=priority)

    async def iter_open_ndrs(self, per_page: int = 50, priority: str = "low",
                             stop: Callable[[list[dict]], bool] | None = None) -> AsyncIterator[dict]:
        page: int | None = 1
        while page:
            data = await self.list_ndrs(page=page, per_page=per_page, priority=priority)
            items = data.get("data") or []
            for item in items:
                yield item
            if stop and stop(items):
                return
            page = data.get("next_page")

    async def ndr_by_awb(self, awb: str) -> dict | None:
        data = await self.request("GET", "/v1/ndr", params={"awb": awb})
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            return data["data"][0] if data["data"] else None
        if isinstance(data, list):
            return data[0] if data else None
        return data or None

    async def get_shipment(self, awb: str) -> dict:
        return await self.request("GET", f"/v1/shipments/{awb}")

    async def pincode(self, pin: str) -> dict:
        return await self.request("GET", f"/v1/pincodes/{pin}")

    async def action(self, awb: str, action: str, payload: dict, idem_key: str,
                     on_retry: RetryHook | None = None) -> dict:
        return await self.request("POST", f"/v1/shipments/{awb}/{action}", json=payload, idem_key=idem_key,
                                  on_retry=on_retry)

    async def register_webhook(self, url: str) -> dict:
        return await self.request("POST", "/v1/webhooks", json={"url": url})

    async def sandbox_ndr(self, body: dict | None = None) -> dict:
        return await self.request("POST", "/v1/sandbox/ndr", json=body or {})

    async def aclose(self) -> None:
        await self.http.aclose()


def _retry_after(r: httpx.Response) -> float:
    v = r.headers.get("Retry-After", "")
    try:
        return max(0.5, min(float(v), 120.0))
    except ValueError:
        return 5.0


def _err(r: httpx.Response) -> tuple[str, str]:
    try:
        e = r.json().get("error") or {}
        return str(e.get("code") or r.status_code), str(e.get("message") or "")
    except (ValueError, AttributeError):
        return str(r.status_code), ""


# ---- key registry: keys live in memory only; the DB stores a reference -----
_KEYS: dict[str, str] = {}
_CLIENTS: dict[str, TMSClient] = {}
_TRANSPORT: httpx.AsyncBaseTransport | None = None  # tests inject a fake TMS here
DEFAULT_REF = "default"


def key_ref_for(api_key: str) -> str:
    return "k_" + hashlib.sha256(api_key.encode()).hexdigest()[:16]


def register_key(api_key: str, ref: str | None = None) -> str:
    ref = ref or key_ref_for(api_key)
    if _KEYS.get(ref) != api_key:
        _KEYS[ref] = api_key
        _CLIENTS.pop(ref, None)
    return ref


def has_key(ref: str) -> bool:
    return ref in _KEYS


_SLEEP: list[Callable[[float], Awaitable[None]]] = [asyncio.sleep]


def get_client(ref: str) -> TMSClient:
    if ref not in _KEYS:
        raise TMSError(0, "NO_KEY", "API key for this conversation is not loaded")
    c = _CLIENTS.get(ref)
    if c is None:
        base = settings.tms_base_url or "http://tms.invalid"
        c = TMSClient(base, _KEYS[ref], transport=_TRANSPORT, sleep=_SLEEP[0])
        _CLIENTS[ref] = c
    return c


def set_transport(transport: httpx.AsyncBaseTransport | None,
                  sleep: Callable[[float], Awaitable[None]] | None = None) -> None:
    """Test hook: route every client to a fake TMS (and optionally skip real sleeps)."""
    global _TRANSPORT
    _TRANSPORT = transport
    _SLEEP[0] = sleep or asyncio.sleep
    _CLIENTS.clear()


def reset_registry() -> None:
    _KEYS.clear()
    _CLIENTS.clear()
