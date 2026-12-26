"""AI usage: one row per model call, and the limits per person and per firm.

The check runs before a call, so calls already in flight can push the total slightly past a limit.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .ai.provider import LLMResult, ProviderUnavailable
from .clock import IST
from .config import get_settings
from .models import AIUsage, Tenant, utcnow


class AllowanceUsed(ProviderUnavailable):
    pass


def _day_start() -> datetime:
    return utcnow().astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)


def _tokens(db: Session, *where) -> int:
    return db.scalar(select(func.coalesce(func.sum(AIUsage.input_tokens + AIUsage.output_tokens), 0)).where(*where)) or 0


def limits(db: Session, tenant_id: str) -> tuple[int, int]:
    """(tokens per person per day, tokens per firm per month). 0 means no limit. Operators set exceptions per firm."""
    s = get_settings()
    tenant = db.get(Tenant, tenant_id)
    own = (tenant.policy or {}) if tenant else {}
    return int(own.get("ai_user_daily_tokens", s.ai_user_daily_tokens)), int(own.get("ai_firm_monthly_tokens", s.ai_firm_monthly_tokens))


def used(db: Session, tenant_id: str, user_id: str) -> tuple[int, int]:
    day = _day_start()
    return (_tokens(db, AIUsage.tenant_id == tenant_id, AIUsage.user_id == user_id, AIUsage.created_at >= day),
            _tokens(db, AIUsage.tenant_id == tenant_id, AIUsage.created_at >= day.replace(day=1)))


def check(db: Session, tenant_id: str, user_id: str) -> None:
    per_user, per_firm = limits(db, tenant_id)
    if not per_user and not per_firm:
        return
    today, month = used(db, tenant_id, user_id)
    if per_firm and month >= per_firm:
        raise AllowanceUsed("Your firm has used its AI allowance for this month")
    if per_user and today >= per_user:
        raise AllowanceUsed("You have used your AI allowance for today")


def record(db: Session, tenant_id: str, user_id: str, matter_id: str | None, workflow: str, result: LLMResult | None,
           failure: ProviderUnavailable | None = None) -> None:
    usage = result.usage if result else (failure.usage if failure else {})
    db.add(AIUsage(tenant_id=tenant_id, user_id=user_id, matter_id=matter_id, workflow=workflow, job_id=db.info.get("job_id"),
                   provider=result.provider if result else (failure.provider or "unknown"),
                   model=result.model if result else (failure.model or "unknown"),
                   input_tokens=int(usage.get("input_tokens") or 0), output_tokens=int(usage.get("output_tokens") or 0),
                   latency_ms=result.latency_ms if result else 0, ok=result is not None))
    db.commit()


def summary(db: Session, tenant_id: str, days: int = 30) -> list[dict]:
    since = utcnow() - timedelta(days=days)
    rows = db.execute(select(AIUsage.user_id, AIUsage.workflow, func.count(), func.sum(AIUsage.input_tokens),
                             func.sum(AIUsage.output_tokens))
                      .where(AIUsage.tenant_id == tenant_id, AIUsage.created_at >= since)
                      .group_by(AIUsage.user_id, AIUsage.workflow)).all()
    return [{"user_id": u, "workflow": w, "calls": n, "input_tokens": int(i or 0), "output_tokens": int(o or 0)}
            for u, w, n, i, o in rows]
