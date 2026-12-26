from __future__ import annotations

import json
import tempfile
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Ctx, accessible_matter_ids, firm_policy, get_ctx, load_matter, matter_permission
from ..downloads import content_disposition, safe_filename, withheld_reason
from ..models import Document, DocumentPage, Draft, EvidenceLink, Fact, Finding, Matter, MatterAccess, MatterEvent, Membership, Task, User
from ..retrieval import search_matter
from ..schemas import AccessIn, AccessOut, EvidenceLinkOut, FactOut, FindingOut, MatterIn, MatterOut, MatterPatch
from ..storage import get_store

router = APIRouter(prefix="/matters", tags=["matters"])


def _out_all(db: Session, ctx: Ctx, matters: list[Matter]) -> list[MatterOut]:
    """Permissions and counts for a whole list in two queries."""
    counts = dict(db.execute(select(Document.matter_id, func.count()).where(Document.tenant_id == ctx.tenant_id)
                             .group_by(Document.matter_id)).all())
    mine = dict(db.execute(select(MatterAccess.matter_id, MatterAccess.permission).where(
        MatterAccess.tenant_id == ctx.tenant_id, MatterAccess.user_id == ctx.user_id)).all())
    out = []
    for m in matters:
        row = MatterOut.model_validate(m)
        row.permission = "owner" if ctx.is_tenant_admin else mine.get(m.id)
        row.document_count = counts.get(m.id, 0)
        out.append(row)
    return out


def _out(db: Session, ctx: Ctx, m: Matter) -> MatterOut:
    out = MatterOut.model_validate(m)
    out.permission = matter_permission(db, ctx, m)
    out.document_count = db.scalar(select(func.count()).select_from(Document).where(Document.matter_id == m.id))
    return out


@router.get("", response_model=list[MatterOut])
def list_matters(
    q: str | None = None,
    status_: str | None = Query(default=None, alias="status"),
    ctx: Ctx = Depends(get_ctx),
    db: Session = Depends(get_db),
):
    stmt = select(Matter).where(Matter.tenant_id == ctx.tenant_id)
    ids = accessible_matter_ids(db, ctx)
    if ids is not None:
        stmt = stmt.where(Matter.id.in_(ids))
    if status_:
        stmt = stmt.where(Matter.status == status_)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Matter.title.ilike(like), Matter.case_number.ilike(like), Matter.court.ilike(like),
                              Matter.practice_area.ilike(like)))
    return _out_all(db, ctx, list(db.scalars(stmt.order_by(Matter.updated_at.desc())).all()))


@router.post("", response_model=MatterOut, status_code=201)
def create_matter(body: MatterIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if ctx.role == "reviewer":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Reviewers cannot create matters")
    data = body.model_dump()
    m = Matter(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **data)
    db.add(m)
    db.flush()
    db.add(MatterAccess(tenant_id=ctx.tenant_id, matter_id=m.id, user_id=ctx.user_id, permission="owner", granted_by=ctx.user_id))
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="matter.create", resource_type="matter", resource_id=m.id)
    return _out(db, ctx, m)


@router.get("/{matter_id}", response_model=MatterOut)
def get_matter(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return _out(db, ctx, load_matter(db, ctx, matter_id))


@router.patch("/{matter_id}", response_model=MatterOut)
def update_matter(matter_id: str, body: MatterPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(m, k, v)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="matter.update", resource_type="matter",
                 resource_id=m.id, detail={"fields": sorted(changes)})
    return _out(db, ctx, m)


@router.delete("/{matter_id}", status_code=204)
def delete_matter(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    if matter_permission(db, ctx, m) != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a matter owner can delete it")
    keys = db.scalars(select(Document.storage_key).where(Document.matter_id == m.id)).all()
    db.delete(m)
    db.commit()
    store = get_store()
    for key in set(keys):
        # Content-addressed: only delete bytes no other document in this tenant still references.
        if not db.scalar(select(func.count()).select_from(Document).where(Document.storage_key == key)):
            store.delete(key)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="matter.delete", resource_type="matter",
                 resource_id=matter_id, detail={"documents_deleted": len(keys)})


# --- access ---------------------------------------------------------------------------


@router.get("/{matter_id}/access", response_model=list[AccessOut])
def list_access(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    rows = db.execute(select(MatterAccess, User).join(User, User.id == MatterAccess.user_id).where(MatterAccess.matter_id == m.id)).all()
    return [AccessOut(user_id=u.id, email=u.email, name=u.name, permission=a.permission, expires_at=a.expires_at) for a, u in rows]


@router.post("/{matter_id}/access", response_model=AccessOut, status_code=201)
def grant_access(matter_id: str, body: AccessIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    if matter_permission(db, ctx, m) != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a matter owner can share it")
    user = db.scalar(
        select(User).join(Membership, Membership.user_id == User.id)
        .where(User.email == body.email.lower(), Membership.tenant_id == ctx.tenant_id, Membership.status == "active")
    )
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No active member of your organization with that e-mail")
    a = db.scalar(select(MatterAccess).where(MatterAccess.matter_id == m.id, MatterAccess.user_id == user.id))
    if a is None:
        a = MatterAccess(tenant_id=ctx.tenant_id, matter_id=m.id, user_id=user.id)
        db.add(a)
    a.permission, a.expires_at, a.granted_by = body.permission, body.expires_at, ctx.user_id
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="matter.access.grant", resource_type="matter",
                 resource_id=m.id, detail={"user_id": user.id, "permission": body.permission})
    return AccessOut(user_id=user.id, email=user.email, name=user.name, permission=a.permission, expires_at=a.expires_at)


@router.delete("/{matter_id}/access/{user_id}", status_code=204)
def revoke_access(matter_id: str, user_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    if matter_permission(db, ctx, m) != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a matter owner can change sharing")
    a = db.scalar(select(MatterAccess).where(MatterAccess.matter_id == m.id, MatterAccess.user_id == user_id))
    if a:
        db.delete(a)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="matter.access.revoke", resource_type="matter",
                 resource_id=m.id, detail={"user_id": user_id})


# --- search & export ------------------------------------------------------------------


@router.get("/{matter_id}/search")
def search(matter_id: str, q: str = Query(min_length=2), k: int = Query(default=20, le=50),
           ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)  # authorize before retrieval
    hits = search_matter(db, ctx.tenant_id, m.id, q, k=k)
    return [{"score": h.score, "text": h.text, **h.meta} for h in hits]


@router.get("/{matter_id}/export")
def export_matter(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Portable export: originals + extracted pages + chronology + tasks + drafts as open formats.

    Quarantined and unscanned originals are left out; the manifest lists them with the reason.
    """
    m = load_matter(db, ctx, matter_id)
    if matter_permission(db, ctx, m) == "view" and not firm_policy(db, ctx.tenant_id)["viewers_can_export"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "View-only access does not include exporting the whole matter")
    buf = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024)  # noqa: SIM115 - large exports go to disk; closed below
    store = get_store()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("matter.json", json.dumps(MatterOut.model_validate(m).model_dump(mode="json"), indent=2))
        docs = db.scalars(select(Document).where(Document.matter_id == m.id, Document.tenant_id == ctx.tenant_id)).all()
        manifest = []
        withheld_count = 0
        for d in docs:
            withheld = withheld_reason(d)
            path = None if withheld else f"documents/{d.id}_{d.filename}"
            if path:
                zf.writestr(path, store.get(d.storage_key))
            else:
                withheld_count += 1
            pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == d.id).order_by(DocumentPage.page_number)).all()
            zf.writestr(f"extracted/{d.id}.json", json.dumps(
                [{"page": p.page_number, "method": p.extraction_method, "low_confidence": p.low_confidence, "text": p.text} for p in pages],
                ensure_ascii=False, indent=1))
            manifest.append({"id": d.id, "filename": d.filename, "sha256": d.sha256, "path": path, "withheld": withheld,
                             "doc_type": d.doc_type,
                             "uploaded": d.created_at.isoformat(), "parser_version": d.parser_version})
        zf.writestr("documents/manifest.json", json.dumps(manifest, indent=2))
        events = db.scalars(select(MatterEvent).where(MatterEvent.matter_id == m.id)).all()
        zf.writestr("chronology.json", json.dumps([
            {"date": e.event_date, "date_text": e.date_text, "description": e.description, "document_id": e.document_id,
             "page": e.page_number, "quote": e.source_quote, "origin": e.origin, "review_status": e.review_status} for e in events
        ], ensure_ascii=False, indent=1))
        tasks = db.scalars(select(Task).where(Task.matter_id == m.id)).all()
        zf.writestr("tasks.json", json.dumps([{"kind": t.kind, "title": t.title, "due": t.due_date, "status": t.status, "notes": t.notes} for t in tasks], indent=1))
        facts = db.scalars(select(Fact).where(Fact.matter_id == m.id)).all()
        links = db.scalars(select(EvidenceLink).where(EvidenceLink.matter_id == m.id)).all()
        findings = db.scalars(select(Finding).where(Finding.matter_id == m.id)).all()
        zf.writestr("evidence.json", json.dumps({
            "facts": [FactOut.model_validate(x).model_dump(mode="json") for x in facts],
            "links": [EvidenceLinkOut.model_validate(x).model_dump(mode="json") for x in links],
            "findings": [FindingOut.model_validate(x).model_dump(mode="json") for x in findings]}, ensure_ascii=False, indent=1))
        for dr in db.scalars(select(Draft).where(Draft.matter_id == m.id)).all():
            zf.writestr(f"drafts/{dr.id}.md", dr.content)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="matter.export", resource_type="matter", resource_id=m.id,
                 detail={"documents_withheld": withheld_count})
    buf.seek(0)

    def chunks():
        with buf:
            while part := buf.read(1024 * 1024):
                yield part

    return StreamingResponse(chunks(), media_type="application/zip",
                             headers={"Content-Disposition": content_disposition(f"{safe_filename(m.title, 'matter', 60)}.zip")})
