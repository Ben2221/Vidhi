"""A daily e-mail of hearings and deadlines, for people who ask for it.

Sent from 7 a.m. Indian time to confirmed addresses only. The minimal form names no client. Each
person's row is claimed before sending, so several workers never send the same message twice.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .clock import IST
from .config import get_settings
from .db import bind_tenant, system_session
from .deps import Ctx, accessible_matter_ids
from .mailer import Mail, deliver, get_mailer
from .models import Matter, Membership, Notification, Task, Tenant, User

log = logging.getLogger("vidhi.reminders")
SEND_FROM_HOUR = 7
DAYS_AHEAD = 7


def _items(db: Session, ctx: Ctx, until: str) -> list[tuple[Task, Matter]]:
    stmt = (select(Task, Matter).join(Matter, Matter.id == Task.matter_id)
            .where(Task.tenant_id == ctx.tenant_id, Matter.tenant_id == ctx.tenant_id, Matter.status == "active",
                   Task.status == "open", Task.review_status == "approved", Task.due_date.is_not(None), Task.due_date <= until))
    ids = accessible_matter_ids(db, ctx)
    if ids is not None:
        stmt = stmt.where(Task.matter_id.in_(ids))
    return [(t, m) for t, m in db.execute(stmt.order_by(Task.due_date, Matter.title)).all()]


def _line(t: Task, m: Matter, detail: str) -> str:
    day = date.fromisoformat(t.due_date).strftime("%a %d.%m.%Y")
    if detail == "full":
        return f"  {day}  {t.kind.capitalize()}: {t.title} | {m.title}" + (f" | {m.court}" if m.court else "")
    return f"  {day}  {t.kind.capitalize()}: {m.case_number or 'matter ' + m.id[:6]}"


def digest(db: Session, ctx: Ctx, detail: str, today: date) -> str | None:
    """The message text, or None when there is nothing to say."""
    iso = today.isoformat()
    items = _items(db, ctx, (today + timedelta(days=DAYS_AHEAD)).isoformat())
    parts = [("Overdue, or waiting for an outcome", [x for x in items if x[0].due_date < iso]),
             ("Today", [x for x in items if x[0].due_date == iso]),
             (f"Next {DAYS_AHEAD} days", [x for x in items if x[0].due_date > iso])]
    news = db.scalars(select(Notification).where(Notification.user_id == ctx.user_id, Notification.tenant_id == ctx.tenant_id, Notification.read_at.is_(None),
                                                 Notification.created_at > datetime.now(timezone.utc) - timedelta(days=1))
                      .order_by(Notification.created_at)).all()
    ids = accessible_matter_ids(db, ctx)
    news = [n for n in news if ids is None or n.matter_id in ids]
    if not items and not news:
        return None
    lines = []
    if news and detail == "full":
        lines += ["New from the court data source (check the court's own cause list):", *(f"  {n.matter_title}: {n.text}" for n in news), ""]
    elif news:
        lines += [f"{len(news)} new message(s) from the court data source. Open Vidhi to read them.", ""]
    for title, rows in parts:
        if rows:
            lines += [title + ":", *(_line(t, m, detail) for t, m in rows), ""]
    lines += [f"Open the diary: {get_settings().public_web_url.rstrip('/')}/board", "",
              "Vidhi lists what your firm has entered or approved. It does not replace the court's own cause list.",
              "Change or stop this message on your Account page."]
    return "\n".join(lines)


def send_due(now: datetime | None = None) -> int:
    now = (now or datetime.now(IST)).astimezone(IST)
    if get_mailer() is None or now.hour < SEND_FROM_HOUR:
        return 0
    today = now.date()
    db = system_session()
    try:
        due = db.execute(select(Membership.id, Membership.reminder_sent_on).join(User, User.id == Membership.user_id).where(
            Membership.reminders != "off", Membership.status == "active", User.is_active, User.email_verified_at.is_not(None),
            or_(Membership.reminder_sent_on.is_(None), Membership.reminder_sent_on < today.isoformat()))).all()
    finally:
        db.close()
    sent = 0
    for membership_id, previous in due:
        db = system_session()
        try:
            claimed = db.execute(update(Membership).where(Membership.id == membership_id, Membership.reminder_sent_on.is_not_distinct_from(previous))
                                 .values(reminder_sent_on=today.isoformat()))
            db.commit()
            if claimed.rowcount != 1:
                continue
            ms = db.get(Membership, membership_id)
            bind_tenant(db, ms.tenant_id)
            text = digest(db, Ctx(user=ms.user, tenant_id=ms.tenant_id, role=ms.role), ms.reminders, today)
            if text is None:
                continue
            firm = db.get(Tenant, ms.tenant_id).name if ms.reminders == "full" else "your firm"
            if deliver(Mail(ms.user.email, f"Court diary for {today.strftime('%d.%m.%Y')}", f"Diary of {firm}\n\n{text}\n")):
                sent += 1
            else:  # try again on the next round
                db.execute(update(Membership).where(Membership.id == membership_id).values(reminder_sent_on=previous))
                db.commit()
        finally:
            db.close()
    return sent
