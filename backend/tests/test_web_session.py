"""Sessions of the web application: a cookie that scripts cannot read and other sites cannot use."""

from __future__ import annotations

import pytest

WEB = "http://localhost:3000"
ASK = {"X-Vidhi-Session": "cookie", "Origin": WEB}
ME = {"organization": "Chambers W", "name": "W", "email": "w@chambers-w.in", "password": "correct-horse-1"}


def test_cookie_session(client):
    r = client.post("/api/auth/register", json=ME, headers=ASK)
    assert r.json()["access_token"] == ""  # nothing for a script to keep
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/api" in cookie and "Secure" not in cookie  # http in development
    assert client.get("/api/auth/me").json()["email"] == ME["email"]
    # A change needs the web application's own origin.
    assert client.post("/api/matters", json={"title": "A"}, headers={"Origin": WEB}).status_code == 201
    for headers in ({}, {"Origin": "https://evil.example"}, {"Origin": "null"}):
        assert client.post("/api/matters", json={"title": "B"}, headers=headers).status_code == 403, headers
    assert len(client.get("/api/matters").json()) == 1

    kept = client.cookies.get("vidhi_session")
    r = client.post("/api/auth/logout", headers={"Origin": WEB})
    assert r.status_code == 204 and client.cookies.get("vidhi_session") is None
    client.cookies.set("vidhi_session", kept)
    assert client.get("/api/auth/me").status_code == 401


def test_secure_cookie_over_https(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "public_api_url", "https://api.vidhi.example/v1/api")
    cookie = client.post("/api/auth/register", json=ME, headers=ASK).headers["set-cookie"]
    assert "Secure" in cookie and "Path=/v1/api" in cookie


def test_other_origins_are_not_let_in(client, monkeypatch):
    from app import config

    r = client.options("/api/auth/login", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST",
                                                   "Access-Control-Request-Headers": "x-vidhi-session"})
    assert "access-control-allow-origin" not in r.headers
    monkeypatch.setenv("VIDHI_CORS_ORIGINS", "*")
    config.get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="must name each web address"):
        config.get_settings()


def test_invitation_with_an_old_cookie_asks_to_sign_in(client, register):
    register("w@chambers-w.in", "Chambers W")
    owner = register()
    token = owner.post("/api/team/invitations", json={"email": "w@chambers-w.in", "role": "staff"}).json()["url"].split("token=")[1]
    client.cookies.set("vidhi_session", "stale")
    r = client.post("/api/auth/invitations/accept", json={"token": token}, headers=ASK)
    assert r.status_code == 401 and r.json()["detail"]["code"] == "sign_in"
