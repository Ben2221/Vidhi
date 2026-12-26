"""How long things are kept, and how they are erased.

Client files are never deleted by a timer: a firm can have closed matters listed for deletion after a number of days, and a
person deletes them. What a timer may clear, if the firm asks for it, is the history of questions and AI output. Operators
can erase a whole firm or a person:

    python -m app.retention delete-firm <firm id> --name "Exact name of the firm"
    python -m app.retention erase-user someone@example.in
    python -m app.retention orphans [--delete]       stored files that no record points to

Backups keep erased data until they expire. The audit log keeps ids and actions, never names or document text.
"""

from __future__ import annotations

import argparse
import logging
import secrets
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from . import audit
from .db import system_session
from .deps import firm_policy
from .models import (AIExecution, Conversation, Document, Invitation, LegalAuthority, Matter, MatterAccess, Membership, Notification, Tenant, User,
                     UserSession, UserToken, utcnow)
from .security import hash_password
from .storage import get_store

log = logging.getLogger("vidhi.retention")

KEEP_SESSIONS = timedelta(days=90)
KEEP_NOTICES = timedelta(days=180)
CLEARED = {"cleared": True}


# --- on a timer ----------------------------------------------------------------------------------------------------------------


def run_due(now: datetime | None = None) -> int:
    """Clear what each firm asked to have cleared, and spent sign-in records. Returns 0: once an hour is enough."""
    now = now or utcnow()
    db = system_session()
    try:
        for tenant_id in db.scalars(select(Tenant.id)).all():
            days = firm_policy(db, tenant_id)["ai_history_days"]
            if days:
                clear_ai_history(db, tenant_id, now - timedelta(days=days), now)
        db.execute(delete(UserSession).where(UserSession.expires_at < now - KEEP_SESSIONS))
        db.execute(delete(UserToken).where(UserToken.expires_at < now - KEEP_SESSIONS))
        db.execute(delete(Notification).where(Notification.created_at < now - KEEP_NOTICES))
        db.commit()
    finally:
        db.close()
    return 0


def clear_ai_history(db: Session, tenant_id: str, before: datetime, now: datetime) -> int:
    """Questions and answers go. What stays: which workflow ran, when, with which model, how the checks came out, and saved drafts. Matters on hold keep everything."""
    held = select(Matter.id).where(Matter.tenant_id == tenant_id, Matter.hold_reason.is_not(None))
    talks = db.execute(delete(Conversation).where(Conversation.tenant_id == tenant_id, Conversation.updated_at < before,
                                                    Conversation.matter_id.not_in(held))).rowcount
    runs = db.execute(update(AIExecution).where(AIExecution.tenant_id == tenant_id, AIExecution.created_at < before, AIExecution.cleared_at.is_(None),
                                                  or_(AIExecution.matter_id.is_(None), AIExecution.matter_id.not_in(held)))
                      .values(query=None, output=CLEARED, feedback=None, cleared_at=now)).rowcount
    if talks or runs:
        audit.record(db, tenant_id=tenant_id, actor_id=None, action="retention.ai_history", resource_type="tenant", resource_id=tenant_id,
                     detail={"conversations": talks, "ai_records": runs})
    return runs


def due_for_deletion(db: Session, tenant_id: str, now: datetime | None = None) -> list[Matter]:
    days = firm_policy(db, tenant_id)["closed_matter_days"]
    if not days:
        return []
    cutoff = (now or utcnow()) - timedelta(days=days)
    return list(db.scalars(select(Matter).where(Matter.tenant_id == tenant_id, Matter.status != "active", Matter.closed_at < cutoff).order_by(Matter.closed_at)))


# --- erasing -----------------------------------------------------------------------------------------------------------------------


def delete_files(db: Session, keys: set[str]) -> int:
    """Delete stored files that no document uses any more. Identical files in a firm share one stored copy."""
    store, n = get_store(), 0
    for key in keys:
        if not db.scalar(select(func.count()).select_from(Document).where(Document.storage_key == key)):
            store.delete(key)
            n += 1
    return n


class Refused(Exception):
    pass


def delete_firm(db: Session, tenant_id: str, name: str) -> dict[str, int]:
    tenant = db.get(Tenant, tenant_id)
    if tenant is None or tenant.name != name:
        raise Refused("There is no firm with this id and exactly this name")
    held = db.scalar(select(func.count()).select_from(Matter).where(Matter.tenant_id == tenant_id, Matter.hold_reason.is_not(None)))
    if held:
        raise Refused(f"{held} matters are on hold. Release them first")
    keys = set(db.scalars(select(Document.storage_key).where(Document.tenant_id == tenant_id)))
    matters = db.scalar(select(func.count()).select_from(Matter).where(Matter.tenant_id == tenant_id))
    people = set(db.scalars(select(Membership.user_id).where(Membership.tenant_id == tenant_id)))
    db.delete(tenant)
    db.flush()
    elsewhere = set(db.scalars(select(Membership.user_id).where(Membership.user_id.in_(people))))
    db.execute(delete(User).where(User.id.in_(people - elsewhere)))
    db.commit()
    files = delete_files(db, keys)
    counts = {"matters": matters, "files": files, "accounts": len(people - elsewhere)}
    audit.record(db, tenant_id=tenant_id, actor_id=None, action="retention.delete_firm", resource_type="tenant", resource_id=tenant_id, detail=counts)
    return counts


def erase_user(db: Session, email: str) -> str:
    """The account can no longer be used and no longer names the person. Their work stays with the firm, under "Former member"."""
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        raise Refused("There is no account with this address")
    for m in db.scalars(select(Membership).where(Membership.user_id == user.id, Membership.role == "owner", Membership.status == "active")):
        others = db.scalar(select(func.count()).select_from(Membership).where(Membership.tenant_id == m.tenant_id, Membership.role == "owner",
                                                                              Membership.status == "active", Membership.user_id != user.id))
        if not others:
            raise Refused(f"This person is the only owner of firm {m.tenant_id}. Make someone else an owner, or delete the firm")
    for table, column in ((Membership, Membership.user_id), (MatterAccess, MatterAccess.user_id), (UserSession, UserSession.user_id),
                          (UserToken, UserToken.user_id), (Notification, Notification.user_id), (Conversation, Conversation.user_id)):
        db.execute(delete(table).where(column == user.id))
    db.execute(delete(Invitation).where(func.lower(Invitation.email) == user.email))
    db.execute(update(Matter).where(Matter.lead_id == user.id).values(lead_id=None))
    user.name, user.email, user.is_active = "Former member", f"erased-{user.id}@invalid", False
    user.password_hash, user.token_version = hash_password(secrets.token_urlsafe(32)), user.token_version + 1
    user.mfa_secret, user.mfa_enabled_at, user.mfa_recovery, user.platform_admin_confirmed = None, None, [], False
    audit.record(db, tenant_id=None, actor_id=None, action="retention.erase_user", resource_type="user", resource_id=user.id)
    return user.id


def orphans(db: Session, older_than: timedelta = timedelta(days=1)) -> list[str]:
    """Stored files that no record points to, left by an interrupted upload or deletion. Recent ones may still be arriving."""
    known = set(db.scalars(select(Document.storage_key))) | set(db.scalars(select(LegalAuthority.storage_key)))
    cutoff = datetime.now(timezone.utc) - older_than
    return [key for key, changed in get_store().list() if key not in known and changed < cutoff]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.retention", description="Erase data for good.")
    sub = ap.add_subparsers(dest="action", required=True)
    f = sub.add_parser("delete-firm")
    f.add_argument("firm_id")
    f.add_argument("--name", required=True, help="the firm's exact name, so that a mistyped id deletes nothing")
    sub.add_parser("erase-user").add_argument("email")
    sub.add_parser("orphans").add_argument("--delete", action="store_true")
    args = ap.parse_args(argv)
    db = system_session()
    try:
        if args.action == "delete-firm":
            n = delete_firm(db, args.firm_id, args.name)
            print(f"Deleted the firm with {n['matters']} matters, {n['files']} files and {n['accounts']} accounts. Backups still hold them until they expire.")
        elif args.action == "erase-user":
            print(f"Erased. The records of this person's work now show \"Former member\" ({erase_user(db, args.email)}).")
        else:
            found = orphans(db)
            for key in found:
                print(key)
                if args.delete:
                    get_store().delete(key)
            print(f"{len(found)} files without a record" + (" deleted." if args.delete else "."))
        return 0
    except Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
