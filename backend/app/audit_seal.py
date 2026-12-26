"""Seals on the audit log, so that a change made behind the application's back can be found.

The application's database role can add to the log and cannot change it. Someone with more rights still could. Every minute
the worker therefore records a keyed digest of each new event and chains each batch to the one before. `verify` recomputes
everything and names what was changed, removed or added later.

What this cannot do: an entry can be altered unseen before it is sealed, and someone who holds both the database and the
key can rebuild the chain. Removing the newest seals together with their events also leaves a valid, shorter chain. Each
seal is therefore written to the application log; keep those logs elsewhere, and give the last one to `verify`:

    python -m app.audit_seal verify [--expect 1042:9f2c...]
    python -m app.audit_seal seal
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .accounts import aware
from .config import get_settings
from .db import system_session
from .models import AuditEvent, AuditSeal, AuditSealedEvent, utcnow

log = logging.getLogger("vidhi.audit")

BATCH = 1000
LATE = timedelta(minutes=10)
FIELDS = ("id", "tenant_id", "actor_id", "action", "resource_type", "resource_id", "outcome", "correlation_id", "matter_id", "detail")


def _key() -> bytes:
    s = get_settings()
    return hmac.new((s.audit_key or s.data_key or s.jwt_secret).encode(), b"vidhi audit seal", hashlib.sha256).digest()


def key_id() -> str:
    """Tells a changed key from a changed log. Says nothing about the key itself."""
    return hashlib.sha256(b"id" + _key()).hexdigest()[:12]


def _mac(*parts: str) -> str:
    return hmac.new(_key(), json.dumps(parts).encode(), hashlib.sha256).hexdigest()


def _utc(d: datetime) -> str:
    return aware(d).astimezone(timezone.utc).isoformat(timespec="microseconds")


def event_digest(e: AuditEvent) -> str:
    return _mac("event", json.dumps([getattr(e, f) for f in FIELDS], sort_keys=True, ensure_ascii=False), _utc(e.created_at))


def _seal_digest(number: int, previous: str, up_to: datetime, items: list[tuple[str, str]]) -> str:
    return _mac("seal", str(number), previous, _utc(up_to), json.dumps(items))


def seal(db: Session) -> int:
    """Seal one batch of events that have no seal yet. Returns how many."""
    events = db.scalars(select(AuditEvent).outerjoin(AuditSealedEvent, AuditSealedEvent.event_id == AuditEvent.id)
                        .where(AuditSealedEvent.event_id.is_(None)).order_by(AuditEvent.created_at, AuditEvent.id).limit(BATCH)).all()
    if not events:
        return 0
    last = db.scalar(select(AuditSeal).order_by(AuditSeal.number.desc()).limit(1))
    number, previous = (last.number + 1, last.digest) if last else (1, "")
    items = [(e.id, event_digest(e)) for e in events]
    up_to = events[-1].created_at
    s = AuditSeal(number=number, up_to=up_to, events=len(items), digest=_seal_digest(number, previous, up_to, items), key_id=key_id())
    db.add(s)
    try:
        db.flush()
        db.add_all(AuditSealedEvent(event_id=i, seal_number=number, position=n, digest=d) for n, (i, d) in enumerate(items))
        db.commit()
    except IntegrityError:  # another worker sealed the same events
        db.rollback()
        return 0
    log.info("audit seal %s:%s covers %s events", number, s.digest, len(items))
    return len(items)


def seal_due() -> int:
    db = system_session()
    try:
        return seal(db)
    finally:
        db.close()


def verify(db: Session, expect: str | None = None) -> list[str]:
    """Problems found. An empty list means the log is as it was when it was sealed."""
    problems: list[str] = []
    previous, before, count, digests = "", None, 0, {}
    for s in db.scalars(select(AuditSeal).order_by(AuditSeal.number)):
        count += 1
        if s.number != count:
            problems.append(f"Seal {count} is missing")
            count = s.number
        if s.key_id != key_id():
            problems.append(f"Seal {s.number} was made with another key. Set VIDHI_AUDIT_KEY to the key in use at that time")
            return problems
        rows = db.execute(select(AuditSealedEvent, AuditEvent).outerjoin(AuditEvent, AuditEvent.id == AuditSealedEvent.event_id)
                          .where(AuditSealedEvent.seal_number == s.number).order_by(AuditSealedEvent.position)).all()
        if _seal_digest(s.number, previous, s.up_to, [(i.event_id, i.digest) for i, _ in rows]) != s.digest:
            problems.append(f"Seal {s.number} does not match its contents")
        for item, event in rows:
            if event is None:
                problems.append(f"Event {item.event_id} was removed (seal {s.number})")
            elif event_digest(event) != item.digest:
                problems.append(f"Event {item.event_id} was changed (seal {s.number})")
            elif before is not None and aware(event.created_at) < before - LATE:
                problems.append(f"Event {item.event_id} is dated {_utc(event.created_at)} but entered the log later (seal {s.number})")
        previous, before = s.digest, aware(s.up_to)
        digests[s.number] = s.digest
        db.expunge_all()
    if expect:
        number, _, digest = expect.partition(":")
        if digests.get(int(number)) != digest:
            problems.append(f"Seal {number} is missing or is not the one you expected: the end of the log was cut off or rebuilt")
    waiting = db.scalars(select(AuditEvent.id).outerjoin(AuditSealedEvent, AuditSealedEvent.event_id == AuditEvent.id)
                         .where(AuditSealedEvent.event_id.is_(None), AuditEvent.created_at < utcnow() - timedelta(hours=1)).limit(1)).first()
    if waiting:
        problems.append("Events older than an hour have no seal. Is the worker running?")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.audit_seal", description="Seal or check the audit log.")
    ap.add_argument("action", choices=["seal", "verify"])
    ap.add_argument("--expect", help="number:digest of a seal copied from the application log")
    args = ap.parse_args(argv)
    db = system_session()
    try:
        if args.action == "seal":
            total = 0
            while n := seal(db):
                total += n
            print(f"{total} events sealed.")
            return 0
        problems = verify(db, args.expect)
        last = db.scalar(select(AuditSeal).order_by(AuditSeal.number.desc()).limit(1))
    finally:
        db.close()
    print("\n".join(problems) or f"The audit log matches its {last.number if last else 0} seals." + (f" Last: {last.number}:{last.digest}" if last else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
