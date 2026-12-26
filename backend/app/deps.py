"""Request context, authentication and authorization.

Every tenant-owned query must go through `ctx.tenant_id`; matter access is checked by
`require_matter` *before* any retrieval, so search/AI never sees unauthorized documents.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .accounts import live_session
from .config import get_settings
from .db import bind_tenant, get_db
from .models import Matter, MatterAccess, Membership, Tenant, User
from .security import decode_token

bearer = HTTPBearer(auto_error=False)

TENANT_WIDE_ROLES = {"owner", "admin"}
WRITE_PERMS = {"edit", "owner"}
# Who may approve machine suggestions, chronology events and drafts. Staff prepare; they do not approve.
APPROVER_ROLES = {"owner", "admin", "advocate", "reviewer"}
# Firm settings, stored in Tenant.policy. Owners change them under Administration.
# 0 days means: keep. `ai_history_days` clears questions and AI output; `closed_matter_days` only lists matters for deletion.
POLICY_DEFAULTS: dict[str, Any] = {"viewers_can_export": False, "require_admin_mfa": False, "ai_history_days": 0, "closed_matter_days": 0}


@dataclass
class Ctx:
    user: User
    tenant_id: str
    role: str
    session_id: str | None = None

    @property
    def user_id(self) -> str:
        return self.user.id

    @property
    def is_tenant_admin(self) -> bool:
        return self.role in TENANT_WIDE_ROLES

    @property
    def can_approve(self) -> bool:
        return self.role in APPROVER_ROLES

    @property
    def is_platform_admin(self) -> bool:
        # Listed in the settings and confirmed by an operator: anyone can register a listed address first.
        return self.user.platform_admin_confirmed and self.user.email.lower() in get_settings().platform_admin_emails


def firm_policy(db: Session, tenant_id: str) -> dict[str, Any]:
    tenant = db.get(Tenant, tenant_id)
    return POLICY_DEFAULTS | {k: v for k, v in (tenant.policy if tenant else {}).items() if k in POLICY_DEFAULTS}


def _blocked(code: str, message: str) -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, {"code": code, "message": message})


COOKIE = "vidhi_session"


def session_token(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str | None:
    """The session of an API client (Authorization header) or of the web application (a cookie that scripts cannot read)."""
    if creds is not None:
        return creds.credentials
    token = request.cookies.get(COOKIE)
    # Browsers attach cookies by themselves, so a change must come from our own web application, not from another site.
    if token and request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("Origin") not in get_settings().cors_origin_list:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This request did not come from the Vidhi web application")
    return token


def get_ctx(request: Request, token: str | None = Depends(session_token), db: Session = Depends(get_db)) -> Ctx:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", {"WWW-Authenticate": "Bearer"})
    if not token:
        raise unauthorized
    try:
        claims = decode_token(token)
    except jwt.PyJWTError:
        raise unauthorized
    user = db.get(User, claims.get("sub"))
    if user is None or not user.is_active or claims.get("ver", 0) != user.token_version:
        raise unauthorized
    membership = db.scalar(
        select(Membership).where(
            Membership.user_id == user.id, Membership.tenant_id == claims.get("tid"), Membership.status == "active"
        )
    )
    if membership is None or live_session(db, claims.get("sid"), user.id) is None:
        raise unauthorized
    bind_tenant(db, membership.tenant_id)
    ctx = Ctx(user=user, tenant_id=membership.tenant_id, role=membership.role, session_id=claims["sid"])
    if not request.url.path.startswith("/api/auth/"):  # account pages stay open so the user can comply
        s = get_settings()
        if s.require_verified_email and user.email_verified_at is None:
            raise _blocked("verify_email", "Confirm your e-mail address first. Open the link we sent you.")
        if ctx.is_tenant_admin and user.mfa_enabled_at is None and (
                s.require_admin_mfa or firm_policy(db, ctx.tenant_id)["require_admin_mfa"]):
            raise _blocked("mfa_setup", "Owners and admins of this firm must set up an authenticator app first.")
    return ctx


def require_approver(ctx: Ctx, what: str = "approve or reject this") -> None:
    if not ctx.can_approve:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Only an advocate, reviewer, admin or owner can {what}")


def require_tenant_admin(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    if not ctx.is_tenant_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Requires owner or admin role")
    return ctx


def require_platform_admin(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    if not ctx.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Requires platform admin")
    return ctx


def matter_permission(db: Session, ctx: Ctx, matter: Matter) -> str | None:
    """Return 'owner'|'edit'|'view' or None. Assumes matter already belongs to ctx.tenant_id."""
    if ctx.is_tenant_admin:
        return "owner"
    access = db.scalar(
        select(MatterAccess).where(MatterAccess.matter_id == matter.id, MatterAccess.user_id == ctx.user_id)
    )
    if access is None:
        return None
    if access.expires_at is not None:
        exp = access.expires_at if access.expires_at.tzinfo else access.expires_at.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            return None
    return access.permission


def load_matter(db: Session, ctx: Ctx, matter_id: str, write: bool = False) -> Matter:
    # Tenant filter first: a matter in another tenant is indistinguishable from a missing one.
    matter = db.scalar(select(Matter).where(Matter.id == matter_id, Matter.tenant_id == ctx.tenant_id))
    if matter is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Matter not found")
    perm = matter_permission(db, ctx, matter)
    if perm is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Matter not found")
    if write and perm not in WRITE_PERMS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Read-only access to this matter")
    db.info["matter_id"] = matter.id  # audit events of this request belong to the matter
    return matter


def refuse_if_held(matter: Matter) -> None:
    if matter.hold_reason:
        raise HTTPException(status.HTTP_409_CONFLICT, "This matter is on hold. Nothing in it can be deleted until an owner or admin releases it")


def can_open(db: Session, tenant_id: str, user_id: str, matter: Matter) -> bool:
    """Whether a colleague can open the matter, for assigning work to them."""
    m = db.scalar(select(Membership).join(User, User.id == Membership.user_id).where(
        Membership.user_id == user_id, Membership.tenant_id == tenant_id, Membership.status == "active", User.is_active))
    return m is not None and matter_permission(db, Ctx(user=m.user, tenant_id=tenant_id, role=m.role), matter) is not None


def accessible_matter_ids(db: Session, ctx: Ctx) -> list[str] | None:
    """None means all matters in the tenant."""
    if ctx.is_tenant_admin:
        return None
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(MatterAccess).where(MatterAccess.user_id == ctx.user_id, MatterAccess.tenant_id == ctx.tenant_id)
    ).all()
    out = []
    for r in rows:
        exp = r.expires_at
        if exp is not None and (exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)) < now:
            continue
        out.append(r.matter_id)
    return out
