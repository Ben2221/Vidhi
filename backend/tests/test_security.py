"""Authentication hardening: throttling, password change, session revocation, suspension."""

from __future__ import annotations

from tests.conftest import Api


def test_login_is_throttled_after_repeated_failures(client, register):
    register()
    bad = {"email": "owner@chambers-a.in", "password": "wrong-password-x"}
    for _ in range(5):
        assert client.post("/api/auth/login", json=bad).status_code == 401
    r = client.post("/api/auth/login", json=bad)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    # Even the right password is refused while throttled.
    ok = {"email": "owner@chambers-a.in", "password": "correct-horse-1"}
    assert client.post("/api/auth/login", json=ok).status_code == 429


def test_successful_login_resets_account_counter(client, register):
    register()
    bad = {"email": "owner@chambers-a.in", "password": "wrong-password-x"}
    ok = {"email": "owner@chambers-a.in", "password": "correct-horse-1"}
    for _ in range(4):
        client.post("/api/auth/login", json=bad)
    assert client.post("/api/auth/login", json=ok).status_code == 200
    for _ in range(4):
        assert client.post("/api/auth/login", json=bad).status_code == 401


def test_password_change_revokes_old_tokens(client, register):
    api = register()
    r = api.post("/api/auth/password", json={"current_password": "wrong-one-123", "new_password": "brand-new-pass-1"})
    assert r.status_code == 400
    r = api.post("/api/auth/password", json={"current_password": "correct-horse-1", "new_password": "brand-new-pass-1"})
    assert r.status_code == 200
    assert api.get("/api/auth/me").status_code == 401  # old session revoked
    fresh = Api(client, r.json()["access_token"])
    assert fresh.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/login", json={"email": "owner@chambers-a.in", "password": "correct-horse-1"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "owner@chambers-a.in", "password": "brand-new-pass-1"}).status_code == 200


def test_suspended_member_loses_access_immediately(client, register):
    owner = register()
    owner.post("/api/team/members", json={"email": "adv@chambers-a.in", "name": "Adv", "role": "advocate", "password": "adv-password-1"})
    tok = client.post("/api/auth/login", json={"email": "adv@chambers-a.in", "password": "adv-password-1"}).json()["access_token"]
    adv = Api(client, tok)
    assert adv.get("/api/matters").status_code == 200
    uid = adv.get("/api/auth/me").json()["id"]
    assert owner.patch(f"/api/team/members/{uid}", json={"status": "suspended"}).status_code == 200
    assert adv.get("/api/matters").status_code == 401
    assert adv.get("/api/auth/me").status_code == 401


def test_password_hashing_cost():
    from tests.conftest import REAL_ITERATIONS

    assert REAL_ITERATIONS >= 210_000  # OWASP minimum for PBKDF2-SHA512; the suite uses less to save time
