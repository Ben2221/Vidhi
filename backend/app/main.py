from __future__ import annotations

import hmac
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import event

from . import audit, metrics, ops
from .config import get_settings
from .db import init_db
from .models import AIExecution
from .routers import admin, auth, compare, court, diary, documents, drafting, evidence, intake, jobs, law, matters, plans, research, workspace

ops.configure_logging()


@event.listens_for(AIExecution, "after_insert")
def _count_ai_run(_mapper, _conn, target: AIExecution) -> None:
    metrics.ai_requests.inc(target.workflow, target.provider)


_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if get_settings().auto_migrate:
        init_db()
    from .ingestion.scan import warn_if_unscanned

    warn_if_unscanned(logging.getLogger("vidhi"))
    ops.warn_if_row_security_is_off()
    if get_settings().inline_worker:
        from .ingestion.pipeline import drain_queue

        drain_queue()  # resume jobs left queued or interrupted by a previous run
        from .indexing import refresh
        from .plans import sweep

        sweep()

        threading.Thread(target=refresh, name="vidhi-index", daemon=True).start()  # after an upgrade
    yield


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="Vidhi API", version="0.1.0", lifespan=lifespan,
                  description="Case Intelligence Workspace for Indian legal professionals.")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type", "X-Vidhi-Session"],
        expose_headers=["X-Correlation-ID", "X-Content-SHA256", "Content-Disposition"],
    )

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        cid = (request.headers.get("X-Correlation-ID") or uuid.uuid4().hex)[:64]
        token = audit.correlation_id.set(cid)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            route = ops.route_template(request.scope)
            elapsed = ops.log_access(request.method, route, status_code, started)
            metrics.http_requests.inc(request.method, route, str(status_code))
            metrics.http_latency.observe(elapsed, request.method, route)
            audit.correlation_id.reset(token)
        response.headers["X-Correlation-ID"] = cid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Cache-Control", "no-store")
        if not request.url.path.startswith(_DOCS_PATHS):
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if s.env == "prod":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.get("/health")
    def health():
        """Liveness: the process is up. Does not touch dependencies."""
        return {"status": "ok"}

    @app.get("/ready")
    def ready():
        """Readiness: database reachable, schema current, object storage and Redis reachable."""
        ok, checks = ops.readiness()
        return JSONResponse({"status": "ready" if ok else "not ready", "checks": checks}, status_code=200 if ok else 503)

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint(request: Request):
        token = get_settings().metrics_token
        sent = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not token or not hmac.compare_digest(sent.encode(), token.encode()):
            return PlainTextResponse("Not found", status_code=404)
        return PlainTextResponse(metrics.render(ops.db_gauges()), media_type="text/plain; version=0.0.4")

    for r in (auth.router, matters.router, documents.router, workspace.router, diary.router, compare.router, court.router, drafting.router, evidence.router, intake.router, jobs.router, plans.router, research.router, law.router, admin.router):
        app.include_router(r, prefix="/api")
    return app


app = create_app()
