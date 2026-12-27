"""FastAPI app: routes, startup, background tasks (one Uvicorn worker)."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.agent.engine import Engine
from app.config import settings
from app.db import DB, get_db
from app.ingest import Poller, ingest_event
from app.tms import outbox
from app.tms.client import DEFAULT_REF, register_key
from app.web.routes import make_router as web_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


async def _loop(name: str, interval: float, fn) -> None:
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("background task %s failed", name)
        await asyncio.sleep(interval)


def create_app(db: DB | None = None, background: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = []
        if background:
            tasks.append(asyncio.create_task(_loop("outbox", 20, lambda: outbox.retry_pending(app.state.db, app.state.engine.on_outbox_done))))
            tasks.append(asyncio.create_task(_loop("reminders", 60, lambda: app.state.engine.run_reminders(
                settings.reminder_after_minutes, settings.no_reply_handoff_minutes))))
            if settings.poll_enabled and settings.tms_api_key:
                tasks.append(asyncio.create_task(_loop("poll", settings.poll_interval_seconds, app.state.poller.run_once)))
        yield
        for t in tasks:
            t.cancel()

    app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.db = db or get_db()
    app.state.engine = Engine(app.state.db)
    app.state.poller = Poller(app.state.db, app.state.engine)
    if settings.tms_api_key:
        register_key(settings.tms_api_key, DEFAULT_REF)

    @app.exception_handler(HTTPException)
    async def http_exc(request: Request, exc: HTTPException):
        if exc.status_code == 303 and exc.headers and "Location" in exc.headers:
            return RedirectResponse(exc.headers["Location"], 303)
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    @app.get("/health")
    async def health():
        db = app.state.db
        return {
            "ok": True,
            "db": db.one("SELECT COUNT(*) AS n FROM conversations")["n"] is not None,
            "eval_api": settings.eval_api_enabled,
            "tms_configured": bool(settings.tms_base_url),
            "llm_configured": bool(settings.bedrock_model_id),
            "pending_writes": db.one("SELECT COUNT(*) AS n FROM outbox WHERE status='pending'")["n"],
            "last_poll": app.state.poller.last_run,
        }

    @app.get("/", response_class=HTMLResponse)
    async def root():
        return HTMLResponse("<h1>Dellivery NDR Rescue</h1><p><a href='/ops'>Ops console</a> · <a href='/health'>health</a></p>")

    @app.post("/webhooks/tms")
    async def webhook(request: Request):
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "bad json")
        etype = body.get("event") or body.get("type")
        data = body.get("data") or body.get("payload") or body.get("ndr") or body
        if etype and etype != "ndr.created":
            return {"ok": True, "ignored": etype}
        created = await ingest_event(app.state.db, app.state.engine, data, source="webhook")
        return {"ok": True, "created": created}

    if settings.eval_api_enabled:
        from app.eval_api import make_router as eval_router
        app.include_router(eval_router())

    app.include_router(web_router())
    return app


app = create_app()
