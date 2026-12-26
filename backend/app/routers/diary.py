"""Court diary: hearing outcomes, next dates from orders, deadline calculator, cross-matter board, calendar feed."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..clock import today as today_in_india
from ..db import bind_tenant, get_db
from ..config import get_settings
from ..deps import Ctx, accessible_matter_ids, get_ctx, load_matter, require_tenant_admin
from ..diary import DISCLAIMER, RULES, compute, scan_hearings, to_ics
from ..mailer import get_mailer
from ..models import CourtHoliday, CourtOrder, Document, DocumentPage, Matter, Membership, MatterEvent, Task
from ..schemas import CalendarFeedIn, DeadlineIn, HearingOutcomeIn, HolidayImportIn, HolidayIn, HolidayOut, RemindersIn, TaskOut

router = APIRouter(tags=["diary"])


def _today(on: str | None) -> date:
    if on:
        try:
            return date.fromisoformat(on)
        except ValueError:
            raise HTTPException(422, "on must be YYYY-MM-DD")
    return today_in_india()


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
            origin="manual", review_status="approved" if ctx.can_approve else "suggested",
            reviewed_by=ctx.user_id if ctx.can_approve else None,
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
    orders = {o.document_id: o.id for o in db.scalars(select(CourtOrder).where(CourtOrder.matter_id == m.id, CourtOrder.document_id.is_not(None)))}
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
                         origin="order_scan", review_status="suggested", document_id=d.id, page_number=p.page_number, order_id=orders.get(d.id),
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
                   "limitation_act": r.limitation_act, "note": r.note or r.caution or r.outer_note or None} for r in RULES],
    }


class Holidays:
    """The chambers' court holiday list, plus Sundays."""

    def __init__(self, db: Session, tenant_id: str):
        self.by_date: dict[str, list[tuple[str, str]]] = {}
        self.courts: set[str] = set()
        for h in db.scalars(select(CourtHoliday).where(CourtHoliday.tenant_id == tenant_id)):
            court = _norm(h.court)
            self.by_date.setdefault(h.holiday_date, []).append((court, h.description))
            self.courts.add(court)

    def known_for(self, court: str | None) -> bool:
        return "" in self.courts or _norm(court) in self.courts

    def closed_fn(self, court: str | None) -> Callable[[date], str | None]:
        c = _norm(court)

        def closed(d: date) -> str | None:
            for hc, desc in self.by_date.get(d.isoformat(), ()):
                if hc in ("", c):
                    return desc
            return "Sunday" if d.weekday() == 6 else None

        return closed


def _norm(court: str | None) -> str:
    return " ".join((court or "").lower().split())


@router.post("/matters/{matter_id}/deadlines")
def deadline(matter_id: str, body: DeadlineIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Work out a deadline. With create=true it is also diaried (the lawyer asked for it, so it starts approved)."""
    m = load_matter(db, ctx, matter_id, write=body.create)
    hol = Holidays(db, ctx.tenant_id)
    try:
        c = compute(body.rule, date.fromisoformat(body.trigger_date), body.excluded_days,
                    closed=hol.closed_fn(m.court), holidays_known=hol.known_for(m.court))
    except KeyError:
        raise HTTPException(422, f"Unknown rule {body.rule!r}")
    except ValueError as e:
        raise HTTPException(422, str(e))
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


# --- court holidays ----------------------------------------------------------------------

_DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y")


def _parse_date(text: str) -> str | None:
    for f in _DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), f).date().isoformat()
        except ValueError:
            continue
    return None


@router.get("/court-holidays", response_model=list[HolidayOut])
def list_holidays(year: int | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(CourtHoliday).where(CourtHoliday.tenant_id == ctx.tenant_id)
    if year:
        stmt = stmt.where(CourtHoliday.holiday_date.like(f"{year:04d}-%"))
    return db.scalars(stmt.order_by(CourtHoliday.holiday_date, CourtHoliday.court)).all()


def _add_holiday(db: Session, ctx: Ctx, d: str, description: str, court: str) -> CourtHoliday | None:
    court = court.strip()
    exists = db.scalar(select(CourtHoliday).where(CourtHoliday.tenant_id == ctx.tenant_id, CourtHoliday.court == court,
                                                  CourtHoliday.holiday_date == d))
    if exists:
        return None
    h = CourtHoliday(tenant_id=ctx.tenant_id, court=court, holiday_date=d, description=description.strip()[:200],
                     created_by=ctx.user_id)
    db.add(h)
    db.flush()
    return h


@router.post("/court-holidays", response_model=HolidayOut, status_code=201)
def add_holiday(body: HolidayIn, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    h = _add_holiday(db, ctx, body.holiday_date, body.description, body.court)
    if h is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "That holiday is already on the list")
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="holiday.create", resource_type="court_holiday",
                 resource_id=h.id)
    return h


@router.post("/court-holidays/import")
def import_holidays(body: HolidayImportIn, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    """Lines of `date, description[, court]`. Dates as YYYY-MM-DD or DD.MM.YYYY. A header line is skipped."""
    added, skipped, errors = 0, 0, []
    for n, raw in enumerate(body.csv.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip().strip('"') for p in line.split(",")]
        d = _parse_date(parts[0])
        if d is None:
            if n == 1:
                continue  # header
            errors.append({"line": n, "error": f"Unreadable date {parts[0]!r}"})
            continue
        if len(parts) < 2 or not parts[1]:
            errors.append({"line": n, "error": "Missing description"})
            continue
        court = parts[2] if len(parts) > 2 and parts[2] else body.court
        if _add_holiday(db, ctx, d, parts[1], court):
            added += 1
        else:
            skipped += 1
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="holiday.import", resource_type="court_holiday",
                 detail={"added": added, "skipped": skipped, "errors": len(errors)})
    return {"added": added, "skipped_duplicates": skipped, "errors": errors[:50]}


@router.delete("/court-holidays/{holiday_id}", status_code=204)
def delete_holiday(holiday_id: str, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    h = db.scalar(select(CourtHoliday).where(CourtHoliday.id == holiday_id, CourtHoliday.tenant_id == ctx.tenant_id))
    if h is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Holiday not found")
    db.delete(h)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="holiday.delete",
                 resource_type="court_holiday", resource_id=holiday_id)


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


def _item(t: Task, m: Matter, hol: Holidays) -> dict:
    closed = hol.closed_fn(m.court)(date.fromisoformat(t.due_date)) if t.due_date else None
    return {**TaskOut.model_validate(t).model_dump(mode="json"), "matter_title": m.title,
            "case_number": m.case_number, "court": m.court, "closed_note": closed}


@router.get("/board")
def board(days: int = Query(default=14, ge=1, le=120), on: str | None = None, ctx: Ctx = Depends(get_ctx),
          db: Session = Depends(get_db)):
    """The day's work across every matter the user can open."""
    today = _today(on)
    t_iso, horizon = today.isoformat(), (today + timedelta(days=days)).isoformat()
    hol = Holidays(db, ctx.tenant_id)
    groups: dict[str, list[dict]] = {"awaiting_outcome": [], "overdue": [], "due_today": [], "upcoming": [], "to_review": []}
    for t, m in _open_items(db, ctx):
        it = _item(t, m, hol)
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


# --- calendar ----------------------------------------------------------------------------


def _calendar_items(db: Session, ctx: Ctx, days: int, detail: str) -> list[dict]:
    until = (today_in_india() + timedelta(days=days)).isoformat()
    items = []
    for t, m in _open_items(db, ctx, until=until):
        if t.review_status != "approved":
            continue
        ref = " ".join(x for x in (m.case_number, m.court) if x)
        if detail == "full":
            summary = f"{t.kind.capitalize()}: {t.title} | {m.title}"
            description = "\n".join(x for x in (ref, t.notes, t.basis) if x)
        else:
            # Calendar providers store what they fetch: keep client names and notes out of the feed.
            summary = f"{t.kind.capitalize()}: {m.case_number or 'matter ' + m.id[:6]}"
            description = "Open Vidhi for details."
        items.append({"uid": t.id, "date": t.due_date, "summary": summary, "description": description})
    return items


def _ics_response(items: list[dict], attachment: bool) -> Response:
    headers = {"Cache-Control": "private, no-store"}
    if attachment:
        headers["Content-Disposition"] = 'attachment; filename="vidhi-diary.ics"'
    return Response(to_ics(items), media_type="text/calendar; charset=utf-8", headers=headers)


@router.get("/calendar.ics")
def calendar_download(days: int = Query(default=180, ge=1, le=730), ctx: Ctx = Depends(get_ctx),
                      db: Session = Depends(get_db)):
    items = _calendar_items(db, ctx, days, "full")
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="calendar.export", resource_type="calendar",
                 detail={"items": len(items)})
    return _ics_response(items, attachment=True)


def _membership(db: Session, ctx: Ctx) -> Membership:
    return db.scalar(select(Membership).where(Membership.tenant_id == ctx.tenant_id, Membership.user_id == ctx.user_id))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@router.get("/calendar/feed")
def feed_status(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ms = _membership(db, ctx)
    return {"active": bool(ms.calendar_token_hash), "detail": ms.calendar_detail,
            "created_at": ms.calendar_token_created_at}


@router.post("/calendar/feed", status_code=201)
def create_feed(body: CalendarFeedIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Issue a private subscription link. It is shown once; issuing a new one revokes the old one."""
    token = secrets.token_urlsafe(32)
    ms = _membership(db, ctx)
    ms.calendar_token_hash, ms.calendar_detail = _hash(token), body.detail
    ms.calendar_token_created_at = datetime.now(timezone.utc)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="calendar.feed.create", resource_type="calendar",
                 detail={"detail": body.detail})
    return {"url": f"{get_settings().public_api_url.rstrip('/')}/calendar/feed/{token}.ics", "detail": body.detail,
            "created_at": ms.calendar_token_created_at}


@router.delete("/calendar/feed", status_code=204)
def revoke_feed(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ms = _membership(db, ctx)
    ms.calendar_token_hash = ms.calendar_token_created_at = None
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="calendar.feed.revoke", resource_type="calendar")


@router.get("/reminders")
def get_reminders(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return {"detail": _membership(db, ctx).reminders, "available": get_mailer() is not None and ctx.user.email_verified_at is not None}


@router.put("/reminders")
def set_reminders(body: RemindersIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """The daily e-mail of hearings and deadlines. Needs a confirmed address."""
    if body.detail != "off" and (get_mailer() is None or ctx.user.email_verified_at is None):
        raise HTTPException(status.HTTP_409_CONFLICT, "Reminders need outgoing e-mail on this server and a confirmed address")
    _membership(db, ctx).reminders = body.detail
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="reminders.set", resource_type="user",
                 resource_id=ctx.user_id, detail={"detail": body.detail})
    return {"detail": body.detail, "available": True}


@router.get("/calendar/feed/{token}.ics")
def calendar_subscription(token: str, db: Session = Depends(get_db)):
    """Fetched by calendar apps, which cannot send a login token: the secret in the URL is the credential."""
    not_found = HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if len(token) > 100:
        raise not_found
    ms = db.scalar(select(Membership).where(Membership.calendar_token_hash == _hash(token)))
    if ms is None or ms.status != "active" or not ms.user.is_active:
        raise not_found
    bind_tenant(db, ms.tenant_id)
    ctx = Ctx(user=ms.user, tenant_id=ms.tenant_id, role=ms.role)
    items = _calendar_items(db, ctx, 365, ms.calendar_detail)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="calendar.feed.fetch", resource_type="calendar",
                 detail={"items": len(items)})
    return _ics_response(items, attachment=False)
