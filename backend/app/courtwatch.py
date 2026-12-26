"""Compares the diary with a court data source, if the operator has one it is permitted to use.

None is configured by default, and Vidhi does not collect data from court websites. The adapter here reads a JSON file that
the operator obtains lawfully, for example from a licensed provider; ecourtsindia.py reads a paid API. Whatever a source says is a suggestion with the
source's name and time beside it, never a confirmed date, and a source that fails or falls silent is shown as such.

    {"generated_at": "2026-12-26T06:00:00+05:30",
     "cases": [{"court": "...", "case_number": "...", "next_date": "2027-01-14", "purpose": "Arguments", "status": "Pending",
                "orders": [{"date": "2026-12-20", "title": "Interim order"}]}]}
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from . import audit
from .clock import IST, today
from .config import get_settings
from .db import system_session
from .models import CourtOrder, CourtWatch, Matter, MatterAccess, Notification, Task

log = logging.getLogger("vidhi.courtwatch")


class SourceProblem(Exception):
    """The source could not be read, or its data is too old. The message is shown to the user."""


@dataclass
class Listing:
    as_of: datetime  # when the source produced this
    next_date: str | None = None
    purpose: str | None = None
    status: str | None = None
    orders: list[dict[str, str]] = field(default_factory=list)
    warning: str | None = None  # why this may be out of date


class CourtSource(Protocol):
    name: str
    by_cnr: bool  # whether cases are found by CNR, or by court and case number

    def find(self, court: str | None, case_number: str | None, cnr: str | None) -> Listing | None: ...


def _key(text: str | None) -> str:
    return re.sub(r"[\W_]+", "", (text or "").lower())


def _iso(value: Any) -> str | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


class FileSource:
    by_cnr = False

    def __init__(self, name: str, path: Path, max_age_hours: int):
        self.name, self.path, self.max_age = name, path, timedelta(hours=max_age_hours)

    def find(self, court: str | None, case_number: str | None, cnr: str | None = None) -> Listing | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            as_of = datetime.fromisoformat(data["generated_at"])
            if as_of.tzinfo is None:
                raise ValueError("generated_at has no time zone")
            cases = [c for c in data["cases"] if _key(c["case_number"]) == _key(case_number) and _key(c["court"]) == _key(court)]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("court source %s cannot be read: %s", self.name, type(exc).__name__)
            raise SourceProblem(f"{self.name} could not be read.") from exc
        if datetime.now(timezone.utc) - as_of > self.max_age:
            raise SourceProblem(f"The data from {self.name} is too old (from {as_of.astimezone(IST):%d.%m.%Y %H:%M}).")
        if len(cases) > 1:
            raise SourceProblem(f"{self.name} lists this case number more than once.")
        if not cases:
            return None
        c = cases[0]
        return Listing(as_of, _iso(c.get("next_date")), c.get("purpose"), c.get("status"),
                       [{"date": _iso(o.get("date")) or "", "title": str(o.get("title") or "Order")[:300]} for o in c.get("orders") or []])


_override: CourtSource | None = None


def set_source(source: CourtSource | None) -> None:
    global _override
    _override = source


def get_source() -> CourtSource | None:
    s = get_settings()
    if _override is not None or s.court_source == "off":
        return _override
    if s.court_source == "ecourtsindia":
        from .ecourtsindia import EcourtsIndiaSource

        return EcourtsIndiaSource(s.ecourtsindia_api_key, s.court_source_name, s.court_source_max_age_hours)
    return FileSource(s.court_source_name, Path(s.court_source_path), s.court_source_max_age_hours)


# --- comparing ------------------------------------------------------------------------------------------------------------


def notify(db: Session, m: Matter, kind: str, text: str) -> None:
    """Tell the person responsible and everyone who may edit the matter."""
    now = datetime.now(timezone.utc)
    people = set(db.scalars(select(MatterAccess.user_id).where(MatterAccess.matter_id == m.id, MatterAccess.permission != "view",
                                                               or_(MatterAccess.expires_at.is_(None), MatterAccess.expires_at > now))))
    for user_id in people | ({m.lead_id} if m.lead_id else set()):
        db.add(Notification(tenant_id=m.tenant_id, user_id=user_id, matter_id=m.id, kind=kind, text=text))


def ready(m: Matter, source: CourtSource | None) -> bool:
    """Whether the matter holds what this source needs to find the case."""
    return bool(m.cnr) if source and source.by_cnr else bool(m.court and m.case_number)


def check(db: Session, m: Matter, watch: CourtWatch, source: CourtSource) -> None:
    now = datetime.now(timezone.utc)
    watch.last_tried_at = now
    try:
        if not ready(m, source):
            raise SourceProblem(f"Enter the {'CNR' if source.by_cnr else 'court and the case number'} of this matter first.")
        listing = source.find(m.court, m.case_number, m.cnr)
    except SourceProblem as exc:
        if watch.last_error is None:
            notify(db, m, "source_failed", f"{source.name} could not be checked. {exc} Dates may have changed: check the court's own cause list.")
        watch.last_error = str(exc)
        return
    if listing and listing.warning and watch.last_error is None:
        notify(db, m, "source_failed", f"{listing.warning} Dates may have changed: check the court's own cause list.")
    watch.last_error = listing.warning if listing else None
    watch.last_ok_at, watch.source_name = now, source.name
    if listing is None:
        if watch.found is not False:
            notify(db, m, "source_no_case", f"{source.name} does not list this case. Check the {'CNR' if source.by_cnr else 'court and case number'}.")
        watch.found, watch.listing, watch.as_of = False, {}, None
        return
    before = watch.listing or {}
    watch.found, watch.as_of = True, listing.as_of
    watch.listing = {"next_date": listing.next_date, "purpose": listing.purpose, "status": listing.status}
    stamp = f"{source.name}, data of {listing.as_of.astimezone(IST):%d.%m.%Y %H:%M}"

    if listing.next_date:
        hearings = db.scalars(select(Task).where(Task.matter_id == m.id, Task.kind == "hearing", Task.due_date == listing.next_date)).all()
        for t in hearings:
            t.source_name, t.source_as_of = source.name, listing.as_of
        if not hearings and listing.next_date >= today().isoformat():
            db.add(Task(tenant_id=m.tenant_id, matter_id=m.id, kind="hearing", title=(listing.purpose or "Hearing")[:300], due_date=listing.next_date,
                        origin="court_source", review_status="suggested", source_name=source.name, source_as_of=listing.as_of, created_by="court_source",
                        basis=f"From {stamp}. Check it against the court's own cause list."))
            others = db.scalars(select(Task.due_date).where(Task.matter_id == m.id, Task.kind == "hearing", Task.status == "open", Task.review_status == "approved",
                                                            Task.due_date >= today().isoformat())).all()
            text = f"{source.name} lists a hearing on {listing.next_date}."
            if others:
                text += f" The diary has {', '.join(sorted(d for d in others if d))}. Check which is right."
            notify(db, m, "new_date", text)
    if before.get("next_date") and before["next_date"] != listing.next_date and before["next_date"] >= today().isoformat():
        notify(db, m, "date_changed", f"{source.name} no longer lists the hearing on {before['next_date']}. It now shows {listing.next_date or 'no date'}.")
    if before and before.get("status") != listing.status:
        notify(db, m, "status_changed", f"{source.name} now shows the status \u201c{listing.status or 'not given'}\u201d.")
    known = Counter((o.order_date or "", o.title) for o in db.scalars(select(CourtOrder).where(CourtOrder.matter_id == m.id, CourtOrder.origin == "court_source")))
    new = []
    for o in listing.orders:
        known[(o["date"], o["title"])] -= 1
        if known[(o["date"], o["title"])] < 0:  # two orders of one day can have the same title
            new.append(o)
            db.add(CourtOrder(tenant_id=m.tenant_id, matter_id=m.id, order_date=o["date"] or None, title=o["title"], origin="court_source",
                              source_name=source.name, source_as_of=listing.as_of, created_by="court_source"))
    if len(new) > 3:  # the first check of an old case
        notify(db, m, "new_order", f"{source.name} lists {len(new)} orders that were not known here, the latest of {max(o['date'] for o in new) or 'no date'}. They are under Orders.")
    else:
        for o in new:
            notify(db, m, "new_order", f"{source.name} lists an order: {o['title']} {o['date']}. Obtain the copy and add it to the matter.")


def check_due(limit: int = 50) -> int:
    """Check matters whose turn it is. Each is claimed first, so that several workers do not repeat the work."""
    source = get_source()
    if source is None:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(hours=get_settings().court_source_interval_hours)
    db = system_session()
    try:
        due = db.execute(select(CourtWatch.id, CourtWatch.last_tried_at).join(Matter, Matter.id == CourtWatch.matter_id).where(
            CourtWatch.enabled.is_(True), Matter.status == "active", or_(CourtWatch.last_tried_at.is_(None), CourtWatch.last_tried_at < cutoff)).limit(limit)).all()
        done = 0
        for watch_id, tried in due:
            got = db.execute(update(CourtWatch).where(CourtWatch.id == watch_id, CourtWatch.last_tried_at.is_not_distinct_from(tried))
                             .values(last_tried_at=datetime.now(timezone.utc)))
            db.commit()
            if got.rowcount != 1:
                continue
            watch = db.get(CourtWatch, watch_id, populate_existing=True)
            m = db.get(Matter, watch.matter_id)
            check(db, m, watch, source)
            audit.record(db, tenant_id=m.tenant_id, actor_id=None, action="courtwatch.check", resource_type="matter", resource_id=m.id,
                         detail={"ok": watch.last_error is None})
            done += 1
        return done
    finally:
        db.close()
