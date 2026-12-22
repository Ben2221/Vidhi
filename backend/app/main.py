from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from . import audit
from .config import get_settings
from .db import init_db
from .routers import admin, auth, compare, diary, documents, matters, research, workspace

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if get_settings().auto_migrate:
        init_db()
    if get_settings().inline_worker:
        from .ingestion.pipeline import drain_queue

        drain_queue()  # resume jobs left queued or interrupted by a previous run
    yield


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="Vidhi API", version="0.1.0", lifespan=lifespan,
                  description="Case Intelligence Workspace for Indian legal professionals.")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["X-Correlation-ID", "X-Content-SHA256", "Content-Disposition"],
    )

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        cid = request.headers.get("X-Correlation-ID") or uuid.uuid4().hex
        token = audit.correlation_id.set(cid[:64])
        try:
            response = await call_next(request)
        finally:
            audit.correlation_id.reset(token)
        response.headers["X-Correlation-ID"] = cid[:64]
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok", "llm_provider": s.llm_provider}

    for r in (auth.router, matters.router, documents.router, workspace.router, diary.router, compare.router, research.router, admin.router):
        app.include_router(r, prefix="/api")
    return app


app = create_app()
