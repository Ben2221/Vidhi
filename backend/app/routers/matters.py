from __future__ import annotations

import json
import tempfile
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Ctx, accessible_matter_ids, can_open, firm_policy, get_ctx, load_matter, matter_permission, refuse_if_held
from ..downloads import content_disposition, safe_filename, withheld_reason
from ..models import AuditEvent, Client, CourtOrder, CourtWatch, Document, DocumentPage, Draft, EvidenceLink, Fact, Finding, Matter, MatterAccess, MatterEvent, MatterNote, Membership, Party, Plan, Task, User, utcnow
from ..retention import delete_files
from ..retrieval import search_matter
from ..schemas import AccessIn, AccessOut, CourtOrderOut, EvidenceLinkOut, FactOut, FindingOut, MatterIn, MatterOut, MatterPatch, NoteIn, NoteOut, PartyIn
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
    client_id: str | None = None,
    lead_id: str | None = None,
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
        stmt = stmt.where(or_(Matter.title.ilike(like), Matter.case_number.ilike(like), Matter.cnr.ilike(like), Matter.court.ilike(like),
                              Matter.practice_area.ilike(like), Matter.id.in_(select(Party.matter_id).where(Party.name.ilike(like)))))
    if client_id:
        stmt = stmt.where(Matter.id.in_(select(Party.matter_id).where(Party.client_id == client_id)))
    if lead_id:
        stmt = stmt.where(Matter.lead_id == lead_id)
    return _out_all(db, ctx, list(db.scalars(stmt.order_by(Matter.updated_at.desc())).all()))


def _parties(db: Session, ctx: Ctx, given: list[PartyIn]) -> list[Party]:
    wanted = {p.client_id for p in given if p.client_id}
    if wanted - set(db.scalars(select(Client.id).where(Client.id.in_(wanted), Client.tenant_id == ctx.tenant_id))):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Client not found")
    return [Party(tenant_id=ctx.tenant_id, seq=i, **p.model_dump()) for i, p in enumerate(given)]


@router.post("", response_model=MatterOut, status_code=201)
def create_matter(body: MatterIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if ctx.role == "reviewer":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Reviewers cannot create matters")
    m = Matter(tenant_id=ctx.tenant_id, created_by=ctx.user_id, lead_id=ctx.user_id, **body.model_dump(exclude={"parties"}))
    m.parties = _parties(db, ctx, body.parties)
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
    if changes.get("lead_id") and not can_open(db, ctx.tenant_id, changes["lead_id"], m):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That person cannot open this matter. Share it with them first.")
    if "parties" in changes:
        changes["parties"] = _parties(db, ctx, body.parties or [])
    if "status" in changes and (changes["status"] == "active") != (m.status == "active"):
        m.closed_at = None if changes["status"] == "active" else utcnow()
    if any(k in changes and changes[k] != getattr(m, k) for k in ("court", "case_number", "cnr")):
        # What the court source said was about another case.
        db.execute(update(CourtWatch).where(CourtWatch.matter_id == m.id).values(listing={}, found=None, as_of=None, last_tried_at=None, last_ok_at=None, last_error=None))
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
    refuse_if_held(m)
    keys = db.scalars(select(Document.storage_key).where(Document.matter_id == m.id)).all()
    db.delete(m)
    db.commit()
    delete_files(db, set(keys))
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
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That person has no access to this matter")
    db.delete(a)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="matter.access.revoke", resource_type="matter",
                 resource_id=m.id, detail={"user_id": user_id})


# --- notes and activity ------------------------------------------------------------------


@router.get("/{matter_id}/notes", response_model=list[NoteOut])
def list_notes(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    return db.scalars(select(MatterNote).where(MatterNote.matter_id == m.id, MatterNote.tenant_id == ctx.tenant_id).order_by(MatterNote.created_at.desc())).all()


@router.post("/{matter_id}/notes", response_model=NoteOut, status_code=201)
def add_note(matter_id: str, body: NoteIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    n = MatterNote(tenant_id=ctx.tenant_id, matter_id=m.id, author_id=ctx.user_id, text=body.text)
    db.add(n)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="note.create", resource_type="note", resource_id=n.id)
    db.refresh(n)
    return n


def _note(db: Session, ctx: Ctx, matter_id: str, note_id: str) -> MatterNote:
    m = load_matter(db, ctx, matter_id, write=True)
    n = db.scalar(select(MatterNote).where(MatterNote.id == note_id, MatterNote.matter_id == m.id, MatterNote.tenant_id == ctx.tenant_id))
    if n is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Note not found")
    if n.author_id != ctx.user_id and matter_permission(db, ctx, m) != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only its author or a matter owner can change a note")
    return n


@router.patch("/{matter_id}/notes/{note_id}", response_model=NoteOut)
def change_note(matter_id: str, note_id: str, body: NoteIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    n = _note(db, ctx, matter_id, note_id)
    n.text = body.text
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="note.update", resource_type="note", resource_id=n.id)
    return n


@router.delete("/{matter_id}/notes/{note_id}", status_code=204)
def delete_note(matter_id: str, note_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    n = _note(db, ctx, matter_id, note_id)
    refuse_if_held(load_matter(db, ctx, matter_id))
    db.delete(n)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="note.delete", resource_type="note", resource_id=note_id)


@router.get("/{matter_id}/activity")
def activity(matter_id: str, limit: int = Query(default=100, ge=1, le=500), ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Who did what in this matter, from the audit log. Details stay in the log itself, which only admins see."""
    m = load_matter(db, ctx, matter_id)
    rows = db.execute(select(AuditEvent, User.name).outerjoin(User, User.id == AuditEvent.actor_id).where(
        AuditEvent.matter_id == m.id, AuditEvent.tenant_id == ctx.tenant_id, AuditEvent.outcome == "success", AuditEvent.action.not_like("%.view"))
        .order_by(AuditEvent.created_at.desc()).limit(limit)).all()
    return [{"id": e.id, "action": e.action, "who": name, "at": e.created_at} for e, name in rows]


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
        orders = db.scalars(select(CourtOrder).where(CourtOrder.matter_id == m.id)).all()
        zf.writestr("orders.json", json.dumps([CourtOrderOut.model_validate(x).model_dump(mode="json") for x in orders], ensure_ascii=False, indent=1))
        plans = db.scalars(select(Plan).where(Plan.matter_id == m.id).order_by(Plan.created_at)).all()
        zf.writestr("plans.json", json.dumps([
            {"request": p.request, "status": p.status, "created_at": p.created_at.isoformat(),
             "steps": [{"kind": s.kind, "params": s.params, "status": s.status, "result": s.result, "decided_by": s.decided_by, "note": s.note,
                        "finished_at": s.finished_at.isoformat() if s.finished_at else None} for s in p.steps]} for p in plans], ensure_ascii=False, indent=1))
        notes = db.scalars(select(MatterNote).where(MatterNote.matter_id == m.id).order_by(MatterNote.created_at)).all()
        zf.writestr("notes.json", json.dumps([NoteOut.model_validate(x).model_dump(mode="json") for x in notes], ensure_ascii=False, indent=1))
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
