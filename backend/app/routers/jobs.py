"""Progress, results and cancellation of background work."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, jobs
from ..db import get_db
from ..deps import Ctx, get_ctx, load_matter
from ..models import Job
from ..schemas import JobOut

router = APIRouter(tags=["jobs"])


def _load(db: Session, ctx: Ctx, job_id: str) -> Job:
    """Only the person who started a job can see it, and only while they can still open the matter."""
    job = db.scalar(select(Job).where(Job.id == job_id, Job.tenant_id == ctx.tenant_id, Job.user_id == ctx.user_id))
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if job.matter_id:
        load_matter(db, ctx, job.matter_id)
    return job


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return _load(db, ctx, job_id)


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    job = _load(db, ctx, job_id)
    if job.status in jobs.ACTIVE:
        jobs.cancel(db, job)
        audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="job.cancel", resource_type="job", resource_id=job.id)
    return job


@router.get("/matters/{matter_id}/jobs", response_model=list[JobOut])
def my_matter_jobs(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """The user's own unfinished work on a matter, so a page can pick it up again after a reload."""
    m = load_matter(db, ctx, matter_id)
    return db.scalars(select(Job).where(Job.matter_id == m.id, Job.tenant_id == ctx.tenant_id, Job.user_id == ctx.user_id,
                                        Job.status.in_(jobs.ACTIVE)).order_by(Job.created_at)).all()
