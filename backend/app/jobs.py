"""Background jobs in the database: AI workflows and ingestion of authorities.

A job runs as the person who started it. Membership and matter access are checked again when it
starts, so access withdrawn while it waited is honoured. A job that a crashed worker left behind is
run once more, then failed. Results are kept for a week; what matters (drafts, events, AI records)
is stored by the workflow itself.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from . import audit, metrics
from .config import get_settings
from .db import bind_tenant, system_session
from .deps import Ctx
from .models import Job, Membership, User, utcnow

log = logging.getLogger("vidhi.jobs")

ACTIVE = ("queued", "running")
MAX_ATTEMPTS = 2
MAX_WAITING_PER_USER = 10
KEEP_RESULTS = timedelta(days=7)

Progress = Callable[[int, int], None]
Handler = Callable[[Session, Ctx, Job, Progress], dict[str, Any]]


class Cancelled(Exception):
    pass


class TryLater(Exception):
    """Something the job depends on is down. Wait without using up an attempt."""


def handlers() -> dict[str, Handler]:
    from .job_handlers import HANDLERS

    return HANDLERS


# --- starting and stopping -----------------------------------------------------------------------


def start(db: Session, ctx: Ctx, kind: str, params: dict[str, Any], matter_id: str | None = None, *, once: bool = False,
          plan_step_id: str | None = None) -> Job:
    """Queue a job. With `once`, a job of this kind already waiting or running for the matter is returned instead."""
    mine = select(Job).where(Job.tenant_id == ctx.tenant_id, Job.status.in_(ACTIVE))
    if once:
        existing = db.scalar(mine.where(Job.kind == kind, Job.matter_id == matter_id, Job.user_id == ctx.user_id))
        if existing:
            return existing
        if db.scalar(mine.where(Job.kind == kind, Job.matter_id == matter_id)):
            raise HTTPException(status.HTTP_409_CONFLICT, "A colleague has already started this. Wait for it to finish.")
    waiting = db.scalar(select(func.count()).select_from(mine.where(Job.user_id == ctx.user_id).subquery()))
    if waiting >= MAX_WAITING_PER_USER:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "You have too many requests waiting. Let some finish first.")
    job = Job(tenant_id=ctx.tenant_id, user_id=ctx.user_id, matter_id=matter_id, kind=kind, params=params, plan_step_id=plan_step_id,
              correlation_id=audit.correlation_id.get())
    db.add(job)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="job.start", resource_type="job",
                 resource_id=job.id, detail={"kind": kind, "matter_id": matter_id})
    _nudge(job.id)
    return job


def cancel(db: Session, job: Job) -> None:
    """A waiting job stops at once; a running one stops at its next step, or its result is discarded."""
    now = utcnow()
    waiting = db.execute(update(Job).where(Job.id == job.id, Job.status == "queued")
                         .values(status="cancelled", cancel_requested=True, finished_at=now))
    if waiting.rowcount == 0:
        db.execute(update(Job).where(Job.id == job.id, Job.status == "running").values(cancel_requested=True))
    db.commit()
    db.refresh(job)


# --- running -----------------------------------------------------------------------------------------


def _claim(db: Session, job_id: str, now: datetime) -> Job | None:
    job = db.get(Job, job_id, populate_existing=True)
    if job is None:
        return None
    if job.kind != "ingest_authority":  # one firm's queue must not hold up everyone else's
        running = db.scalar(select(func.count()).select_from(Job).where(Job.tenant_id == job.tenant_id, Job.status == "running"))
        if running >= get_settings().jobs_per_firm:
            return None
    got = db.execute(update(Job).where(Job.id == job_id, Job.status == "queued", or_(Job.not_before.is_(None), Job.not_before <= now))
                     .values(status="running", attempts=Job.attempts + 1, started_at=now, heartbeat_at=now, error=None))
    db.commit()
    return db.get(Job, job_id, populate_existing=True) if got.rowcount == 1 else None


def _context(db: Session, job: Job) -> Ctx:
    m = db.scalar(select(Membership).join(User, User.id == Membership.user_id).where(
        Membership.user_id == job.user_id, Membership.tenant_id == job.tenant_id, Membership.status == "active", User.is_active))
    if m is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The person who started this no longer has access")
    return Ctx(user=m.user, tenant_id=m.tenant_id, role=m.role)


def _finish(job: Job, **values) -> bool:
    """Record the outcome, unless the job was meanwhile given to another worker."""
    db = system_session()
    try:
        done = db.execute(update(Job).where(Job.id == job.id, Job.status == "running", Job.attempts == job.attempts)
                          .values(finished_at=utcnow(), **values))
        db.commit()
        return done.rowcount == 1
    finally:
        db.close()


def run(job_id: str, now: datetime | None = None) -> bool:
    db = system_session()
    try:
        job = _claim(db, job_id, now or utcnow())
        if job is None:
            return False

        def progress(done: int, total: int) -> None:
            side = system_session()
            try:
                side.execute(update(Job).where(Job.id == job.id, Job.attempts == job.attempts)
                             .values(progress_done=done, progress_total=total, heartbeat_at=utcnow()))
                side.commit()
                row = side.get(Job, job.id)
                if row is None or row.cancel_requested or row.status != "running" or row.attempts != job.attempts:
                    raise Cancelled
            finally:
                side.close()

        outcome: dict[str, Any]
        try:
            ctx = _context(db, job)
            bind_tenant(db, job.tenant_id)
            db.info["job_id"] = job.id  # AI records and usage point back to the job
            audit.correlation_id.set(job.correlation_id or job.id)  # log lines and audit events lead back to the request
            progress(0, 0)
            result = handlers()[job.kind](db, ctx, job, progress)
            outcome = {"status": "succeeded", "result": jsonable_encoder(result)}
        except Cancelled:
            db.rollback()
            outcome = {"status": "cancelled"}
        except TryLater as exc:
            db.rollback()
            wait = utcnow() + timedelta(seconds=get_settings().ingestion_retry_base_seconds)
            outcome = {"status": "queued", "attempts": max(0, job.attempts - 1), "not_before": wait, "error": str(exc)[:1000]}
        except HTTPException as exc:
            db.rollback()
            outcome = {"status": "failed", "error": str(exc.detail)[:1000]}
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.exception("job %s (%s) failed", job.id, job.kind)
            outcome = {"status": "failed", "error": f"Something went wrong ({type(exc).__name__}). Try again."}
        if outcome["status"] == "succeeded" and _cancel_requested(job.id):
            outcome = {"status": "cancelled"}
        finished = _finish(job, **outcome)
        metrics.jobs.inc(job.kind, outcome["status"])
        log.info("job %s %s", job.kind, outcome["status"])
        if finished and job.plan_step_id and outcome["status"] != "queued":
            _move_plan_on(job)
        return True
    finally:
        audit.correlation_id.set(None)
        db.close()


def _move_plan_on(job: Job) -> None:
    from . import plans

    try:
        plans.after(job)
    except Exception:  # noqa: BLE001 - the job itself is done; `plans.sweep` tries again
        log.exception("plan of job %s could not move on", job.id)


def _cancel_requested(job_id: str) -> bool:
    db = system_session()
    try:
        row = db.get(Job, job_id)
        return row is None or row.cancel_requested
    finally:
        db.close()


def recover_stale(now: datetime) -> None:
    db = system_session()
    try:
        cutoff = now - timedelta(minutes=get_settings().job_stale_minutes)
        for job in db.scalars(select(Job).where(Job.status == "running", Job.heartbeat_at < cutoff)).all():
            values = ({"status": "queued"} if job.attempts < MAX_ATTEMPTS and not job.cancel_requested else
                      {"status": "failed", "finished_at": now, "error": "Processing was interrupted. Start it again."})
            db.execute(update(Job).where(Job.id == job.id, Job.status == "running", Job.attempts == job.attempts).values(**values))
        db.execute(update(Job).where(Job.finished_at < now - KEEP_RESULTS, Job.result.is_not(None)).values(result=None))
        db.commit()
    finally:
        db.close()


def drain(now: datetime | None = None, limit: int = 20, kinds: tuple[str, ...] | None = None) -> int:
    """Run waiting jobs that are due. Returns how many ran."""
    now = now or utcnow()
    recover_stale(now)
    db = system_session()
    try:
        stmt = select(Job.id).where(Job.status == "queued", or_(Job.not_before.is_(None), Job.not_before <= now))
        if kinds:
            stmt = stmt.where(Job.kind.in_(kinds))
        ids = db.scalars(stmt.order_by(Job.created_at).limit(limit)).all()
    finally:
        db.close()
    return sum(run(i, now) for i in ids)


# --- development: run in this process -------------------------------------------------------------------

_pool: ThreadPoolExecutor | None = None
_lock = threading.Lock()


def _nudge(job_id: str) -> None:
    global _pool
    if not get_settings().inline_worker:
        return  # `python -m app.worker` picks it up
    with _lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="vidhi-job")
    _pool.submit(run, job_id)
