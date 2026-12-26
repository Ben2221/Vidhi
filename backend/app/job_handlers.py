"""What each kind of job does. Every handler authorises first, exactly as the matching endpoint does."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import audit
from .ai.drafting import case_review
from .ai.workflows import answer_question, generate_chronology, research_note
from .deps import Ctx, load_matter
from .ingestion.authorities import ingest_authority
from .models import Job

RESEARCH_FILTERS = ("authority_type", "court", "date_from", "date_to", "as_of")


def _audit(db: Session, ctx: Ctx, action: str, resource_type: str, resource_id: str, **detail: Any) -> None:
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=action, resource_type=resource_type,
                 resource_id=resource_id, detail=detail)


def ask(db: Session, ctx: Ctx, matter_id: str, params: dict[str, Any], progress=None) -> dict[str, Any]:
    m = load_matter(db, ctx, matter_id)
    r = answer_question(db, ctx, m, params["question"], params.get("document_ids"), params.get("include_older_versions", False))
    _audit(db, ctx, "ai.matter_qa", "ai_execution", r["execution_id"], matter_id=m.id, validation=r["validation"])
    return r


def chronology(db: Session, ctx: Ctx, matter_id: str, params: dict[str, Any], progress=None) -> dict[str, Any]:
    m = load_matter(db, ctx, matter_id, write=True)
    r = generate_chronology(db, ctx, m, progress)
    _audit(db, ctx, "ai.chronology", "matter", m.id, **{k: v for k, v in r.items() if k != "notice"})
    return r


def review(db: Session, ctx: Ctx, matter_id: str, params: dict[str, Any], progress=None) -> dict[str, Any]:
    m = load_matter(db, ctx, matter_id, write=True)
    r = case_review(db, ctx, m, params.get("focus"))
    _audit(db, ctx, "ai.case_review", "draft", r["draft_id"], matter_id=m.id, validation=r["validation"],
           omitted_documents=len(r["omitted_documents"]))
    return r


def research(db: Session, ctx: Ctx, matter_id: str | None, params: dict[str, Any], progress=None) -> dict[str, Any]:
    m = load_matter(db, ctx, matter_id, write=True) if matter_id else None
    r = research_note(db, ctx, params["question"], m, {k: params[k] for k in RESEARCH_FILTERS if params.get(k)})
    _audit(db, ctx, "ai.research_note", "draft", r["draft_id"], matter_id=matter_id, validation=r["validation"])
    return r


def _ai(fn):
    return lambda db, ctx, job, progress: fn(db, ctx, job.matter_id, job.params, progress)


def _authority(db: Session, ctx: Ctx, job: Job, progress) -> dict[str, Any]:
    return ingest_authority(db, ctx, job.params["authority_id"])


HANDLERS = {
    "ask": _ai(ask),
    "chronology": _ai(chronology),
    "case_review": _ai(review),
    "research_note": _ai(research),
    "ingest_authority": _authority,
}
