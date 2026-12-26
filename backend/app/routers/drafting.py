"""Document templates, documents written from them, and the versions of a draft."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, drafts, job_handlers, jobs
from ..compare import compare
from ..db import get_db
from ..deps import Ctx, get_ctx, load_matter, require_approver
from ..models import Draft, DraftTemplate, DraftVersion, User
from ..schemas import DocumentIn, JobOut, TemplateIn
from ..templates import BUILT_IN, Template, problems
from .research import clean_text, load_draft

router = APIRouter(tags=["drafting"])


def _view(t: Template) -> dict:
    return {"id": t.id or None, "kind": t.kind, "name": t.name, "body": t.body, "asks": t.asks, "built_in": not t.id}


@router.get("/templates")
def list_templates(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    own = db.scalars(select(DraftTemplate).where(DraftTemplate.tenant_id == ctx.tenant_id).order_by(DraftTemplate.name))
    return [_view(t) for t in BUILT_IN.values()] + [_view(Template(t.kind, t.name, t.body, t.id)) for t in own]


def _checked(body: TemplateIn) -> dict:
    if body.kind not in BUILT_IN:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown kind of document")
    if found := problems(body.body):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "; ".join(found))
    return body.model_dump()


def _own(db: Session, ctx: Ctx, template_id: str) -> DraftTemplate:
    require_approver(ctx, "change the firm's templates")
    t = db.scalar(select(DraftTemplate).where(DraftTemplate.id == template_id, DraftTemplate.tenant_id == ctx.tenant_id))
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found")
    return t


def _audit(db: Session, ctx: Ctx, action: str, template_id: str) -> None:
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=f"template.{action}", resource_type="template", resource_id=template_id)


@router.post("/templates", status_code=201)
def add_template(body: TemplateIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    require_approver(ctx, "change the firm's templates")
    t = DraftTemplate(tenant_id=ctx.tenant_id, updated_by=ctx.user_id, **_checked(body))
    db.add(t)
    db.flush()
    _audit(db, ctx, "create", t.id)
    return _view(Template(t.kind, t.name, t.body, t.id))


@router.put("/templates/{template_id}")
def change_template(template_id: str, body: TemplateIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    t = _own(db, ctx, template_id)
    for k, v in _checked(body).items():
        setattr(t, k, v)
    t.updated_by = ctx.user_id
    _audit(db, ctx, "update", t.id)
    return _view(Template(t.kind, t.name, t.body, t.id))


@router.delete("/templates/{template_id}", status_code=204)
def delete_template(template_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    db.delete(_own(db, ctx, template_id))
    _audit(db, ctx, "delete", template_id)


@router.post("/matters/{matter_id}/documents/write")
def write(matter_id: str, body: DocumentIn, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if not background:
        return job_handlers.document(db, ctx, matter_id, body.model_dump())
    m = load_matter(db, ctx, matter_id, write=True)
    job_handlers.load_template(db, ctx, body.kind, body.template_id)  # say at once if it is not there
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, "document", body.model_dump(), m.id))


# --- one draft -------------------------------------------------------------------------------------------------------------


@router.get("/drafts/{draft_id}/issues")
def draft_issues(draft_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = load_draft(db, ctx, draft_id)
    return {"version": d.version, "issues": drafts.issues(db, d)}


@router.get("/drafts/{draft_id}/clean")
def clean_copy(draft_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = load_draft(db, ctx, draft_id)
    text = clean_text(d)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="draft.export", resource_type="draft", resource_id=d.id,
                 detail={"format": "print", "clean": True, "version": d.version})
    return {"title": d.title, "content": text}


def _text_of(db: Session, d: Draft, number: int) -> str:
    if number == d.version:
        return d.content
    v = db.scalar(select(DraftVersion).where(DraftVersion.draft_id == d.id, DraftVersion.number == number))
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Version not found")
    return v.content


@router.get("/drafts/{draft_id}/versions")
def versions(draft_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Newest first. `until` and `replaced_by` say when, and by whom, the version was replaced."""
    d = load_draft(db, ctx, draft_id)
    rows = db.execute(select(DraftVersion, User.name).outerjoin(User, User.id == DraftVersion.replaced_by).where(DraftVersion.draft_id == d.id)
                      .order_by(DraftVersion.number.desc())).all()
    return [{"number": d.version, "title": d.title, "status": d.status, "until": None, "replaced_by": None},
            *({"number": v.number, "title": v.title, "status": v.status, "until": v.created_at, "replaced_by": name} for v, name in rows)]


@router.get("/drafts/{draft_id}/versions/{number}")
def one_version(draft_id: str, number: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return {"number": number, "content": _text_of(db, load_draft(db, ctx, draft_id), number)}


@router.get("/drafts/{draft_id}/compare")
def compare_versions(draft_id: str, old: int, new: int, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = load_draft(db, ctx, draft_id)
    try:
        r = compare([(1, _text_of(db, d, old))], [(1, _text_of(db, d, new))])
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e)) from e
    return {"summary": r.summary(), "changes": [c.as_dict() for c in r.changes]}
