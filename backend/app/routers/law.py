"""The structure of the legal corpus: citations, treatment of judgments, provisions, summaries, comparison, coverage."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, citations, job_handlers, jobs
from ..ai.validation import quote_in
from ..db import get_db
from ..deps import Ctx, get_ctx, load_matter, require_platform_admin
from ..models import AuthorityPassage, AuthorityTreatment, LegalAuthority, LegalSource, Provision, utcnow
from ..schemas import CitationCheckIn, CompareJudgmentsIn, JobOut, ProvisionPatch, TreatmentIn, TreatmentPatch

router = APIRouter(tags=["law"])


def ready(db: Session, authority_id: str) -> LegalAuthority:
    a = db.get(LegalAuthority, authority_id)
    if a is None or a.status != "ready":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Authority not found")
    return a


@router.post("/research/citations/check")
def check_citations(body: CitationCheckIn, _: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Look up every case citation in a text. The text is not stored."""
    return citations.check_text(db, body.text)


@router.get("/research/coverage")
def coverage(_: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """What the corpus holds, so that nobody reads an empty result as the state of the law."""
    date = func.coalesce(LegalAuthority.decision_date, LegalAuthority.effective_date)
    rows = db.execute(select(LegalAuthority.authority_type, LegalAuthority.court_or_issuer, func.count(), func.min(date), func.max(date))
                      .where(LegalAuthority.status == "ready", LegalAuthority.is_current)
                      .group_by(LegalAuthority.authority_type, LegalAuthority.court_or_issuer)
                      .order_by(LegalAuthority.authority_type, LegalAuthority.court_or_issuer)).all()
    return {"total": sum(r[2] for r in rows),
            "last_added": db.scalar(select(func.max(LegalAuthority.processed_at)).where(LegalAuthority.status == "ready")),
            "sources": db.scalars(select(LegalSource.name).where(LegalSource.id.in_(
                select(LegalAuthority.source_id).where(LegalAuthority.status == "ready"))).order_by(LegalSource.name)).all(),
            "groups": [{"type": t, "court_or_issuer": c, "count": n, "from": a, "to": b} for t, c, n, a, b in rows]}


@router.post("/research/authorities/{authority_id}/summary")
def summarise(authority_id: str, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    a = ready(db, authority_id)
    if a.authority_type != "judgment":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Only judgments can be summarised")
    params = {"authority_id": a.id}
    if not background:
        return job_handlers.judgment_summary(db, ctx, None, params)
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, "judgment_summary", params))


@router.post("/research/compare")
def compare(body: CompareJudgmentsIn, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    params = body.model_dump(exclude={"matter_id"})
    if not background:
        return job_handlers.compare_judgments(db, ctx, body.matter_id, params)
    if body.matter_id:
        load_matter(db, ctx, body.matter_id, write=True)
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, "case_comparison", params, body.matter_id))


# --- kept by corpus administrators --------------------------------------------------------------------------------


@router.get("/corpus/treatments")
def list_treatments(only: str = "suggested", _: Ctx = Depends(require_platform_admin), db: Session = Depends(get_db)):
    rows = db.execute(select(AuthorityTreatment, LegalAuthority).join(LegalAuthority, LegalAuthority.id == AuthorityTreatment.authority_id)
                      .where(AuthorityTreatment.status == only, LegalAuthority.is_current).order_by(AuthorityTreatment.created_at).limit(200)).all()
    known = citations.resolve(db, [t.cited_key for t, _ in rows])
    return [{"id": t.id, "treatment": t.treatment, "status": t.status, "citation": t.citation, "quote": t.quote, "locator": t.locator,
             "by_id": a.id, "by_title": a.title, "target_id": known[t.cited_key].id if t.cited_key in known else None,
             "target_title": known[t.cited_key].title if t.cited_key in known else None} for t, a in rows]


@router.patch("/corpus/treatments/{treatment_id}")
def review_treatment(treatment_id: str, body: TreatmentPatch, ctx: Ctx = Depends(require_platform_admin), db: Session = Depends(get_db)):
    t = db.get(AuthorityTreatment, treatment_id)
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if body.treatment:
        t.treatment = body.treatment
    t.status, t.reviewed_by, t.reviewed_at = body.status, ctx.user_id, utcnow()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="corpus.treatment.review", resource_type="authority_treatment",
                 resource_id=t.id, detail={"status": t.status, "treatment": t.treatment})
    return {"id": t.id, "status": t.status, "treatment": t.treatment}


@router.post("/corpus/authorities/{authority_id}/treatments", status_code=201)
def add_treatment(authority_id: str, body: TreatmentIn, ctx: Ctx = Depends(require_platform_admin), db: Session = Depends(get_db)):
    """Record how this judgment treats another. The quotation must be in this judgment."""
    a = ready(db, authority_id)
    passage = next((p for p in db.scalars(select(AuthorityPassage).where(AuthorityPassage.authority_id == a.id).order_by(AuthorityPassage.seq))
                    if quote_in(body.quote, p.text)), None)
    if passage is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The quotation was not found in this judgment")
    found = citations.find(body.citation)
    t = AuthorityTreatment(authority_id=a.id, cited_key=citations.key(body.citation), citation=found[0].normal if found else body.citation,
                           treatment=body.treatment, quote=body.quote, locator=passage.locator, status="verified", reviewed_by=ctx.user_id,
                           reviewed_at=utcnow())
    db.add(t)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="corpus.treatment.create", resource_type="authority_treatment",
                 resource_id=t.id, detail={"treatment": t.treatment})
    return {"id": t.id, "status": t.status, "treatment": t.treatment}


@router.patch("/corpus/provisions/{provision_id}")
def update_provision(provision_id: str, body: ProvisionPatch, ctx: Ctx = Depends(require_platform_admin), db: Session = Depends(get_db)):
    """Record when a provision was in force. A date needs its source."""
    p = db.get(Provision, provision_id)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if (body.effective_from or body.effective_to) and not body.amendment_source:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Give the notification or amending Act that sets these dates")
    if body.effective_from and body.effective_to and body.effective_from > body.effective_to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The start date is after the end date")
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="corpus.provision.update", resource_type="provision", resource_id=p.id)
    return provision_view(p)


def provision_view(p: Provision) -> dict:
    return {"id": p.id, "number": p.number, "heading": p.heading, "page_number": p.page_number, "effective_from": p.effective_from,
            "effective_to": p.effective_to, "amendment_note": p.amendment_note, "amendment_source": p.amendment_source}
