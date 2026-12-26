"""What each kind of job does. Every handler authorises first, exactly as the matching endpoint does."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .ai import evidence, judgments
from .ai.drafting import case_review
from .ai.provider import ProviderUnavailable
from .ai.workflows import answer_question, generate_chronology, research_note
from .deps import Ctx, load_matter
from .ingestion.authorities import ingest_authority
from .models import Conversation, Document, Job, LegalAuthority

RESEARCH_FILTERS = ("authority_type", "court", "date_from", "date_to", "as_of")


def _audit(db: Session, ctx: Ctx, action: str, resource_type: str, resource_id: str, **detail: Any) -> None:
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=action, resource_type=resource_type,
                 resource_id=resource_id, detail=detail)


def load_conversation(db: Session, ctx: Ctx, matter_id: str, conversation_id: str) -> Conversation:
    c = db.get(Conversation, conversation_id)
    if c is None or (c.tenant_id, c.matter_id, c.user_id) != (ctx.tenant_id, matter_id, ctx.user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return c


def ask(db: Session, ctx: Ctx, matter_id: str, params: dict[str, Any], progress=None) -> dict[str, Any]:
    m = load_matter(db, ctx, matter_id)
    conversation = load_conversation(db, ctx, m.id, params["conversation_id"]) if params.get("conversation_id") else None
    r = answer_question(db, ctx, m, params["question"], params.get("document_ids"), params.get("include_older_versions", False), conversation)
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


def judgment_summary(db: Session, ctx: Ctx, matter_id: str | None, params: dict[str, Any], progress=None) -> dict[str, Any]:
    a = db.get(LegalAuthority, params["authority_id"])
    if a is None or a.status != "ready":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Authority not found")
    try:
        r = judgments.judgment_summary(db, ctx, a)
    except ProviderUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"{exc}. A summary needs the AI provider.") from exc
    _audit(db, ctx, "ai.judgment_summary", "legal_authority", a.id)
    return r


def compare_judgments(db: Session, ctx: Ctx, matter_id: str | None, params: dict[str, Any], progress=None) -> dict[str, Any]:
    if matter_id:
        load_matter(db, ctx, matter_id, write=True)
    ids = list(dict.fromkeys(params["authority_ids"]))
    found = {a.id: a for a in db.scalars(select(LegalAuthority).where(LegalAuthority.id.in_(ids), LegalAuthority.status == "ready",
                                                                     LegalAuthority.authority_type == "judgment"))}
    if len(ids) < 2 or len(found) < len(ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose two to four different judgments from the corpus")
    r = judgments.compare_judgments(db, ctx, [found[i] for i in ids], params["question"], matter_id)
    _audit(db, ctx, "ai.case_comparison", "draft", r["draft_id"], matter_id=matter_id, validation=r["validation"])
    return r


def facts(db: Session, ctx: Ctx, matter_id: str, params: dict[str, Any], progress=None) -> dict[str, Any]:
    m = load_matter(db, ctx, matter_id, write=True)
    r = evidence.extract_facts(db, ctx, m, progress)
    _audit(db, ctx, "ai.facts", "matter", m.id, facts_created=r["facts_created"], mode=r["mode"])
    return r


def evidence_map(db: Session, ctx: Ctx, matter_id: str, params: dict[str, Any], progress=None) -> dict[str, Any]:
    m = load_matter(db, ctx, matter_id, write=True)
    r = evidence.map_evidence(db, ctx, m, progress)
    _audit(db, ctx, "ai.evidence_map", "matter", m.id, links_created=r["links_created"], mode=r["mode"])
    return r


def statement_comparison(db: Session, ctx: Ctx, matter_id: str, params: dict[str, Any], progress=None) -> dict[str, Any]:
    m = load_matter(db, ctx, matter_id, write=True)
    ids = list(dict.fromkeys(params["document_ids"]))
    ready = set(db.scalars(select(Document.id).where(Document.id.in_(ids), Document.matter_id == m.id, Document.tenant_id == ctx.tenant_id,
                                                     Document.status == "ready")))
    if ready != set(ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found, or not read yet")
    r = evidence.compare_statements(db, ctx, m, ids, params.get("topic"))
    _audit(db, ctx, "ai.statement_comparison", "matter", m.id, created=r["created"], mode=r["mode"])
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
    "facts": _ai(facts),
    "evidence_map": _ai(evidence_map),
    "statement_comparison": _ai(statement_comparison),
    "judgment_summary": _ai(judgment_summary),
    "case_comparison": _ai(compare_judgments),
    "ingest_authority": _authority,
}
AI_KINDS = tuple(k for k in HANDLERS if k != "ingest_authority")
