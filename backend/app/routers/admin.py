from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import Ctx, require_tenant_admin
from ..models import AIExecution, AuditEvent, Document, Matter
from ..schemas import AuditOut, DocumentOut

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
        "ai_runs": {w: {"count": c, "total_latency_ms": int(l or 0)} for w, c, l in ai_rows},
        "ai_feedback": dict(db.execute(select(AIExecution.review_status, func.count()).where(AIExecution.tenant_id == ctx.tenant_id)
                                       .group_by(AIExecution.review_status)).all()),
    }
