"""Facts, evidence links, the evidence matrix and possible inconsistencies. Machine suggestions wait for a lawyer."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, job_handlers, jobs
from ..ai import evidence
from ..ai.validation import quote_in, statement_checks
from ..db import get_db
from ..deps import Ctx, get_ctx, load_matter, refuse_if_held, require_approver
from ..models import Document, DocumentPage, EvidenceLink, Fact, Finding, Matter
from ..schemas import (CompareStatementsIn, DraftOut, EvidenceLinkIn, EvidenceLinkOut, EvidenceLinkPatch, FactIn, FactOut, FactPatch, FindingOut,
                       FindingPatch, JobOut)

router = APIRouter(prefix="/matters/{matter_id}", tags=["evidence"])


def _run(db: Session, ctx: Ctx, kind: str, handler, matter_id: str, params: dict, response: Response, background: bool, once: bool = True):
    if not background:
        return handler(db, ctx, matter_id, params)
    m = load_matter(db, ctx, matter_id, write=True)
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, kind, params, m.id, once=once))


def _get(db: Session, ctx: Ctx, m: Matter, model, row_id: str):
    row = db.scalar(select(model).where(model.id == row_id, model.matter_id == m.id, model.tenant_id == ctx.tenant_id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return row


def _review(db: Session, ctx: Ctx, row, changes: dict[str, Any], what: str) -> None:
    """The rule used for chronology events: only approvers decide, and an edit by anyone else needs a fresh decision."""
    if "review_status" in changes and changes["review_status"] != row.review_status:
        require_approver(ctx, f"approve or reject {what}")
    for k, v in changes.items():
        setattr(row, k, v)
    if set(changes) - {"review_status", "note"} and "review_status" not in changes:
        row.review_status = "approved" if ctx.can_approve else "suggested"
    row.reviewed_by = ctx.user_id if ctx.can_approve else None
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=f"{what}.update", resource_type=what, resource_id=row.id,
                 detail={"fields": sorted(changes), "status": row.review_status})


# --- facts ---------------------------------------------------------------------------------------------------------------


@router.get("/facts", response_model=list[FactOut])
def list_facts(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    return db.scalars(select(Fact).where(Fact.matter_id == m.id, Fact.tenant_id == ctx.tenant_id).order_by(Fact.created_at)).all()


@router.post("/facts", response_model=FactOut, status_code=201)
def add_fact(matter_id: str, body: FactIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    f = Fact(tenant_id=ctx.tenant_id, matter_id=m.id, origin="manual", review_status="approved" if ctx.can_approve else "suggested",
             reviewed_by=ctx.user_id if ctx.can_approve else None, **body.model_dump())
    db.add(f)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="facts.create", resource_type="facts", resource_id=f.id)
    return f


@router.post("/facts/generate")
def generate_facts(matter_id: str, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return _run(db, ctx, "facts", job_handlers.facts, matter_id, {}, response, background)


@router.patch("/facts/{fact_id}", response_model=FactOut)
def update_fact(matter_id: str, fact_id: str, body: FactPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    f = _get(db, ctx, m, Fact, fact_id)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if "text" in changes and f.source_quote:
        f.checks = statement_checks(changes["text"], [f.source_quote])
    _review(db, ctx, f, changes, "facts")
    return f


@router.delete("/facts/{fact_id}", status_code=204)
def delete_fact(matter_id: str, fact_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    f = _get(db, ctx, m, Fact, fact_id)
    refuse_if_held(m)
    if f.review_status == "approved":
        require_approver(ctx, "delete an approved fact")
    db.delete(f)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="facts.delete", resource_type="facts", resource_id=fact_id)


# --- evidence ----------------------------------------------------------------------------------------------------------------


@router.post("/evidence/map")
def map_evidence(matter_id: str, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return _run(db, ctx, "evidence_map", job_handlers.evidence_map, matter_id, {}, response, background)


@router.get("/evidence/matrix")
def get_matrix(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    data = evidence.matrix(db, ctx, m)
    return {"documents": [{"id": d.id, "filename": d.filename, "doc_type": d.doc_type} for d in data["documents"]],
            "rows": [{"fact": FactOut.model_validate(r["fact"]), "links": [EvidenceLinkOut.model_validate(x) for x in r["links"]],
                      "state": r["state"], "gap": r["gap"]} for r in data["rows"]]}


@router.post("/evidence/matrix/draft", response_model=DraftOut, status_code=201)
def export_matrix(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    d = evidence.matrix_draft(db, ctx, m)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="draft.evidence_matrix", resource_type="draft", resource_id=d.id,
                 detail={"matter_id": m.id})
    return d


@router.post("/evidence/links", response_model=EvidenceLinkOut, status_code=201)
def add_link(matter_id: str, body: EvidenceLinkIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Link a passage to a fact by hand. The quotation must be on the page."""
    m = load_matter(db, ctx, matter_id, write=True)
    _get(db, ctx, m, Fact, body.fact_id)
    page = db.scalar(select(DocumentPage).join(Document, Document.id == DocumentPage.document_id).where(
        Document.id == body.document_id, Document.matter_id == m.id, Document.tenant_id == ctx.tenant_id, DocumentPage.page_number == body.page_number))
    if page is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page not found")
    if not quote_in(body.quote, page.text):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The quotation was not found on that page")
    x = EvidenceLink(tenant_id=ctx.tenant_id, matter_id=m.id, origin="manual", review_status="approved" if ctx.can_approve else "suggested",
                     reviewed_by=ctx.user_id if ctx.can_approve else None, **body.model_dump())
    db.add(x)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="evidence.create", resource_type="evidence", resource_id=x.id)
    return x


@router.patch("/evidence/links/{link_id}", response_model=EvidenceLinkOut)
def update_link(matter_id: str, link_id: str, body: EvidenceLinkPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    x = _get(db, ctx, m, EvidenceLink, link_id)
    _review(db, ctx, x, {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}, "evidence")
    return x


# --- statements that do not agree -----------------------------------------------------------------------------------------------


@router.post("/statements/compare")
def compare_statements(matter_id: str, body: CompareStatementsIn, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx),
                       db: Session = Depends(get_db)):
    return _run(db, ctx, "statement_comparison", job_handlers.statement_comparison, matter_id, body.model_dump(), response, background, once=False)


@router.get("/findings", response_model=list[FindingOut])
def list_findings(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    return db.scalars(select(Finding).where(Finding.matter_id == m.id, Finding.tenant_id == ctx.tenant_id).order_by(Finding.created_at.desc())).all()


@router.patch("/findings/{finding_id}", response_model=FindingOut)
def update_finding(matter_id: str, finding_id: str, body: FindingPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    f = _get(db, ctx, m, Finding, finding_id)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if "text" in changes:
        f.checks = evidence.tone_check(changes["text"], [c["quote"] for c in f.citations])
    _review(db, ctx, f, changes, "findings")
    return f
