"""Counts for a pilot: which suggestions people kept, corrected or refused, and how quotations held up.

A high share of approvals does not show that the suggestions are right, only that people accepted them. Time saved and
missed facts cannot be read from this data; ask the advocates.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import AIExecution, Draft, DraftVersion, EvidenceLink, Fact, Finding, MatterEvent, Task, utcnow

SUGGESTED = {"events": MatterEvent, "facts": Fact, "evidence links": EvidenceLink, "findings": Finding, "dates and directions": Task}
SUMS = ("citations_total", "citations_verified", "unsupported_statements", "statements_to_check")


def report(db: Session, tenant_id: str, days: int) -> dict[str, Any]:
    since = utcnow() - timedelta(days=days)
    suggestions = {}
    for name, model in SUGGESTED.items():
        by = dict(db.execute(select(model.review_status, func.count()).where(model.tenant_id == tenant_id, model.origin != "manual", model.created_at >= since)
                             .group_by(model.review_status)).all())
        suggestions[name] = {s: by.get(s, 0) for s in ("suggested", "approved", "rejected")}
    workflows: dict[str, dict[str, int]] = {}
    for workflow, provider, validation, verdict in db.execute(select(AIExecution.workflow, AIExecution.provider, AIExecution.validation, AIExecution.review_status)
                                                              .where(AIExecution.tenant_id == tenant_id, AIExecution.created_at >= since)):
        w = workflows.setdefault(workflow, dict.fromkeys(("runs", "without_model", "marked_useful", "marked_wrong", *SUMS), 0))
        w["runs"] += 1
        w["without_model"] += provider == "deterministic"
        w["marked_useful"] += verdict == "accepted"
        w["marked_wrong"] += verdict == "rejected"
        for k in SUMS:
            w[k] += int((validation or {}).get(k) or 0)
    written = select(Draft).where(Draft.tenant_id == tenant_id, Draft.ai_execution_id.is_not(None), Draft.created_at >= since).subquery()
    drafts = db.scalar(select(func.count()).select_from(written))
    approved = db.scalar(select(func.count()).select_from(written).where(written.c.status == "approved"))
    edited = db.scalar(select(func.count(func.distinct(DraftVersion.draft_id))).where(DraftVersion.draft_id.in_(select(written.c.id))))
    return {"days": days, "suggestions": suggestions, "workflows": workflows, "drafts": {"written": drafts, "edited": edited, "approved": approved}}
