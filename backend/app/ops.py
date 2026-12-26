"""Operations: readiness checks, structured logging, access log, scrape-time gauges."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text

from . import audit
from .config import get_settings
from .db import alembic_config, get_engine, system_session

access_log = logging.getLogger("vidhi.access")


# --- readiness ---------------------------------------------------------------------------


def _check_db() -> None:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))


def _check_migrations() -> None:
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    with get_engine().connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    if current != head:
        raise RuntimeError(f"schema at {current}, code expects {head}")


def _check_storage() -> None:
    from .storage import get_store

    get_store().exists("readiness-probe")


def _check_redis() -> None:
    from .ratelimit import redis_client

    client = redis_client()
    if client is not None:
        client.ping()


CHECKS = {"database": _check_db, "migrations": _check_migrations, "storage": _check_storage, "redis": _check_redis}


def readiness() -> tuple[bool, dict[str, str]]:
    """Run every check. Results name the failing check and the error type only, never connection strings."""
    results: dict[str, str] = {}
    for name, fn in CHECKS.items():
        if name == "redis" and not get_settings().redis_url:
            results[name] = "not configured"
            continue
        try:
            fn()
            results[name] = "ok"
        except Exception as e:  # noqa: BLE001
            msg = str(e) if name == "migrations" else type(e).__name__
            results[name] = f"failed: {msg}"
            logging.getLogger("vidhi.ready").error("readiness check %s failed: %s", name, type(e).__name__)
    return all(v in ("ok", "not configured") for v in results.values()), results


def warn_if_row_security_is_off() -> None:
    """Policies do not bind superusers. Isolation then rests on the queries alone, so say so."""
    from .row_security import enforced

    if enforced() is False:
        logging.getLogger("vidhi").warning("The database role bypasses row-level security. See app/row_security.py.")


def serve_worker_metrics() -> int | None:
    """The worker's own counters, such as finished jobs and model calls. The API cannot see them."""
    import hmac
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from . import metrics

    s = get_settings()
    if not s.worker_metrics_port:
        return None
    if not s.metrics_token:
        raise RuntimeError("VIDHI_WORKER_METRICS_PORT needs VIDHI_METRICS_TOKEN")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - name set by http.server
            sent = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
            ok = self.path == "/metrics" and hmac.compare_digest(sent.encode(), s.metrics_token.encode())
            body = metrics.render().encode() if ok else b"Not found"
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("", s.worker_metrics_port), Handler)
    threading.Thread(target=server.serve_forever, name="metrics", daemon=True).start()
    return server.server_address[1]


# --- logging -----------------------------------------------------------------------------


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        cid = audit.correlation_id.get()
        if cid:
            out["correlation_id"] = cid
        for k in ("method", "route", "status", "duration_ms"):
            if hasattr(record, k):
                out[k] = getattr(record, k)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False)


def configure_logging() -> None:
    root = logging.getLogger()
    handler = logging.StreamHandler()
    if get_settings().log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


def route_template(scope: dict) -> str:
    """The matched route ("/api/matters/{matter_id}"), never the raw path, which can hold secrets."""
    route = scope.get("route")
    template = getattr(route, "path", None)
    if not template:
        return "unmatched"
    # Included routers report their path without the mount prefix ("/api"): recover it from the
    # concrete path, which ends with the route path filled in.
    path = scope.get("path", "")
    try:
        concrete = template.format(**scope.get("path_params", {}))
    except (KeyError, IndexError, ValueError):
        return template
    prefix = path[: len(path) - len(concrete)] if path.endswith(concrete) else ""
    return prefix + template


def log_access(method: str, route: str, status: int, started: float) -> float:
    elapsed = time.perf_counter() - started
    access_log.info("%s %s %s %.1fms", method, route, status, elapsed * 1000,
                    extra={"method": method, "route": route, "status": status, "duration_ms": round(elapsed * 1000, 1)})
    return elapsed


# --- scrape-time gauges ------------------------------------------------------------------


def db_gauges() -> list[str]:
    from .metrics import gauge_lines
    from .accounts import aware
    from .models import AuditEvent, AuditSeal, Document, Job

    db = system_session()
    try:
        by_status = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
        jobs = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
        stale_before = datetime.now(timezone.utc) - timedelta(minutes=get_settings().ingestion_stale_minutes)
        oldest = db.scalar(select(func.min(Job.created_at)).where(Job.status == "queued"))
        sealed = db.scalar(select(func.max(AuditSeal.created_at)))
        waiting = db.scalar(select(func.min(AuditEvent.created_at)).where(*([AuditEvent.created_at > sealed] if sealed else [])))
        now = datetime.now(timezone.utc)
        stale = db.scalar(select(func.count()).where(Document.status == "processing", Document.claimed_at < stale_before)) or 0
    finally:
        db.close()
    statuses = {"queued", "processing", "ready", "failed"} | set(by_status)
    return (gauge_lines("vidhi_oldest_queued_job_seconds", "How long the first job in the queue has waited.",
                        {(): (now - aware(oldest)).total_seconds() if oldest else 0.0})
            + gauge_lines("vidhi_audit_unsealed_seconds", "Age of the oldest audit event without a seal.",
                          {(): (now - aware(waiting)).total_seconds() if waiting else 0.0})
            + gauge_lines("vidhi_jobs", "Background jobs by status (all tenants).",
                        {(("status", s),): float(jobs.get(s, 0)) for s in {"queued", "running", "failed"} | set(jobs)})
            + gauge_lines("vidhi_documents", "Documents by ingestion status (all tenants).",
                        {(("status", s),): float(by_status.get(s, 0)) for s in statuses})
            + gauge_lines("vidhi_documents_stale_processing", "Documents claimed by a worker that has not finished in time.",
                          {(): float(stale)}))
