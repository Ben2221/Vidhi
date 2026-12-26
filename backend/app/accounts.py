"""Sessions, one-time links and second factors.

A session is a row, so signing out or changing the password ends it at once. Secrets that work as
credentials (link tokens, recovery codes) are stored only as hashes; the authenticator secret has to
be readable, so it is encrypted.

Operators can help a locked-out user from the server:

    python -m app.accounts reset-link someone@example.in     print a password reset link
    python -m app.accounts disable-mfa someone@example.in    remove a lost second factor
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import secrets
import sys
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from . import audit, totp
from .config import get_settings
from .mailer import Mail
from .models import Membership, User, UserSession, UserToken, utcnow
from .security import create_token, hash_password

TOUCH_EVERY = timedelta(minutes=5)
RESET_TTL = timedelta(hours=1)
VERIFY_TTL = timedelta(days=3)
INVITE_TTL = timedelta(days=7)


def aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def web_link(page: str, token: str) -> str:
    # After "#", so the token never reaches a server log or a Referer header.
    return f"{get_settings().public_web_url.rstrip('/')}/{page}#token={token}"


# --- sessions ------------------------------------------------------------------------------


def start_session(db: Session, user: User, tenant_id: str, client: str = "") -> str:
    """Create a session (without committing) and return its bearer token."""
    now = utcnow()
    s = UserSession(user_id=user.id, tenant_id=tenant_id, client=client[:200], last_seen_at=now,
                    expires_at=now + timedelta(minutes=get_settings().jwt_ttl_minutes))
    db.add(s)
    db.flush()
    return create_token(user.id, tenant_id, user.token_version, s.id, s.expires_at)


def live_session(db: Session, session_id: str | None, user_id: str) -> UserSession | None:
    s = db.get(UserSession, session_id) if session_id else None
    if s is None or s.user_id != user_id or s.revoked_at is not None:
        return None
    now, seen = utcnow(), aware(s.last_seen_at)
    if aware(s.expires_at) <= now or seen + timedelta(minutes=get_settings().session_idle_minutes) <= now:
        return None
    if now - seen > TOUCH_EVERY:
        db.execute(update(UserSession).where(UserSession.id == s.id).values(last_seen_at=now))
        db.commit()
    return s


def end_sessions(db: Session, user_id: str, *, keep: str | None = None, only: str | None = None) -> int:
    stmt = update(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
    if keep:
        stmt = stmt.where(UserSession.id != keep)
    if only:
        stmt = stmt.where(UserSession.id == only)
    return db.execute(stmt.values(revoked_at=utcnow())).rowcount


def set_password(db: Session, user: User, password: str) -> None:
    """Change the password and end every session and calendar link."""
    user.password_hash = hash_password(password)
    user.token_version += 1
    end_sessions(db, user.id)
    for ms in db.scalars(select(Membership).where(Membership.user_id == user.id)):
        ms.calendar_token_hash = ms.calendar_token_created_at = None


# --- one-time links --------------------------------------------------------------------------


def issue_token(db: Session, user: User, purpose: str, ttl: timedelta) -> str:
    """A new link replaces older unused ones for the same purpose."""
    db.execute(update(UserToken).where(UserToken.user_id == user.id, UserToken.purpose == purpose,
                                       UserToken.used_at.is_(None)).values(used_at=utcnow()))
    token = secrets.token_urlsafe(32)
    db.add(UserToken(user_id=user.id, purpose=purpose, token_hash=token_hash(token), expires_at=utcnow() + ttl))
    return token


def redeem_token(db: Session, token: str, purpose: str) -> User | None:
    row = db.scalar(select(UserToken).where(UserToken.token_hash == token_hash(token), UserToken.purpose == purpose))
    if row is None or aware(row.expires_at) <= utcnow():
        return None
    used = db.execute(update(UserToken).where(UserToken.id == row.id, UserToken.used_at.is_(None)).values(used_at=utcnow()))
    if used.rowcount != 1:
        return None
    user = db.get(User, row.user_id)
    return user if user and user.is_active else None


def reset_mail(user: User, token: str) -> Mail:
    return Mail(user.email, "Reset your Vidhi password",
                f"Someone asked to reset the password for this address.\n\nChoose a new password within one hour:\n"
                f"{web_link('reset', token)}\n\nIf this was not you, ignore this message. Your password has not changed.\n")


def verify_mail(user: User, token: str) -> Mail:
    return Mail(user.email, "Confirm your e-mail address for Vidhi",
                f"Confirm this address within three days:\n{web_link('verify', token)}\n\n"
                "If you did not create a Vidhi account, ignore this message.\n")


# --- second factor -----------------------------------------------------------------------------


def _cipher() -> Fernet:
    s = get_settings()
    key = hashlib.sha256(b"vidhi-data-key\0" + (s.data_key or s.jwt_secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def begin_mfa(user: User) -> tuple[str, str]:
    secret = totp.new_secret()
    user.mfa_secret = _cipher().encrypt(secret.encode()).decode()
    return secret, totp.uri(secret, user.email)


def check_code(db: Session, user: User, code: str) -> bool:
    """Accept an authenticator code or a recovery code. Each works once."""
    code = "".join(code.split()).replace("-", "").lower()
    if code.isascii() and code.isdigit() and len(code) == 6:
        try:
            secret = _cipher().decrypt((user.mfa_secret or "").encode()).decode()
        except InvalidToken:
            return False
        step = totp.matching_step(secret, code)
        if step is None:
            return False
        fresh = db.execute(update(User).where(User.id == user.id, or_(User.mfa_last_step.is_(None), User.mfa_last_step < step))
                           .values(mfa_last_step=step).execution_options(synchronize_session=False))
        return fresh.rowcount == 1
    hashed = token_hash(code)
    if hashed not in (user.mfa_recovery or []):
        return False
    user.mfa_recovery = [h for h in user.mfa_recovery if h != hashed]
    return True


def new_recovery_codes(user: User, n: int = 10) -> list[str]:
    codes = [secrets.token_hex(8) for _ in range(n)]
    user.mfa_recovery = [token_hash(c) for c in codes]
    return ["-".join(c[i : i + 4] for i in range(0, 16, 4)) for c in codes]


def disable_mfa(user: User) -> None:
    user.mfa_secret = user.mfa_enabled_at = user.mfa_last_step = None
    user.mfa_recovery = []


# --- command line ---------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    from .db import session_factory

    ap = argparse.ArgumentParser(prog="python -m app.accounts", description="Help a user who is locked out.")
    ap.add_argument("action", choices=["reset-link", "disable-mfa"])
    ap.add_argument("email")
    args = ap.parse_args(argv)
    db = session_factory()()
    try:
        user = db.scalar(select(User).where(User.email == args.email.strip().lower()))
        if user is None:
            print("No account with that address.", file=sys.stderr)
            return 1
        if args.action == "reset-link":
            print("Check who is asking before you send this link. It works once, for one hour:\n"
                  + web_link("reset", issue_token(db, user, "reset", RESET_TTL)))
        else:
            disable_mfa(user)
            end_sessions(db, user.id)
            print("Second factor removed and all sessions ended. The password is unchanged.")
        audit.record(db, tenant_id=None, actor_id=None, action=f"account.{args.action}", resource_type="user",
                     resource_id=user.id, detail={"via": "command_line"})
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
