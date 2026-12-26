from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, usage
from ..db import get_db
from ..deps import Ctx, load_matter, require_tenant_admin
from ..quality import report
from ..retention import due_for_deletion
from ..models import AIExecution, AuditEvent, Document, Matter, Membership, User
from ..schemas import AuditOut, DocumentOut, HoldIn

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/audit", response_model=list[AuditOut])
def audit_log(action: str | None = None, resource_id: str | None = None, limit: int = Query(default=200, le=1000),
              ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    stmt = select(AuditEvent).where(AuditEvent.tenant_id == ctx.tenant_id)
    if action:
        stmt = stmt.where(AuditEvent.action.like(f"{action}%"))
    if resource_id:
        stmt = stmt.where(AuditEvent.resource_id == resource_id)
    return db.scalars(stmt.order_by(AuditEvent.created_at.desc()).limit(limit)).all()


@router.get("/ingestion", response_model=list[DocumentOut])
def ingestion_jobs(ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    """Documents not yet ready (queued, processing, failed) - the failed-jobs admin view."""
    return db.scalars(select(Document).where(Document.tenant_id == ctx.tenant_id, Document.status != "ready")
                      .order_by(Document.created_at.desc()).limit(500)).all()


@router.get("/usage")
def ai_usage(ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    """Tokens used in the last 30 days by person and workflow, with the firm's limits."""
    per_user, per_firm = usage.limits(db, ctx.tenant_id)
    names = dict(db.execute(select(User.id, User.name).join(Membership, Membership.user_id == User.id)
                            .where(Membership.tenant_id == ctx.tenant_id)).all())
    return {"user_daily_limit": per_user, "firm_monthly_limit": per_firm,
            "firm_used_this_month": usage.used(db, ctx.tenant_id, ctx.user_id)[1],
            "rows": [{**r, "name": names.get(r["user_id"], "former member")} for r in usage.summary(db, ctx.tenant_id)]}


@router.get("/stats")
def stats(ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    def count(model, *where):
        return db.scalar(select(func.count()).select_from(model).where(model.tenant_id == ctx.tenant_id, *where))

    ai_rows = db.execute(
        select(AIExecution.workflow, func.count(), func.sum(AIExecution.latency_ms))
        .where(AIExecution.tenant_id == ctx.tenant_id).group_by(AIExecution.workflow)
    ).all()
    return {
        "matters": count(Matter),
        "documents": count(Document),
        "documents_failed": count(Document, Document.status == "failed"),
        "documents_quarantined": count(Document, Document.status == "quarantined"),
        "pages_low_confidence": db.scalar(select(func.coalesce(func.sum(Document.low_confidence_pages), 0)).where(Document.tenant_id == ctx.tenant_id)),
        "ai_runs": {w: {"count": c, "total_latency_ms": int(ms or 0)} for w, c, ms in ai_rows},
        "ai_feedback": dict(db.execute(select(AIExecution.review_status, func.count()).where(AIExecution.tenant_id == ctx.tenant_id)
                                       .group_by(AIExecution.review_status)).all()),
    }


@router.get("/quality")
def quality(days: int = Query(default=90, ge=1, le=3650), ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    """What people did with Vidhi's suggestions, and how its quotations held up. Counts only."""
    return report(db, ctx.tenant_id, days)


# --- how long matters are kept ------------------------------------------------------------------------------------------------


def _kept(m: Matter) -> dict:
    return {"id": m.id, "title": m.title, "status": m.status, "closed_at": m.closed_at, "hold_reason": m.hold_reason}


@router.get("/retention")
def retention(ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    """Matters closed for longer than the firm keeps them, and matters on hold. A person deletes; nothing here does."""
    held = db.scalars(select(Matter).where(Matter.tenant_id == ctx.tenant_id, Matter.hold_reason.is_not(None)).order_by(Matter.title)).all()
    return {"due": [_kept(m) for m in due_for_deletion(db, ctx.tenant_id)], "on_hold": [_kept(m) for m in held]}


@router.put("/matters/{matter_id}/hold")
def hold(matter_id: str, body: HoldIn, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    m.hold_reason = body.reason
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="matter.hold" if body.reason else "matter.release", resource_type="matter",
                 resource_id=m.id)
    return _kept(m)
