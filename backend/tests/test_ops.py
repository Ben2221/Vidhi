"""Operations: shared login throttling in Redis, readiness, metrics, access log, security headers."""

from __future__ import annotations

import logging

import fakeredis
import pytest

from app import config, metrics, ratelimit


@pytest.fixture
def redis_backend(monkeypatch):
    server = fakeredis.FakeServer()
    monkeypatch.setenv("VIDHI_REDIS_URL", "redis://fake:6379/0")
    config.get_settings.cache_clear()
    ratelimit.set_redis_client(fakeredis.FakeRedis(server=server))
    return server


def test_redis_windows_are_shared_between_instances(redis_backend):
    a = ratelimit.RedisWindow(fakeredis.FakeRedis(server=redis_backend), "account", 3, 60)
    b = ratelimit.RedisWindow(fakeredis.FakeRedis(server=redis_backend), "account", 3, 60)
    for _ in range(3):
        a.hit("someone@chambers-a.in")
    assert 0 < b.blocked_for("someone@chambers-a.in") <= 60  # the other instance sees the failures
    keys = [k.decode() for k in fakeredis.FakeRedis(server=redis_backend).keys("*")]
    assert keys and not any("chambers-a" in k for k in keys)  # e-mails are hashed
    b.clear("someone@chambers-a.in")
    assert a.blocked_for("someone@chambers-a.in") == 0


def test_login_throttling_uses_redis(client, register, redis_backend):
    register()
    bad = {"email": "owner@chambers-a.in", "password": "wrong-password-x"}
    for _ in range(5):
        assert client.post("/api/auth/login", json=bad).status_code == 401
    assert isinstance(ratelimit.account(), ratelimit.RedisWindow)
    assert client.post("/api/auth/login", json=bad).status_code == 429
    # A fresh process (new in-memory state) still sees the shared limit.
    ratelimit.set_redis_client(fakeredis.FakeRedis(server=redis_backend))
    assert client.post("/api/auth/login", json=bad).status_code == 429


class Broken:
    def pipeline(self):
        raise ConnectionError("down")

    def delete(self, *_):
        raise ConnectionError("down")

    def ping(self):
        raise ConnectionError("down")

    def scan_iter(self, *_):
        raise ConnectionError("down")


def test_redis_outage_fails_open_and_is_counted(client, register, monkeypatch):
    register()
    monkeypatch.setenv("VIDHI_REDIS_URL", "redis://down:6379/0")
    config.get_settings.cache_clear()
    ratelimit.set_redis_client(Broken())
    ok = {"email": "owner@chambers-a.in", "password": "correct-horse-1"}
    assert client.post("/api/auth/login", json=ok).status_code == 200
    assert ratelimit.metrics.ratelimit_errors._v[()] >= 1
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["checks"]["redis"] == "failed: ConnectionError"


def test_ready_and_health(client):
    assert client.get("/health").json() == {"status": "ok"}
    r = client.get("/ready")
    assert r.status_code == 200, r.text
    assert r.json()["checks"] == {"database": "ok", "migrations": "ok", "storage": "ok", "redis": "not configured"}


def test_metrics_need_token_and_use_route_templates(client, register, monkeypatch):
    api = register()
    m = api.post("/api/matters", json={"title": "Metrics matter"}).json()
    api.get(f"/api/matters/{m['id']}")
    url = api.post("/api/calendar/feed", json={}).json()["url"]
    secret = url.rsplit("/", 1)[1].removesuffix(".ics")
    client.get(url[url.index("/api/"):])

    assert client.get("/metrics").status_code == 404  # disabled without a token
    monkeypatch.setenv("VIDHI_METRICS_TOKEN", "scrape-token-123")
    config.get_settings.cache_clear()
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    body = client.get("/metrics", headers={"Authorization": "Bearer scrape-token-123"}).text
    assert 'vidhi_http_requests_total{method="GET",route="/api/matters/{matter_id}",status="200"} 1' in body
    assert 'route="/api/calendar/feed/{token}.ics"' in body
    assert m["id"] not in body and secret not in body
    assert 'vidhi_logins_total' in body and 'vidhi_documents{status="queued"} 0' in body
    assert "vidhi_http_request_duration_seconds_bucket" in body


def test_access_log_never_contains_feed_secret(client, register, caplog):
    api = register()
    url = api.post("/api/calendar/feed", json={}).json()["url"]
    secret = url.rsplit("/", 1)[1].removesuffix(".ics")
    with caplog.at_level(logging.INFO, logger="vidhi.access"):
        client.get(url[url.index("/api/"):])
    lines = [r.getMessage() for r in caplog.records if r.name == "vidhi.access"]
    assert any("/api/calendar/feed/{token}.ics 200" in line for line in lines)
    assert not any(secret in line for line in lines)


def test_json_log_format_and_security_headers(client):
    from app.ops import JsonFormatter

    rec = logging.LogRecord("vidhi.access", logging.INFO, __file__, 1, "GET %s", ("/x",), None)
    rec.status = 200
    import json

    out = json.loads(JsonFormatter().format(rec))
    assert out["msg"] == "GET /x" and out["status"] == 200 and out["level"] == "INFO"

    r = client.get("/health")
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Referrer-Policy"] == "no-referrer"
    assert "default-src 'none'" in r.headers["Content-Security-Policy"] and r.headers["X-Correlation-ID"]
    assert "Content-Security-Policy" not in client.get("/docs").headers


def test_ai_runs_are_counted(register, case_pdf, ingest):
    api = register()
    m = api.post("/api/matters", json={"title": "Count"}).json()
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")})
    ingest()
    api.post(f"/api/matters/{m['id']}/ask", json={"question": "When was the legal notice sent?"})
    assert sum(v for (wf, _), v in metrics.ai_requests._v.items() if wf == "matter_qa") == 1
