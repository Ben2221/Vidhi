from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, metrics, ratelimit
from ..db import get_db
from ..deps import Ctx, get_ctx, require_tenant_admin
from ..models import Membership, Tenant, User
from ..schemas import LoginIn, MeOut, MemberIn, MemberOut, PasswordChangeIn, RegisterIn, RolePatch, TokenOut
from ..security import create_token, hash_password, verify_password

router = APIRouter(tags=["auth"])


@router.post("/auth/register", response_model=TokenOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists")
    tenant = Tenant(name=body.organization)
    user = User(email=email, name=body.name, password_hash=hash_password(body.password))
    db.add_all([tenant, user])
    db.flush()
    db.add(Membership(tenant_id=tenant.id, user_id=user.id, role="owner"))
    audit.record(db, tenant_id=tenant.id, actor_id=user.id, action="tenant.create", resource_type="tenant", resource_id=tenant.id)
    return TokenOut(access_token=create_token(user.id, tenant.id))


@router.post("/auth/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    email = body.email.lower()
    ip = request.client.host if request.client else "unknown"
    wait = max(ratelimit.account().blocked_for(email), ratelimit.ip().blocked_for(ip))
    if wait:
        metrics.logins.inc("throttled")
        audit.record(db, tenant_id=None, actor_id=None, action="auth.login", resource_type="user", outcome="throttled",
                     detail={"reason": "too_many_failures"})
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed sign-in attempts. Try again later.",
                            {"Retry-After": str(int(wait) + 1)})
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        ratelimit.account().hit(email)
        ratelimit.ip().hit(ip)
        metrics.logins.inc("failure")
        audit.record(db, tenant_id=None, actor_id=None, action="auth.login", resource_type="user", outcome="failure",
                     detail={"reason": "bad_credentials"})
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid e-mail or password")
    ratelimit.account().clear(email)
    membership = db.scalar(
        select(Membership).where(Membership.user_id == user.id, Membership.status == "active").order_by(Membership.created_at)
    )
    if membership is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No active organization membership")
    audit.record(db, tenant_id=membership.tenant_id, actor_id=user.id, action="auth.login", resource_type="user", resource_id=user.id)
    metrics.logins.inc("success")
    return TokenOut(access_token=create_token(user.id, membership.tenant_id, user.token_version))


@router.get("/auth/me", response_model=MeOut)
def me(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    tenant = db.get(Tenant, ctx.tenant_id)
    return MeOut(id=ctx.user.id, email=ctx.user.email, name=ctx.user.name, tenant_id=ctx.tenant_id,
                 tenant_name=tenant.name if tenant else "", role=ctx.role, is_platform_admin=ctx.is_platform_admin)


@router.post("/auth/password", response_model=TokenOut)
def change_password(body: PasswordChangeIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Change password and revoke every other session (older tokens stop working)."""
    user = db.get(User, ctx.user_id)
    if not verify_password(body.current_password, user.password_hash):
        audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="auth.password.change", resource_type="user",
                     resource_id=ctx.user_id, outcome="failure")
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "New password must differ from the current one")
    user.password_hash = hash_password(body.new_password)
    user.token_version += 1
    # Calendar subscription links are credentials too.
    for ms in db.scalars(select(Membership).where(Membership.user_id == user.id)):
        ms.calendar_token_hash = ms.calendar_token_created_at = None
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="auth.password.change", resource_type="user",
                 resource_id=ctx.user_id)
    return TokenOut(access_token=create_token(user.id, ctx.tenant_id, user.token_version))


# --- team management -------------------------------------------------------------------


@router.get("/team/members", response_model=list[MemberOut])
def list_members(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.tenant_id == ctx.tenant_id)
    ).all()
    return [MemberOut(user_id=u.id, email=u.email, name=u.name, role=m.role, status=m.status) for m, u in rows]


@router.post("/team/members", response_model=MemberOut, status_code=201)
def add_member(body: MemberIn, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    email = body.email.lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        if not body.password:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "New users need an initial password")
        user = User(email=email, name=body.name, password_hash=hash_password(body.password))
        db.add(user)
        db.flush()
    if db.scalar(select(Membership).where(Membership.tenant_id == ctx.tenant_id, Membership.user_id == user.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member")
    m = Membership(tenant_id=ctx.tenant_id, user_id=user.id, role=body.role)
    db.add(m)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="member.add", resource_type="user",
                 resource_id=user.id, detail={"role": body.role})
    return MemberOut(user_id=user.id, email=user.email, name=user.name, role=m.role, status=m.status)


@router.patch("/team/members/{user_id}", response_model=MemberOut)
def update_member(user_id: str, body: RolePatch, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    m = db.scalar(select(Membership).where(Membership.tenant_id == ctx.tenant_id, Membership.user_id == user_id))
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    if body.role == "owner" and ctx.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can grant owner")
    if m.role == "owner" and ctx.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can change another owner")
    if body.role:
        m.role = body.role
    if body.status:
        m.status = body.status
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="member.update", resource_type="user",
                 resource_id=user_id, detail=body.model_dump(exclude_none=True))
    u = db.get(User, user_id)
    return MemberOut(user_id=u.id, email=u.email, name=u.name, role=m.role, status=m.status)
