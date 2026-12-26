"""Court orders, their directions, the court data source, and notifications."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import audit, courtwatch, job_handlers, jobs
from ..ai.dates import find_dates
from ..db import get_db
from ..deps import Ctx, accessible_matter_ids, get_ctx, load_matter, refuse_if_held, require_approver
from ..models import CourtOrder, CourtWatch, Document, DocumentPage, Matter, Notification, Task
from ..schemas import CourtOrderIn, CourtOrderOut, CourtOrderPatch, JobOut, NotificationOut, WatchIn, WatchOut

router = APIRouter(tags=["court"])


def _audit(db: Session, ctx: Ctx, action: str, order_id: str, **detail) -> None:
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=action, resource_type="court_order", resource_id=order_id, detail=detail)


def _check(db: Session, ctx: Ctx, m: Matter, document_id: str | None, hearing_id: str | None) -> None:
    if document_id and not db.scalar(select(Document.id).where(Document.id == document_id, Document.matter_id == m.id, Document.tenant_id == ctx.tenant_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    if hearing_id and not db.scalar(select(Task.id).where(Task.id == hearing_id, Task.matter_id == m.id, Task.tenant_id == ctx.tenant_id, Task.kind == "hearing")):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hearing not found")


def _hearing_on(db: Session, m: Matter, day: str | None) -> str | None:
    return db.scalar(select(Task.id).where(Task.matter_id == m.id, Task.kind == "hearing", Task.due_date == day, Task.review_status == "approved").limit(1)) if day else None


@router.get("/matters/{matter_id}/orders", response_model=list[CourtOrderOut])
def list_orders(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    rows = db.scalars(select(CourtOrder).where(CourtOrder.matter_id == m.id, CourtOrder.tenant_id == ctx.tenant_id)).all()
    return sorted(rows, key=lambda o: o.order_date or "", reverse=True)


@router.post("/matters/{matter_id}/orders", response_model=CourtOrderOut, status_code=201)
def add_order(matter_id: str, body: CourtOrderIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    _check(db, ctx, m, body.document_id, body.hearing_id)
    o = CourtOrder(tenant_id=ctx.tenant_id, matter_id=m.id, origin="manual", created_by=ctx.user_id, **body.model_dump())
    o.hearing_id = o.hearing_id or _hearing_on(db, m, o.order_date)
    db.add(o)
    db.flush()
    _audit(db, ctx, "order.create", o.id)
    db.refresh(o)
    return o


@router.post("/matters/{matter_id}/orders/find", response_model=list[CourtOrderOut])
def find_orders(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """List every document classified as an order or judgment. The date is the first one on its first page: check it."""
    m = load_matter(db, ctx, matter_id, write=True)
    listed = set(db.scalars(select(CourtOrder.document_id).where(CourtOrder.matter_id == m.id, CourtOrder.document_id.is_not(None))))
    out = []
    for d in db.scalars(select(Document).where(Document.matter_id == m.id, Document.tenant_id == ctx.tenant_id, Document.status == "ready",
                                               Document.doc_type == "judgment_or_order").order_by(Document.created_at)):
        if d.id in listed:
            continue
        first = db.scalar(select(DocumentPage.text).where(DocumentPage.document_id == d.id).order_by(DocumentPage.page_number).limit(1)) or ""
        day = next((h.iso for h in find_dates(first) if h.iso), None)
        o = CourtOrder(tenant_id=ctx.tenant_id, matter_id=m.id, document_id=d.id, title=d.filename[:300], order_date=day, hearing_id=_hearing_on(db, m, day),
                       origin="document", date_confirmed=False, created_by=ctx.user_id)
        db.add(o)
        out.append(o)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="order.find", resource_type="matter", resource_id=m.id, detail={"added": len(out)})
    for o in out:
        db.refresh(o)
    return out


def _order(db: Session, ctx: Ctx, matter_id: str, order_id: str) -> tuple[Matter, CourtOrder]:
    m = load_matter(db, ctx, matter_id, write=True)
    o = db.scalar(select(CourtOrder).where(CourtOrder.id == order_id, CourtOrder.matter_id == m.id, CourtOrder.tenant_id == ctx.tenant_id))
    if o is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    return m, o


@router.patch("/matters/{matter_id}/orders/{order_id}", response_model=CourtOrderOut)
def change_order(matter_id: str, order_id: str, body: CourtOrderPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m, o = _order(db, ctx, matter_id, order_id)
    changes = body.model_dump(exclude_unset=True)
    _check(db, ctx, m, changes.get("document_id"), changes.get("hearing_id"))
    for k, v in changes.items():
        setattr(o, k, v)
    if "order_date" in changes:
        o.date_confirmed = True
        o.hearing_id = o.hearing_id or _hearing_on(db, m, o.order_date)
    _audit(db, ctx, "order.update", o.id, fields=sorted(changes))
    db.refresh(o)
    return o


@router.delete("/matters/{matter_id}/orders/{order_id}", status_code=204)
def delete_order(matter_id: str, order_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Removes the entry, not the document, and not the tasks a lawyer approved."""
    m, o = _order(db, ctx, matter_id, order_id)
    refuse_if_held(m)
    for t in db.scalars(select(Task).where(Task.order_id == o.id, Task.review_status == "suggested")):
        db.delete(t)
    db.delete(o)
    _audit(db, ctx, "order.delete", order_id)


@router.post("/matters/{matter_id}/orders/{order_id}/directions")
def read_directions(matter_id: str, order_id: str, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m, o = _order(db, ctx, matter_id, order_id)
    if not background:
        return job_handlers.directions(db, ctx, m.id, {"order_id": o.id})
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, "directions", {"order_id": o.id}, m.id))


# --- court data source ---------------------------------------------------------------------------------------------------------


def _watch_view(m: Matter, w: CourtWatch | None) -> WatchOut:
    source = courtwatch.get_source()
    return WatchOut(available=source is not None, source=source.name if source else None, enabled=bool(w and w.enabled), ready=courtwatch.ready(m, source),
                    by_cnr=bool(source and source.by_cnr),
                    **({k: getattr(w, k) for k in ("last_tried_at", "last_ok_at", "last_error", "found", "as_of", "listing")} if w else {}))


def _watch(db: Session, m: Matter) -> CourtWatch | None:
    return db.scalar(select(CourtWatch).where(CourtWatch.matter_id == m.id, CourtWatch.tenant_id == m.tenant_id))


@router.get("/matters/{matter_id}/court-watch", response_model=WatchOut)
def watch_status(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    return _watch_view(m, _watch(db, m))


@router.put("/matters/{matter_id}/court-watch", response_model=WatchOut)
def set_watch(matter_id: str, body: WatchIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    require_approver(ctx, "switch checking of the court source on or off")
    w = _watch(db, m) or CourtWatch(tenant_id=ctx.tenant_id, matter_id=m.id, listing={})
    w.enabled = body.enabled
    db.add(w)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="courtwatch.set", resource_type="matter", resource_id=m.id, detail={"enabled": body.enabled})
    return _watch_view(m, w)


@router.post("/matters/{matter_id}/court-watch/check", response_model=WatchOut)
def check_now(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    source, w = courtwatch.get_source(), _watch(db, m)
    if source is None or w is None or not w.enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "No court source is set up for this matter")
    courtwatch.check(db, m, w, source)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="courtwatch.check", resource_type="matter", resource_id=m.id,
                 detail={"ok": w.last_error is None})
    return _watch_view(m, w)


# --- notifications ---------------------------------------------------------------------------------------------------------------


def _mine(db: Session, ctx: Ctx):
    where = [Notification.user_id == ctx.user_id, Notification.tenant_id == ctx.tenant_id]
    ids = accessible_matter_ids(db, ctx)  # access may have ended since
    return [*where, Notification.matter_id.in_(ids)] if ids is not None else where


@router.get("/notifications", response_model=list[NotificationOut])
def notifications(unread: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(Notification).where(*_mine(db, ctx))
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    return db.scalars(stmt.order_by(Notification.created_at.desc()).limit(200)).all()


@router.post("/notifications/read", status_code=204)
def mark_read(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    db.execute(update(Notification).where(Notification.user_id == ctx.user_id, Notification.tenant_id == ctx.tenant_id, Notification.read_at.is_(None))
               .values(read_at=datetime.now(timezone.utc)))
    db.commit()
