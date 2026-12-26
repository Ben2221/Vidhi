"""Legal research over the curated public-law corpus, research notes and drafts; corpus admin."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import audit, citations, drafts, job_handlers, jobs
from ..ai.judgments import stored_summary, summary_view
from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, accessible_matter_ids, get_ctx, load_matter, require_approver, require_platform_admin, refuse_if_held
from ..downloads import content_disposition, safe_filename
from ..ingestion.extract import FileRejected, validate_file
from ..models import AuthorityCitation, AuthorityPassage, Draft, LegalAuthority, LegalSource, Provision
from ..retrieval import search_authorities
from ..schemas import AuthorityOut, DraftOut, DraftPatch, JobOut, ResearchIn, SourceIn, SourceOut
from ..storage import corpus_key, get_store, sha256_hex
from .law import provision_view

router = APIRouter(tags=["research"])


# --- search & notes --------------------------------------------------------------------


@router.get("/research/search")
def research_search(
    q: str = Query(min_length=2),
    authority_type: str | None = None,
    court: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    include_superseded: bool = False,
    k: int = Query(default=20, le=50),
    ctx: Ctx = Depends(get_ctx),
    db: Session = Depends(get_db),
):
    hits = search_authorities(db, q, k=k, authority_type=authority_type, court=court, date_from=date_from,
                              date_to=date_to, current_only=not include_superseded, as_of=as_of)
    return [{"score": h.score, "passage_id": h.source_id.removeprefix("A:"), "text": h.text, **h.meta} for h in hits]


@router.post("/research/notes")
def create_note(body: ResearchIn, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx),
                db: Session = Depends(get_db)):
    params = body.model_dump(exclude={"matter_id"})
    if not background:
        return job_handlers.research(db, ctx, body.matter_id, params)
    if body.matter_id:
        load_matter(db, ctx, body.matter_id, write=True)
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, "research_note", params, body.matter_id))


def load_draft(db: Session, ctx: Ctx, draft_id: str, write: bool = False) -> Draft:
    d = db.scalar(select(Draft).where(Draft.id == draft_id, Draft.tenant_id == ctx.tenant_id))
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    if d.matter_id:
        load_matter(db, ctx, d.matter_id, write=write)
    elif d.created_by != ctx.user_id and not ctx.is_tenant_admin:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    return d


def clean_text(d: Draft) -> str:
    if d.status != "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, "A clean copy is available once an advocate has approved the draft")
    return drafts.clean(d.content)


@router.get("/drafts", response_model=list[DraftOut])
def list_drafts(matter_id: str | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(Draft).where(Draft.tenant_id == ctx.tenant_id)
    if matter_id:
        load_matter(db, ctx, matter_id)
        stmt = stmt.where(Draft.matter_id == matter_id)
    else:
        ids = accessible_matter_ids(db, ctx)
        if ids is not None:
            stmt = stmt.where(or_(Draft.matter_id.in_(ids), (Draft.matter_id.is_(None)) & (Draft.created_by == ctx.user_id)))
    return db.scalars(stmt.order_by(Draft.updated_at.desc()).limit(200)).all()


@router.get("/drafts/{draft_id}", response_model=DraftOut)
def get_draft(draft_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = load_draft(db, ctx, draft_id)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="draft.view", resource_type="draft", resource_id=d.id)
    return d


@router.get("/drafts/{draft_id}/export.docx")
def export_draft_docx(draft_id: str, clean: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    from ..export_docx import markdown_to_docx

    d = load_draft(db, ctx, draft_id)
    data = markdown_to_docx(d.title, clean_text(d) if clean else d.content, header="" if d.status == "approved" else "DRAFT - not approved")
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="draft.export", resource_type="draft",
                 resource_id=d.id, detail={"format": "docx", "clean": clean, "version": d.version})
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": content_disposition(f"{safe_filename(d.title, 'draft', 80)}.docx")})


@router.patch("/drafts/{draft_id}", response_model=DraftOut)
def update_draft(draft_id: str, body: DraftPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = load_draft(db, ctx, draft_id, write=True)
    db.refresh(d, with_for_update=True)  # one edit at a time, so that no version is lost
    if body.base_version is not None and body.base_version != d.version:
        raise HTTPException(status.HTTP_409_CONFLICT, "Someone changed this draft after you opened it. Copy your text, reload the page and try again.")
    sent = body.model_dump(exclude_unset=True, exclude={"base_version", "confirm_issues"})
    changes = {k: v for k, v in sent.items() if v is not None and v != getattr(d, k)}
    if "status" in changes:
        require_approver(ctx, "approve a draft or withdraw its approval")
    if {"title", "content"} & set(changes):
        drafts.keep_version(db, d, ctx.user_id)
    for k, v in changes.items():
        setattr(d, k, v)
    if changes and body.status != "approved":
        d.status = "draft"  # any edit needs fresh approval
    found = []
    if changes.get("status") == "approved" and (found := drafts.issues(db, d)) and not body.confirm_issues:
        raise HTTPException(status.HTTP_409_CONFLICT, {
            "code": "draft_issues", "message": f"The checks found {len(found)} point(s) to settle before approval.", "issues": found})
    if changes:
        d.approved_by = ctx.user_id if d.status == "approved" else None
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="draft.update", resource_type="draft",
                 resource_id=d.id, detail={"fields": sorted(changes), "version": d.version, **({"issues_accepted": len(found)} if found else {})})
    return d


@router.delete("/drafts/{draft_id}", status_code=204)
def delete_draft(draft_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = load_draft(db, ctx, draft_id, write=True)
    if d.matter_id:
        refuse_if_held(load_matter(db, ctx, d.matter_id))
    if d.status == "approved":
        require_approver(ctx, "delete an approved draft")
    db.delete(d)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="draft.delete", resource_type="draft", resource_id=draft_id)


# --- corpus: sources registry & authorities ---------------------------------------------


@router.get("/corpus/sources", response_model=list[SourceOut])
def list_sources(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return db.scalars(select(LegalSource).order_by(LegalSource.name)).all()


@router.post("/corpus/sources", response_model=SourceOut, status_code=201)
def create_source(body: SourceIn, ctx: Ctx = Depends(require_platform_admin), db: Session = Depends(get_db)):
    s = LegalSource(**body.model_dump())
    db.add(s)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="corpus.source.create", resource_type="legal_source", resource_id=s.id)
    return s


@router.patch("/corpus/sources/{source_id}", response_model=SourceOut)
def update_source(source_id: str, body: SourceIn, ctx: Ctx = Depends(require_platform_admin), db: Session = Depends(get_db)):
    s = db.get(LegalSource, source_id)
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    s.last_checked = datetime.now(timezone.utc)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="corpus.source.update", resource_type="legal_source", resource_id=s.id)
    return s


@router.get("/corpus/authorities", response_model=list[AuthorityOut])
def list_authorities(q: str | None = None, include_superseded: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(LegalAuthority)
    if not include_superseded:
        # Platform admins also see uploads that are still being read, or failed.
        current = LegalAuthority.is_current.is_(True)
        stmt = stmt.where(or_(current, LegalAuthority.status != "ready") if ctx.is_platform_admin else current)
    if q:
        stmt = stmt.where(or_(LegalAuthority.title.ilike(f"%{q}%"), LegalAuthority.citation.ilike(f"%{q}%")))
    return db.scalars(stmt.order_by(LegalAuthority.created_at.desc()).limit(500)).all()


@router.get("/corpus/authorities/{authority_id}")
def get_authority(authority_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    a = db.get(LegalAuthority, authority_id)
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Authority not found")
    passages = db.scalars(select(AuthorityPassage).where(AuthorityPassage.authority_id == a.id).order_by(AuthorityPassage.seq, AuthorityPassage.page_number)).all()
    cites = db.scalars(select(AuthorityCitation).where(AuthorityCitation.authority_id == a.id)).all()
    known = citations.resolve(db, [c.cited_key for c in cites])
    treatments = citations.treatments_of(db, [a.id]).get(a.id, [])
    summary = stored_summary(db, a)
    source = db.get(LegalSource, a.source_id)
    versions = db.scalars(
        select(LegalAuthority).where(or_(LegalAuthority.id == a.supersedes_id, LegalAuthority.supersedes_id == a.id))
    ).all()
    return {
        "authority": AuthorityOut.model_validate(a).model_dump(mode="json"),
        "source": {"name": source.name, "attribution": source.attribution, "canonical_url": source.canonical_url} if source else None,
        "related_versions": [AuthorityOut.model_validate(v).model_dump(mode="json") for v in versions],
        "provisions": [provision_view(p) for p in db.scalars(select(Provision).where(Provision.authority_id == a.id).order_by(Provision.seq))],
        "cites": [{"citation": c.citation, "locator": c.locator, "authority_id": known[c.cited_key].id if c.cited_key in known else None,
                   "title": known[c.cited_key].title if c.cited_key in known else None} for c in cites],
        "treatments": treatments, "treatment_warning": {**w, "text": citations.describe(w)} if (w := citations.warning(treatments)) else None,
        "summary": summary_view(summary) if summary else None,
        "passages": [{"id": p.id, "locator": p.locator, "page_number": p.page_number, "text": p.text} for p in passages],
    }


@router.get("/corpus/authorities/{authority_id}/original")
def authority_original(authority_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    a = db.get(LegalAuthority, authority_id)
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Authority not found")
    if a.status == "quarantined" or a.scan_status == "pending":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This file has not passed the malware check")
    media = "application/pdf" if a.storage_key.endswith(".pdf") else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return Response(get_store().get(a.storage_key), media_type=media, headers={"X-Content-SHA256": a.sha256})


@router.post("/corpus/authorities", response_model=AuthorityOut, status_code=201)
def add_authority(
    file: UploadFile = File(...),
    source_id: str = Form(...),
    authority_type: str = Form(...),
    title: str = Form(...),
    citation: str | None = Form(None),
    court_or_issuer: str | None = Form(None),
    jurisdiction: str | None = Form(None),
    decision_date: str | None = Form(None),
    effective_date: str | None = Form(None),
    publication_date: str | None = Form(None),
    source_url: str | None = Form(None),
    supersedes_id: str | None = Form(None),
    ctx: Ctx = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    if authority_type not in ("act", "judgment", "rule", "notification"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "authority_type must be act|judgment|rule|notification")
    source = db.get(LegalSource, source_id)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    if not source.terms_review_date or source.commercial_use == "restricted":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Source terms must be reviewed (and not restricted) before ingesting material from it")
    s = get_settings()
    data = file.file.read(s.max_upload_mb * 1024 * 1024 + 1)
    try:
        ext, _ = validate_file(file.filename or "authority", data, s.max_upload_mb * 1024 * 1024)
    except FileRejected as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    digest = sha256_hex(data)
    dup = db.scalar(select(LegalAuthority).where(LegalAuthority.sha256 == digest))
    if dup is not None and dup.status == "failed":
        dup.status, dup.error = "queued", None
        jobs.start(db, ctx, "ingest_authority", {"authority_id": dup.id})
        return dup
    if dup is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Identical document already ingested as {dup.id}")
    version = 1
    previous = None
    if supersedes_id:
        previous = db.get(LegalAuthority, supersedes_id)
        if previous is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Superseded authority not found")
        version = previous.version + 1
    key = corpus_key(digest, ext)
    get_store().put(key, data)
    a = LegalAuthority(
        source_id=source.id, authority_type=authority_type, title=title, citation=citation, court_or_issuer=court_or_issuer,
        jurisdiction=jurisdiction, decision_date=decision_date or None, effective_date=effective_date or None,
        publication_date=publication_date or None, source_url=source_url, retrieved_at=datetime.now(timezone.utc),
        sha256=digest, storage_key=key, version=version, supersedes_id=supersedes_id,
        status="queued", is_current=False,
    )
    db.add(a)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="corpus.authority.create", resource_type="legal_authority",
                 resource_id=a.id, detail={"sha256": digest, "supersedes": supersedes_id})
    jobs.start(db, ctx, "ingest_authority", {"authority_id": a.id})  # scanned and read by the worker
    return a
