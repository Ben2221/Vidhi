from __future__ import annotations

import contextvars
from typing import Any

from sqlalchemy.orm import Session

from .models import AuditEvent

correlation_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("correlation_id", default=None)


def record(
    db: Session,
    *,
    tenant_id: str | None,
    actor_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    outcome: str = "success",
    detail: dict[str, Any] | None = None,
    commit: bool = True,
) -> None:
    """Append an audit event. `detail` must hold identifiers/metadata only, never document text."""
    db.add(
        AuditEvent(
            tenant_id=tenant_id,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            correlation_id=correlation_id.get(),
            matter_id=resource_id if resource_type == "matter" else db.info.get("matter_id"),
            detail=detail or {},
        )
    )
    if commit:
        db.commit()
