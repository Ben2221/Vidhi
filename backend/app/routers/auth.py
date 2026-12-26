from __future__ import annotations

import secrets
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import accounts, audit, metrics, ratelimit
from ..config import get_settings
from ..db import get_db, system_session
from ..deps import COOKIE, POLICY_DEFAULTS, Ctx, firm_policy, get_ctx, require_tenant_admin, session_token
from ..mailer import Mail, deliver, get_mailer
from ..models import Invitation, Membership, Tenant, User, UserSession, utcnow
from ..schemas import (CodeIn, EmailIn, InviteAcceptIn, InviteIn, InviteOut, LinkIn, LoginIn, MemberIn, MemberOut, MeOut,
                       MfaDisableIn, PasswordChangeIn, PasswordConfirmIn, PasswordResetIn, PolicyIn, RegisterIn, RolePatch, SwitchIn,
                       TokenOut)
from ..security import hash_password, verify_login, verify_password

router = APIRouter(tags=["auth"])


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _client(request: Request) -> str:
    return request.headers.get("User-Agent", "")


def _throttle(*checks: tuple[str, str], message: str = "Too many attempts. Try again later.") -> None:
    wait = max(ratelimit.get(name).blocked_for(key) for name, key in checks)
    if wait:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, message, {"Retry-After": str(int(wait) + 1)})


def _cookie_path() -> str:
    return urlsplit(get_settings().public_api_url).path or "/"


def _signed_in(request: Request, response: Response, token: str) -> TokenOut:
    """API clients get the token. The web application asks for a cookie instead, so that no script can read the session."""
    if request.headers.get("X-Vidhi-Session") != "cookie":
        return TokenOut(access_token=token)
    s = get_settings()
    response.set_cookie(COOKIE, token, max_age=s.jwt_ttl_minutes * 60, path=_cookie_path(), httponly=True, samesite="strict",
                        secure=s.public_api_url.startswith("https://"))
    return TokenOut(access_token="")


# --- sign-up, sign-in, sessions ------------------------------------------------------------


@router.post("/auth/register", response_model=TokenOut, status_code=201)
def register(body: RegisterIn, request: Request, response: Response, tasks: BackgroundTasks, db: Session = Depends(get_db)):
    ip = _ip(request)
    _throttle(("register", ip), message="Too many new accounts from this network. Try again later.")
    ratelimit.get("register").hit(ip)  # counted whether or not the address is free, so it cannot be used to test many
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists")
    tenant = Tenant(name=body.organization)
    user = User(email=email, name=body.name, password_hash=hash_password(body.password))
    db.add_all([tenant, user])
    db.flush()
    db.add(Membership(tenant_id=tenant.id, user_id=user.id, role="owner"))
    if get_mailer():
        tasks.add_task(deliver, accounts.verify_mail(user, accounts.issue_token(db, user, "verify", accounts.VERIFY_TTL)))
    token = accounts.start_session(db, user, tenant.id, _client(request))
    audit.record(db, tenant_id=tenant.id, actor_id=user.id, action="tenant.create", resource_type="tenant", resource_id=tenant.id)
    return _signed_in(request, response, token)


def _home_firm(db: Session, user: User) -> str | None:
    """The firm the user last had open, or the first they joined."""
    firms = db.scalars(select(Membership.tenant_id).where(Membership.user_id == user.id, Membership.status == "active")
                       .order_by(Membership.created_at)).all()
    last = db.scalar(select(UserSession.tenant_id).where(UserSession.user_id == user.id, UserSession.tenant_id.in_(firms))
                     .order_by(UserSession.last_seen_at.desc()).limit(1)) if firms else None
    return last or (firms[0] if firms else None)


@router.post("/auth/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email, ip = body.email.lower(), _ip(request)

    def failed(reason: str, error: HTTPException) -> HTTPException:
        ratelimit.account().hit(email)
        ratelimit.ip().hit(ip)
        metrics.logins.inc("failure")
        audit.record(db, tenant_id=None, actor_id=None, action="auth.login", resource_type="user", outcome="failure",
                     detail={"reason": reason})
        return error

    wait = max(ratelimit.account().blocked_for(email), ratelimit.ip().blocked_for(ip))
    if wait:
        metrics.logins.inc("throttled")
        audit.record(db, tenant_id=None, actor_id=None, action="auth.login", resource_type="user", outcome="throttled",
                     detail={"reason": "too_many_failures"})
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed sign-in attempts. Try again later.",
                            {"Retry-After": str(int(wait) + 1)})
    user = db.scalar(select(User).where(User.email == email))
    if not verify_login(body.password, user.password_hash if user and user.is_active else None):
        raise failed("bad_credentials", HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid e-mail or password"))
    if user.mfa_enabled_at:
        if not body.code:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                {"code": "mfa_required", "message": "Enter the code from your authenticator app"})
        if not accounts.check_code(db, user, body.code):
            raise failed("bad_code", HTTPException(status.HTTP_401_UNAUTHORIZED,
                                                   {"code": "mfa_required", "message": "That code is wrong or already used"}))
    ratelimit.account().clear(email)
    tenant_id = _home_firm(db, user)
    if tenant_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No active organization membership")
    token = accounts.start_session(db, user, tenant_id, _client(request))
    audit.record(db, tenant_id=tenant_id, actor_id=user.id, action="auth.login", resource_type="user", resource_id=user.id)
    metrics.logins.inc("success")
    return _signed_in(request, response, token)


@router.post("/auth/logout", status_code=204)
def logout(response: Response, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    accounts.end_sessions(db, ctx.user_id, only=ctx.session_id)
    response.delete_cookie(COOKIE, path=_cookie_path())
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="auth.logout", resource_type="user", resource_id=ctx.user_id)


@router.get("/auth/sessions")
def list_sessions(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    rows = db.scalars(select(UserSession).where(UserSession.user_id == ctx.user_id, UserSession.revoked_at.is_(None))
                      .order_by(UserSession.last_seen_at.desc()).limit(200)).all()
    return [{"id": s.id, "client": s.client, "created_at": s.created_at, "last_seen_at": s.last_seen_at,
             "current": s.id == ctx.session_id} for s in rows if accounts.live_session(db, s.id, ctx.user_id)]


@router.delete("/auth/sessions", status_code=204)
def end_other_sessions(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    n = accounts.end_sessions(db, ctx.user_id, keep=ctx.session_id)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="auth.sessions.end", resource_type="user",
                 resource_id=ctx.user_id, detail={"ended": n})


@router.get("/auth/me", response_model=MeOut)
def me(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    tenant = db.get(Tenant, ctx.tenant_id)
    return MeOut(id=ctx.user.id, email=ctx.user.email, name=ctx.user.name, tenant_id=ctx.tenant_id,
                 tenant_name=tenant.name if tenant else "", role=ctx.role, is_platform_admin=ctx.is_platform_admin,
                 can_approve=ctx.can_approve, email_verified=ctx.user.email_verified_at is not None,
                 mfa_enabled=ctx.user.mfa_enabled_at is not None, email_available=get_mailer() is not None)


# --- firms ---------------------------------------------------------------------------------


@router.get("/auth/firms")
def my_firms(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    rows = db.execute(select(Membership, Tenant).join(Tenant, Tenant.id == Membership.tenant_id)
                      .where(Membership.user_id == ctx.user_id, Membership.status == "active").order_by(Tenant.name)).all()
    return [{"tenant_id": t.id, "name": t.name, "role": m.role, "current": t.id == ctx.tenant_id} for m, t in rows]


@router.post("/auth/switch", response_model=TokenOut)
def switch_firm(body: SwitchIn, request: Request, response: Response, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Open another of the user's firms. The old session ends, so one tab cannot keep acting in the previous firm."""
    member = db.scalar(select(Membership).where(Membership.user_id == ctx.user_id, Membership.tenant_id == body.tenant_id,
                                                Membership.status == "active"))
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You are not a member of that firm")
    accounts.end_sessions(db, ctx.user_id, only=ctx.session_id)
    token = accounts.start_session(db, ctx.user, member.tenant_id, _client(request))
    audit.record(db, tenant_id=member.tenant_id, actor_id=ctx.user_id, action="auth.switch_firm", resource_type="tenant",
                 resource_id=member.tenant_id)
    return _signed_in(request, response, token)


# --- passwords and e-mail addresses -----------------------------------------------------------


@router.post("/auth/password", response_model=TokenOut)
def change_password(body: PasswordChangeIn, request: Request, response: Response, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Change password and revoke every other session (older tokens stop working)."""
    user = db.get(User, ctx.user_id)
    _confirm_password(db, ctx, user, body.current_password, "auth.password.change")
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "New password must differ from the current one")
    accounts.set_password(db, user, body.new_password)
    token = accounts.start_session(db, user, ctx.tenant_id, _client(request))
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="auth.password.change", resource_type="user",
                 resource_id=ctx.user_id)
    return _signed_in(request, response, token)


def _confirm_password(db: Session, ctx: Ctx, user: User, password: str, action: str) -> None:
    """Sensitive account changes need the password again, throttled like a sign-in."""
    _throttle(("account", user.email))
    if not verify_password(password, user.password_hash):
        ratelimit.account().hit(user.email)
        audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=action, resource_type="user",
                     resource_id=ctx.user_id, outcome="failure")
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")


def _send_reset(email: str) -> None:
    """Runs after the reply, so the reply takes the same time whether or not the account exists."""
    db = system_session()
    try:
        user = db.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
        if user is None:
            return
        token = accounts.issue_token(db, user, "reset", accounts.RESET_TTL)
        audit.record(db, tenant_id=None, actor_id=None, action="auth.password.reset_request", resource_type="user", resource_id=user.id)
        deliver(accounts.reset_mail(user, token))
    finally:
        db.close()


@router.post("/auth/password/forgot", status_code=202)
def forgot_password(body: EmailIn, request: Request, tasks: BackgroundTasks):
    if get_mailer() is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "This server cannot send e-mail. Ask the person who runs it for a password reset link.")
    email, ip = body.email.lower(), _ip(request)
    _throttle(("mail", email), ("mail_ip", ip))
    ratelimit.get("mail").hit(email)
    ratelimit.get("mail_ip").hit(ip)
    tasks.add_task(_send_reset, email)
    return {"message": "If that address has an account, a reset link is on its way."}


BAD_LINK = "This link has expired or was already used. Ask for a new one."


@router.post("/auth/password/reset", status_code=204)
def reset_password(body: PasswordResetIn, db: Session = Depends(get_db)):
    """Sets the password and ends every session. An authenticator app stays required at the next sign-in."""
    user = accounts.redeem_token(db, body.token, "reset")
    if user is None:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, BAD_LINK)
    accounts.set_password(db, user, body.new_password)
    ratelimit.account().clear(user.email)
    audit.record(db, tenant_id=None, actor_id=user.id, action="auth.password.reset", resource_type="user", resource_id=user.id)


@router.post("/auth/verify", status_code=204)
def verify_email(body: LinkIn, db: Session = Depends(get_db)):
    user = accounts.redeem_token(db, body.token, "verify")
    if user is None:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, BAD_LINK)
    user.email_verified_at = utcnow()
    audit.record(db, tenant_id=None, actor_id=user.id, action="auth.email.verify", resource_type="user", resource_id=user.id)


@router.post("/auth/verify/send", status_code=202)
def resend_verification(tasks: BackgroundTasks, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if get_mailer() is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "This server cannot send e-mail.")
    if ctx.user.email_verified_at:
        return {"message": "Your address is already confirmed."}
    _throttle(("mail", ctx.user.email))
    ratelimit.get("mail").hit(ctx.user.email)
    token = accounts.issue_token(db, ctx.user, "verify", accounts.VERIFY_TTL)
    db.commit()
    tasks.add_task(deliver, accounts.verify_mail(ctx.user, token))
    return {"message": "A confirmation link is on its way."}


# --- authenticator app ---------------------------------------------------------------------------


@router.post("/auth/mfa/setup")
def mfa_setup(body: PasswordConfirmIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    if ctx.user.mfa_enabled_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "An authenticator app is already set up")
    _confirm_password(db, ctx, ctx.user, body.password, "auth.mfa.setup")
    secret, uri = accounts.begin_mfa(ctx.user)
    db.commit()
    return {"secret": secret, "uri": uri}


@router.post("/auth/mfa/enable")
def mfa_enable(body: CodeIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Confirms the app works, then returns the recovery codes once."""
    if ctx.user.mfa_enabled_at or not ctx.user.mfa_secret:
        raise HTTPException(status.HTTP_409_CONFLICT, "Start the set-up again")
    _throttle(("account", ctx.user.email))
    if not accounts.check_code(db, ctx.user, body.code):
        ratelimit.account().hit(ctx.user.email)
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That code is not right. Check the clock on your phone and try the next code.")
    ctx.user.mfa_enabled_at = utcnow()
    codes = accounts.new_recovery_codes(ctx.user)
    accounts.end_sessions(db, ctx.user_id, keep=ctx.session_id)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="auth.mfa.enable", resource_type="user", resource_id=ctx.user_id)
    return {"recovery_codes": codes}


@router.post("/auth/mfa/disable", status_code=204)
def mfa_disable(body: MfaDisableIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Needs the password and a current code (or a recovery code)."""
    _confirm_password(db, ctx, ctx.user, body.password, "auth.mfa.disable")
    if ctx.user.mfa_enabled_at and not accounts.check_code(db, ctx.user, body.code):
        ratelimit.account().hit(ctx.user.email)
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That code is wrong or already used")
    accounts.disable_mfa(ctx.user)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="auth.mfa.disable", resource_type="user", resource_id=ctx.user_id)


# --- invitations -----------------------------------------------------------------------------------


def _pending(db: Session, tenant_id: str):
    return select(Invitation).where(Invitation.tenant_id == tenant_id, Invitation.accepted_at.is_(None),
                                    Invitation.revoked_at.is_(None), Invitation.expires_at > utcnow())


@router.get("/team/invitations", response_model=list[InviteOut])
def list_invitations(ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    return db.scalars(_pending(db, ctx.tenant_id).order_by(Invitation.created_at.desc())).all()


@router.post("/team/invitations", response_model=InviteOut, status_code=201)
def invite(body: InviteIn, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    """E-mails a link, or returns it for the admin to pass on when this server cannot send e-mail."""
    email = body.email.lower()
    if db.scalar(select(Membership.id).join(User, User.id == Membership.user_id)
                 .where(Membership.tenant_id == ctx.tenant_id, User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member")
    if get_mailer():
        _throttle(("mail", email))
        ratelimit.get("mail").hit(email)
    for old in db.scalars(_pending(db, ctx.tenant_id).where(Invitation.email == email)):
        old.revoked_at = utcnow()
    token = secrets.token_urlsafe(32)
    inv = Invitation(tenant_id=ctx.tenant_id, email=email, role=body.role, token_hash=accounts.token_hash(token),
                     invited_by=ctx.user_id, expires_at=utcnow() + accounts.INVITE_TTL)
    db.add(inv)
    db.flush()
    link = accounts.web_link("invite", token)
    firm = db.get(Tenant, ctx.tenant_id).name
    inv.emailed = deliver(Mail(email, "Invitation to join a firm on Vidhi",
                               f"{ctx.user.name} has invited you to join {firm} on Vidhi as {body.role}.\n\n"
                               f"Accept within seven days:\n{link}\n\nIf you did not expect this, ignore it.\n"))
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="member.invite", resource_type="invitation",
                 resource_id=inv.id, detail={"role": body.role, "emailed": inv.emailed})
    out = InviteOut.model_validate(inv)
    out.url = None if inv.emailed else link
    return out


@router.delete("/team/invitations/{invitation_id}", status_code=204)
def revoke_invitation(invitation_id: str, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    inv = db.scalar(_pending(db, ctx.tenant_id).where(Invitation.id == invitation_id))
    if inv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    inv.revoked_at = utcnow()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="member.invite.revoke", resource_type="invitation",
                 resource_id=inv.id)


def _open_invitation(db: Session, token: str) -> Invitation:
    inv = db.scalar(select(Invitation).where(
        Invitation.token_hash == accounts.token_hash(token), Invitation.accepted_at.is_(None),
        Invitation.revoked_at.is_(None), Invitation.expires_at > utcnow()))
    if inv is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, BAD_LINK)
    return inv


@router.post("/auth/invitations/lookup")
def look_up_invitation(body: LinkIn, db: Session = Depends(get_db)):
    inv = _open_invitation(db, body.token)
    return {"firm": db.get(Tenant, inv.tenant_id).name, "email": inv.email, "role": inv.role,
            "has_account": db.scalar(select(User.id).where(User.email == inv.email)) is not None}


@router.post("/auth/invitations/accept", response_model=TokenOut)
def accept_invitation(body: InviteAcceptIn, request: Request, response: Response, sent: str | None = Depends(session_token),
                      db: Session = Depends(get_db)):
    """New people choose a password here. People with an account must be signed in to it."""
    inv = _open_invitation(db, body.token)
    user = db.scalar(select(User).where(User.email == inv.email))
    if user is None:
        if not body.name or not body.password:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Enter your name and choose a password")
        user = User(email=inv.email, name=body.name, password_hash=hash_password(body.password),
                    email_verified_at=utcnow() if inv.emailed else None)
        db.add(user)
        db.flush()
    else:
        try:
            ctx = get_ctx(request, sent, db)
        except HTTPException:  # not signed in, or no longer
            ctx = None
        if ctx is None or ctx.user_id != user.id:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                {"code": "sign_in", "message": f"Sign in as {inv.email} to accept this invitation"})
        accounts.end_sessions(db, user.id, only=ctx.session_id)
        if inv.emailed and user.email_verified_at is None:
            user.email_verified_at = utcnow()
    taken = db.execute(update(Invitation).where(Invitation.id == inv.id, Invitation.accepted_at.is_(None)).values(accepted_at=utcnow()))
    if taken.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, BAD_LINK)
    if db.scalar(select(Membership.id).where(Membership.tenant_id == inv.tenant_id, Membership.user_id == user.id)) is None:
        db.add(Membership(tenant_id=inv.tenant_id, user_id=user.id, role=inv.role))
        db.flush()
    token = accounts.start_session(db, user, inv.tenant_id, _client(request))
    audit.record(db, tenant_id=inv.tenant_id, actor_id=user.id, action="member.join", resource_type="user",
                 resource_id=user.id, detail={"role": inv.role, "invited_by": inv.invited_by})
    return _signed_in(request, response, token)


# --- team management -------------------------------------------------------------------


@router.get("/team/policy")
def get_policy(ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    return firm_policy(db, ctx.tenant_id)


@router.patch("/team/policy")
def set_policy(body: PolicyIn, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    if ctx.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an owner can change firm settings")
    changes = body.model_dump(exclude_none=True)
    if changes.get("require_admin_mfa") and not ctx.user.mfa_enabled_at:
        raise HTTPException(status.HTTP_409_CONFLICT, "Set up your own authenticator app first (Account page)")
    tenant = db.get(Tenant, ctx.tenant_id)
    tenant.policy = {**(tenant.policy or {}), **{k: v for k, v in changes.items() if k in POLICY_DEFAULTS}}
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="tenant.policy", resource_type="tenant",
                 resource_id=ctx.tenant_id, detail=changes)
    return firm_policy(db, ctx.tenant_id)


@router.get("/team/members", response_model=list[MemberOut])
def list_members(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.tenant_id == ctx.tenant_id)
    ).all()
    return [MemberOut(user_id=u.id, email=u.email, name=u.name, role=m.role, status=m.status) for m, u in rows]


@router.post("/team/members", response_model=MemberOut, status_code=201)
def add_member(body: MemberIn, ctx: Ctx = Depends(require_tenant_admin), db: Session = Depends(get_db)):
    """Create an account for someone new, with a password the admin passes on. Inviting them is better."""
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Send an invitation instead: this person has to agree to join")
    if not body.password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "New users need an initial password, or send an invitation")
    user = User(email=email, name=body.name, password_hash=hash_password(body.password))
    db.add(user)
    db.flush()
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
    loses_owner = m.role == "owner" and m.status == "active" and (body.role not in (None, "owner") or body.status == "suspended")
    if loses_owner:
        # Lock the owners, so that two of them cannot step down at the same moment.
        owners = db.scalars(select(Membership).where(Membership.tenant_id == ctx.tenant_id, Membership.role == "owner",
                                                     Membership.status == "active").with_for_update()).all()
        if not [o for o in owners if o.user_id != user_id]:
            raise HTTPException(status.HTTP_409_CONFLICT, "A firm needs at least one active owner. Make someone else an owner first.")
    if body.role:
        m.role = body.role
    if body.status:
        m.status = body.status
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="member.update", resource_type="user",
                 resource_id=user_id, detail=body.model_dump(exclude_none=True))
    u = db.get(User, user_id)
    return MemberOut(user_id=u.id, email=u.email, name=u.name, role=m.role, status=m.status)
