"""Roles and accounts (audit findings S4, S8, S9, S10, S11, S13, T7)."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest

from app import accounts, mailer, totp
from app.models import AuditEvent, Membership, User, UserSession, UserToken, utcnow

from .conftest import Api
from .test_phase1_fixes import _matter, _upload

PW = "correct-horse-1"


class Outbox:
    def __init__(self):
        self.sent: list[mailer.Mail] = []

    def send(self, mail):
        self.sent.append(mail)

    def token(self, to: str) -> str:
        body = next(m.body for m in reversed(self.sent) if m.to == to)
        return re.search(r"#token=(\S+)", body).group(1)


@pytest.fixture
def outbox():
    box = Outbox()
    mailer.set_mailer(box)
    yield box
    mailer.set_mailer(None)


def _login(client, email, password=PW, code=None):
    return client.post("/api/auth/login", json={"email": email, "password": password, "code": code})


def _member(client, owner, role, email=None):
    email = email or f"{role}@chambers-a.in"
    assert owner.post("/api/team/members", json={"email": email, "name": role, "role": role, "password": PW}).status_code == 201
    return Api(client, _login(client, email).json()["access_token"])


def _share(owner, mid, email, permission):
    assert owner.post(f"/api/matters/{mid}/access", json={"email": email, "permission": permission}).status_code == 201


def _db():
    from app.db import session_factory

    return session_factory()()


# --- S8: who may approve ----------------------------------------------------------------------


def test_staff_prepare_and_lawyers_approve(client, register, case_pdf, ingest):
    owner = register()
    mid = _matter(owner)
    _upload(owner, mid, case_pdf)
    ingest()
    owner.post(f"/api/matters/{mid}/chronology/generate")
    staff, advocate = _member(client, owner, "staff"), _member(client, owner, "advocate")
    _share(owner, mid, "staff@chambers-a.in", "edit")
    _share(owner, mid, "advocate@chambers-a.in", "edit")
    e = owner.get(f"/api/matters/{mid}/events").json()[0]
    url = f"/api/matters/{mid}/events/{e['id']}"
    assert staff.patch(url, json={"review_status": "approved"}).status_code == 403
    assert staff.patch(url, json={"review_status": "rejected"}).status_code == 403
    assert advocate.patch(url, json={"review_status": "approved"}).status_code == 200
    # A change by staff to an approved event needs approval again.
    assert staff.patch(url, json={"description": "Reworded by the clerk"}).json()["review_status"] == "suggested"
    mine = staff.post(f"/api/matters/{mid}/events", json={"date_text": "2 June 2021", "description": "Delivery"}).json()
    assert mine["review_status"] == "suggested"
    assert advocate.get("/api/auth/me").json()["can_approve"] and not staff.get("/api/auth/me").json()["can_approve"]


def test_staff_cannot_confirm_a_scanned_hearing_date(client, register, pdf, ingest):
    owner = register()
    mid = _matter(owner)
    _upload(owner, mid, pdf(["ORDER\nThe matter is adjourned. List the matter on 14.03.2031."]), "order.pdf")
    ingest()
    staff = _member(client, owner, "staff")
    _share(owner, mid, "staff@chambers-a.in", "edit")
    t = staff.post(f"/api/matters/{mid}/hearings/scan").json()[0]
    assert staff.patch(f"/api/matters/{mid}/tasks/{t['id']}", json={"review_status": "approved"}).status_code == 403
    # A date staff type in themselves goes straight to the diary, as a clerk's entry always has.
    own = staff.post(f"/api/matters/{mid}/tasks", json={"kind": "hearing", "title": "Hearing", "due_date": "2031-04-01"}).json()
    assert own["review_status"] == "approved"


def test_any_edit_to_an_approved_draft_withdraws_approval(client, register, case_pdf, ingest):
    owner = register()
    mid = _matter(owner)
    d = owner.post(f"/api/matters/{mid}/drafts/list-of-dates", json={}).json()
    url = f"/api/drafts/{d['id']}"
    assert owner.patch(url, json={"status": "approved"}).json()["status"] == "approved"
    assert owner.patch(url, json={"title": d["title"]}).json()["status"] == "approved"  # nothing changed
    assert owner.patch(url, json={"title": "Renamed"}).json()["status"] == "draft"
    staff = _member(client, owner, "staff")
    _share(owner, mid, "staff@chambers-a.in", "edit")
    assert staff.patch(url, json={"status": "approved"}).status_code == 403


# --- S9: view-only access --------------------------------------------------------------------------


def test_viewers_cannot_add_drafts_or_export_the_matter(client, register, case_pdf, ingest):
    owner = register()
    mid = _matter(owner)
    _upload(owner, mid, case_pdf)
    ingest()
    viewer = _member(client, owner, "advocate")
    _share(owner, mid, "advocate@chambers-a.in", "view")
    assert viewer.post("/api/research/notes", json={"question": "limitation for suits", "matter_id": mid}).status_code == 403
    assert viewer.get(f"/api/matters/{mid}/export").status_code == 403
    assert viewer.patch("/api/team/policy", json={"viewers_can_export": True}).status_code == 403
    assert owner.patch("/api/team/policy", json={"viewers_can_export": True}).json()["viewers_can_export"] is True
    assert viewer.get(f"/api/matters/{mid}/export").status_code == 200


# --- S10, S11: joining, switching and leaving firms ----------------------------------------------------


def test_people_join_another_firm_only_by_accepting(client, register):
    a, b = register(), register("other@chambers-b.in", "Chambers B")
    r = a.post("/api/team/members", json={"email": "other@chambers-b.in", "name": "x", "role": "advocate", "password": PW})
    assert r.status_code == 409 and "invitation" in r.text
    inv = a.post("/api/team/invitations", json={"email": "Other@chambers-b.in", "role": "advocate"}).json()
    assert inv["emailed"] is False and "/invite#token=" in inv["url"]
    assert len(a.get("/api/team/members").json()) == 1  # nothing about them is shown yet
    assert a.get("/api/team/invitations").json()[0]["url"] is None
    token = inv["url"].split("#token=")[1]
    look = client.post("/api/auth/invitations/lookup", json={"token": token}).json()
    assert look == {"firm": "Chambers A", "email": "other@chambers-b.in", "role": "advocate", "has_account": True}
    # Holding the link is not enough: they must be signed in to that account.
    for who in (None, a):
        r = who.post("/api/auth/invitations/accept", json={"token": token}) if who else client.post(
            "/api/auth/invitations/accept", json={"token": token, "name": "Thief", "password": "another-pass-1"})
        assert r.status_code == 401 and r.json()["detail"]["code"] == "sign_in"
    joined = Api(client, b.post("/api/auth/invitations/accept", json={"token": token}).json()["access_token"])
    assert joined.get("/api/auth/me").json()["tenant_name"] == "Chambers A"
    assert client.post("/api/auth/invitations/lookup", json={"token": token}).status_code == 400  # works once


def test_new_person_accepts_with_a_password_and_revoked_links_fail(client, register, outbox):
    owner = register()
    inv = owner.post("/api/team/invitations", json={"email": "new@chambers-a.in", "role": "staff"}).json()
    assert inv["emailed"] is True and inv["url"] is None
    token = outbox.token("new@chambers-a.in")
    assert client.post("/api/auth/invitations/accept", json={"token": token}).status_code == 400
    r = client.post("/api/auth/invitations/accept", json={"token": token, "name": "New", "password": PW})
    me = Api(client, r.json()["access_token"]).get("/api/auth/me").json()
    assert me["role"] == "staff" and me["email_verified"] is True
    inv2 = owner.post("/api/team/invitations", json={"email": "late@chambers-a.in"}).json()
    assert owner.delete(f"/api/team/invitations/{inv2['id']}").status_code == 204
    r = client.post("/api/auth/invitations/lookup", json={"token": outbox.token("late@chambers-a.in")})
    assert r.status_code == 400


def test_firm_switcher(client, register):
    a, b = register(), register("other@chambers-b.in", "Chambers B")
    _matter(a, "Only in A")
    url = a.post("/api/team/invitations", json={"email": "other@chambers-b.in"}).json()["url"]
    in_a = Api(client, b.post("/api/auth/invitations/accept", json={"token": url.split("=")[1]}).json()["access_token"])
    firms = {f["name"]: f for f in in_a.get("/api/auth/firms").json()}
    assert set(firms) == {"Chambers A", "Chambers B"} and firms["Chambers A"]["current"]
    back = Api(client, in_a.post("/api/auth/switch", json={"tenant_id": firms["Chambers B"]["tenant_id"]}).json()["access_token"])
    assert back.get("/api/auth/me").json()["tenant_name"] == "Chambers B"
    assert in_a.get("/api/auth/me").status_code == 401  # the old session is over
    # The next sign-in opens the firm used last.
    again = Api(client, _login(client, "other@chambers-b.in").json()["access_token"])
    assert again.get("/api/auth/me").json()["tenant_name"] == "Chambers B"
    assert a.post("/api/auth/switch", json={"tenant_id": firms["Chambers B"]["tenant_id"]}).status_code == 404


def test_a_firm_always_keeps_an_owner(client, register):
    owner = register()
    uid = owner.get("/api/auth/me").json()["id"]
    for change in ({"role": "advocate"}, {"status": "suspended"}):
        assert owner.patch(f"/api/team/members/{uid}", json=change).status_code == 409
    _member(client, owner, "admin")
    other = next(m for m in owner.get("/api/team/members").json() if m["role"] == "admin")
    assert owner.patch(f"/api/team/members/{other['user_id']}", json={"role": "owner"}).status_code == 200
    assert owner.patch(f"/api/team/members/{uid}", json={"role": "advocate"}).status_code == 200


# --- S4: sessions, reset, second factor ----------------------------------------------------------------------


def test_signing_out_ends_the_session(client, register):
    api = register()
    second = Api(client, _login(client, "owner@chambers-a.in").json()["access_token"])
    assert len(api.get("/api/auth/sessions").json()) == 2
    assert api.post("/api/auth/logout").status_code == 204
    assert api.get("/api/auth/me").status_code == 401 and second.get("/api/auth/me").status_code == 200
    third = Api(client, _login(client, "owner@chambers-a.in").json()["access_token"])
    assert second.delete("/api/auth/sessions").status_code == 204
    assert third.get("/api/auth/me").status_code == 401 and second.get("/api/auth/me").status_code == 200


def test_idle_and_old_sessions_end(client, register):
    api = register()
    for field, value in (("last_seen_at", utcnow() - timedelta(minutes=121)), ("expires_at", utcnow() - timedelta(seconds=1))):
        api = Api(client, _login(client, "owner@chambers-a.in").json()["access_token"])
        assert api.get("/api/auth/me").status_code == 200
        with _db() as db:
            for s in db.query(UserSession):
                setattr(s, field, value)
            db.commit()
        assert api.get("/api/auth/me").status_code == 401


def test_password_reset(client, register, outbox):
    api = register()
    known = client.post("/api/auth/password/forgot", json={"email": "owner@chambers-a.in"})
    unknown = client.post("/api/auth/password/forgot", json={"email": "nobody@example.in"})
    assert known.status_code == unknown.status_code == 202 and known.json() == unknown.json()
    assert [m.to for m in outbox.sent if "Reset" in m.subject] == ["owner@chambers-a.in"]
    token = outbox.token("owner@chambers-a.in")
    with _db() as db:
        assert not db.query(UserToken).filter(UserToken.token_hash == token).count()  # only a hash is stored
    body = {"token": token, "new_password": "brand-new-pass-1"}
    assert client.post("/api/auth/password/reset", json=body).status_code == 204
    assert client.post("/api/auth/password/reset", json=body).status_code == 400
    assert api.get("/api/auth/me").status_code == 401
    assert _login(client, "owner@chambers-a.in").status_code == 401
    assert _login(client, "owner@chambers-a.in", "brand-new-pass-1").status_code == 200


def test_reset_links_expire_are_replaced_and_are_throttled(client, register, outbox):
    register()
    ask = lambda: client.post("/api/auth/password/forgot", json={"email": "owner@chambers-a.in"})  # noqa: E731
    ask()
    first = outbox.token("owner@chambers-a.in")
    ask()
    second = outbox.token("owner@chambers-a.in")
    assert client.post("/api/auth/password/reset", json={"token": first, "new_password": "brand-new-pass-1"}).status_code == 400
    with _db() as db:
        db.query(UserToken).update({"expires_at": utcnow() - timedelta(minutes=1)})
        db.commit()
    assert client.post("/api/auth/password/reset", json={"token": second, "new_password": "brand-new-pass-1"}).status_code == 400
    ask()
    assert ask().status_code == 429


def test_reset_without_email_says_so(client, register, capsys):
    register()
    assert client.post("/api/auth/password/forgot", json={"email": "owner@chambers-a.in"}).status_code == 503
    assert accounts.main(["reset-link", "owner@chambers-a.in"]) == 0
    token = capsys.readouterr().out.split("#token=")[1].strip()
    assert client.post("/api/auth/password/reset", json={"token": token, "new_password": "brand-new-pass-1"}).status_code == 204


def test_email_confirmation(client, register, outbox, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("VIDHI_MAIL_BACKEND", "log")
    monkeypatch.setenv("VIDHI_REQUIRE_VERIFIED_EMAIL", "true")
    get_settings.cache_clear()
    api = register()
    r = api.get("/api/matters")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "verify_email"
    assert api.get("/api/auth/me").json()["email_verified"] is False
    assert client.post("/api/auth/verify", json={"token": outbox.token("owner@chambers-a.in")}).status_code == 204
    assert api.get("/api/matters").status_code == 200


def test_totp_matches_the_published_vectors():
    import base64

    secret = base64.b32encode(b"12345678901234567890").decode()
    for t, code in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")):  # RFC 6238 B
        assert totp.code_at(secret, t // 30) == code
    assert totp.matching_step(secret, "287082", now=59 + 30) == 1 and totp.matching_step(secret, "287082", now=59 + 90) is None


def _enable_mfa(api, monkeypatch, at=1_000_000):
    monkeypatch.setattr(totp.time, "time", lambda: at)
    setup = api.post("/api/auth/mfa/setup", json={"password": PW}).json()
    r = api.post("/api/auth/mfa/enable", json={"code": totp.code_at(setup["secret"], at // 30)})
    assert r.status_code == 200, r.text
    return setup["secret"], r.json()["recovery_codes"]


def test_second_factor(client, register, monkeypatch):
    api = register()
    assert api.post("/api/auth/mfa/setup", json={"password": "wrong"}).status_code == 400
    secret, codes = _enable_mfa(api, monkeypatch)
    email = "owner@chambers-a.in"
    with _db() as db:
        u = db.query(User).one()
        assert secret not in u.mfa_secret and codes[0].replace("-", "") not in str(u.mfa_recovery)
    r = _login(client, email)
    assert r.status_code == 401 and r.json()["detail"]["code"] == "mfa_required"
    used = totp.code_at(secret, 1_000_000 // 30)
    assert _login(client, email, code=used).status_code == 401  # the code that switched it on cannot be replayed
    monkeypatch.setattr(totp.time, "time", lambda: 1_000_060)
    assert _login(client, email, code=totp.code_at(secret, 1_000_060 // 30)).status_code == 200
    assert _login(client, email, code=codes[0]).status_code == 200
    assert _login(client, email, code=codes[0]).status_code == 401
    assert api.post("/api/auth/mfa/disable", json={"password": PW, "code": "000000"}).status_code == 400
    assert api.post("/api/auth/mfa/disable", json={"password": PW, "code": codes[1]}).status_code == 204
    assert _login(client, email).status_code == 200


def test_wrong_codes_are_throttled(client, register, monkeypatch):
    _enable_mfa(register(), monkeypatch)
    for _ in range(5):
        assert _login(client, "owner@chambers-a.in", code="000000").status_code == 401
    assert _login(client, "owner@chambers-a.in", code="000000").status_code == 429


def test_firm_can_require_a_second_factor_for_admins(client, register, monkeypatch):
    owner = register()
    assert owner.patch("/api/team/policy", json={"require_admin_mfa": True}).status_code == 409  # own app first
    _enable_mfa(owner, monkeypatch)
    assert owner.patch("/api/team/policy", json={"require_admin_mfa": True}).status_code == 200
    admin, advocate = _member(client, owner, "admin"), _member(client, owner, "advocate")
    r = admin.get("/api/matters")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_setup"
    assert advocate.get("/api/matters").status_code == 200
    _enable_mfa(admin, monkeypatch)
    assert admin.get("/api/matters").status_code == 200


# --- S13, T7 --------------------------------------------------------------------------------------------------


def test_unknown_accounts_cost_the_same_work(client, register, monkeypatch):
    from app import security

    register()
    calls = []
    real = security.hashlib.pbkdf2_hmac
    monkeypatch.setattr(security.hashlib, "pbkdf2_hmac", lambda *a: calls.append(a[3]) or real(*a))
    _login(client, "owner@chambers-a.in", "wrong-password")
    _login(client, "nobody@example.in", "wrong-password")
    assert len(calls) == 2 and calls[0] == calls[1]


def test_registration_is_throttled(client):
    def reg(i):
        return client.post("/api/auth/register", json={"organization": "Firm", "name": "N", "email": "same@example.in", "password": PW})

    codes = [reg(i).status_code for i in range(11)]
    assert codes == [201] + [409] * 9 + [429]


def test_new_tasks_are_audited_with_their_id(register):
    api = register()
    mid = _matter(api)
    t = api.post(f"/api/matters/{mid}/tasks", json={"title": "File reply"}).json()
    with _db() as db:
        assert db.query(AuditEvent).filter(AuditEvent.action == "task.create").one().resource_id == t["id"]
        assert db.query(Membership).count() == 1
