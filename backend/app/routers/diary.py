"""Court diary: hearing outcomes, next dates from orders, deadline calculator, cross-matter board, calendar feed."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..deps import Ctx, accessible_matter_ids, get_ctx, load_matter
from ..diary import DISCLAIMER, RULES, compute, scan_hearings, to_ics
from ..models import Document, DocumentPage, Matter, MatterEvent, Task
from ..schemas import DeadlineIn, HearingOutcomeIn, TaskOut

router = APIRouter(tags=["diary"])


def _today(on: str | None) -> date:
    if on:
        try:
            return date.fromisoformat(on)
        except ValueError:
            raise HTTPException(422, "on must be YYYY-MM-DD")
    return date.today()


def _task(db: Session, matter: Matter, task_id: str) -> Task:
    t = db.scalar(select(Task).where(Task.id == task_id, Task.matter_id == matter.id, Task.tenant_id == matter.tenant_id))
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return t


# --- hearings ----------------------------------------------------------------------------


@router.post("/matters/{matter_id}/tasks/{task_id}/outcome", response_model=list[TaskOut])
def record_outcome(matter_id: str, task_id: str, body: HearingOutcomeIn, ctx: Ctx = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    """Close a hearing with what happened, add it to the chronology, and diary the next date."""
    m = load_matter(db, ctx, matter_id, write=True)
    t = _task(db, m, task_id)
    if t.kind != "hearing":
        raise HTTPException(422, "Only hearings have outcomes")
    if t.review_status != "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, "Approve this hearing date before recording an outcome")
    if body.next_date and t.due_date and body.next_date <= t.due_date:
        raise HTTPException(422, "The next date must be after this hearing")
    t.status, t.outcome, t.completed_at = "done", body.outcome.strip(), datetime.now(timezone.utc)
    if t.due_date:
        db.add(MatterEvent(
            tenant_id=ctx.tenant_id, matter_id=m.id, event_date=t.due_date,
            date_text=date.fromisoformat(t.due_date).strftime("%d.%m.%Y"),
            description=f"Hearing ({t.title}): {t.outcome}" + (f" Next date {body.next_date}." if body.next_date else ""),
            origin="manual", review_status="approved", reviewed_by=ctx.user_id,
        ))
    out = [t]
    if body.next_date:
        nxt = Task(tenant_id=ctx.tenant_id, matter_id=m.id, kind="hearing", created_by=ctx.user_id,
                   title=(body.next_purpose or "").strip() or "Hearing", due_date=body.next_date, owner_id=t.owner_id)
        db.add(nxt)
        out.append(nxt)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="hearing.outcome", resource_type="task",
                 resource_id=t.id, detail={"matter_id": m.id, "next_task_id": out[-1].id if body.next_date else None})
    return out


@router.post("/matters/{matter_id}/hearings/scan", response_model=list[TaskOut])
def scan_orders(matter_id: str, include_past: bool = False, on: str | None = None, ctx: Ctx = Depends(get_ctx),
                db: Session = Depends(get_db)):
    """Find dates that orders fix for the next hearing. Each becomes a suggested hearing for a lawyer to confirm."""
    m = load_matter(db, ctx, matter_id, write=True)
    today = _today(on).isoformat()
    known = {t.due_date for t in db.scalars(select(Task).where(Task.matter_id == m.id, Task.kind == "hearing"))}
    docs = db.scalars(select(Document).where(Document.matter_id == m.id, Document.tenant_id == ctx.tenant_id,
                                             Document.status == "ready")).all()
    created: list[Task] = []
    for d in sorted(docs, key=lambda d: d.created_at):
        pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == d.id)
                           .order_by(DocumentPage.page_number)).all()
        for p in pages:
            for h in scan_hearings(p.text):
                if h.date_iso in known or (not include_past and h.date_iso < today):
                    continue
                known.add(h.date_iso)
                t = Task(tenant_id=ctx.tenant_id, matter_id=m.id, kind="hearing", created_by=ctx.user_id,
                         title=h.purpose.capitalize() if h.purpose else "Hearing", due_date=h.date_iso,
                         origin="order_scan", review_status="suggested", document_id=d.id, page_number=p.page_number,
                         source_quote=h.quote)
                db.add(t)
                created.append(t)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="hearing.scan", resource_type="matter",
                 resource_id=m.id, detail={"suggested": len(created)})
    return created


# --- deadlines ---------------------------------------------------------------------------


@router.get("/limitation-rules")
def limitation_rules(ctx: Ctx = Depends(get_ctx)):
    return {
        "disclaimer": DISCLAIMER,
        "rules": [{"key": r.key, "label": r.label, "authority": r.authority, "trigger": r.trigger,
                   "limitation_act": r.limitation_act, "note": r.note or r.outer_note or None} for r in RULES],
    }


@router.post("/matters/{matter_id}/deadlines")
def deadline(matter_id: str, body: DeadlineIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Work out a deadline. With create=true it is also diaried (the lawyer asked for it, so it starts approved)."""
    m = load_matter(db, ctx, matter_id, write=body.create)
    try:
        c = compute(body.rule, date.fromisoformat(body.trigger_date), body.excluded_days)
    except KeyError:
        raise HTTPException(422, f"Unknown rule {body.rule!r}")
    result = c.as_dict()
    if body.create:
        t = Task(tenant_id=ctx.tenant_id, matter_id=m.id, kind="deadline", created_by=ctx.user_id,
                 title=(body.title or "").strip() or c.rule.label, due_date=c.due_date.isoformat(),
                 origin="calculator", review_status="approved", basis=c.basis())
        db.add(t)
        db.flush()
        audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="deadline.create", resource_type="task",
                     resource_id=t.id, detail={"matter_id": m.id, "rule": c.rule.key})
        result["task"] = TaskOut.model_validate(t).model_dump(mode="json")
    return result


# --- across matters ----------------------------------------------------------------------


def _open_items(db: Session, ctx: Ctx, until: str | None = None):
    stmt = (select(Task, Matter).join(Matter, Matter.id == Task.matter_id)
            .where(Task.tenant_id == ctx.tenant_id, Matter.tenant_id == ctx.tenant_id, Matter.status != "archived",
                   Task.status == "open", Task.review_status != "rejected"))
    ids = accessible_matter_ids(db, ctx)
    if ids is not None:
        stmt = stmt.where(Task.matter_id.in_(ids))
    if until:
        stmt = stmt.where(Task.due_date.is_not(None), Task.due_date <= until)
    return db.execute(stmt).all()


def _item(t: Task, m: Matter) -> dict:
    return {**TaskOut.model_validate(t).model_dump(mode="json"), "matter_title": m.title,
            "case_number": m.case_number, "court": m.court}


@router.get("/board")
def board(days: int = Query(default=14, ge=1, le=120), on: str | None = None, ctx: Ctx = Depends(get_ctx),
          db: Session = Depends(get_db)):
    """The day's work across every matter the user can open."""
    today = _today(on)
    t_iso, horizon = today.isoformat(), (today + timedelta(days=days)).isoformat()
    groups: dict[str, list[dict]] = {"awaiting_outcome": [], "overdue": [], "due_today": [], "upcoming": [], "to_review": []}
    for t, m in _open_items(db, ctx):
        it = _item(t, m)
        if t.review_status == "suggested":
            groups["to_review"].append(it)
        elif not t.due_date or t.due_date > horizon:
            continue
        elif t.due_date == t_iso:
            groups["due_today"].append(it)
        elif t.due_date > t_iso:
            groups["upcoming"].append(it)
        elif t.kind == "hearing":
            groups["awaiting_outcome"].append(it)  # the date has passed; what happened, and what is the next date?
        else:
            groups["overdue"].append(it)
    for g in groups.values():
        g.sort(key=lambda x: (x["due_date"] or "9999", x["kind"] != "deadline", x["matter_title"]))
    return {"today": t_iso, "horizon": horizon, **groups}


@router.get("/calendar.ics")
def calendar_feed(days: int = Query(default=180, ge=1, le=730), ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    until = (date.today() + timedelta(days=days)).isoformat()
    items = []
    for t, m in _open_items(db, ctx, until=until):
        if t.review_status != "approved":
            continue
        ref = " ".join(x for x in (m.case_number, m.court) if x)
        items.append({"uid": t.id, "date": t.due_date,
                      "summary": f"{t.kind.capitalize()}: {t.title} | {m.title}",
                      "description": "\n".join(x for x in (ref, t.notes, t.basis) if x)})
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="calendar.export", resource_type="calendar",
                 detail={"items": len(items)})
    return Response(to_ics(items), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="vidhi-diary.ics"'})
