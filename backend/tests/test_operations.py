"""Phase 8: seals on the audit log, retention and erasure, backup and restore, tracing."""

from __future__ import annotations

import os
import urllib.error
import urllib.request
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update

from app import audit_seal, backup, retention
from app.config import get_settings
from app.models import AIExecution, AuditEvent, AuditSealedEvent, Conversation, Document, Job, Matter, Tenant, User, UserSession, utcnow
from app.storage import get_store

from .test_accounts import _db, _member, _share
from .test_ai_workflows import _setup

POSTGRES = os.environ.get("VIDHI_TEST_DATABASE_URL")


def _as_owner(sql: str, **values) -> None:
    """What someone with full rights on the database could do."""
    from sqlalchemy import create_engine

    engine = create_engine(POSTGRES or get_settings().database_url)
    with engine.begin() as c:
        c.execute(text(sql), values)
    engine.dispose()


# --- audit log --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def sealed(register, case_pdf, ingest):
    api = register()
    _setup(api, case_pdf, ingest)
    assert audit_seal.seal_due() >= 3 and audit_seal.seal_due() == 0
    api.post("/api/matters", json={"title": "Second"})
    assert audit_seal.seal_due() == 1
    db = _db()
    assert audit_seal.verify(db) == []
    yield api, db
    db.close()


def _event(db, action):
    return db.scalar(select(AuditEvent.id).where(AuditEvent.action == action))


def test_a_changed_or_removed_event_is_found(sealed):
    api, db = sealed
    upload, created = _event(db, "document.upload"), _event(db, "tenant.create")
    db.rollback()
    _as_owner("UPDATE audit_events SET actor_id = 'someone-else' WHERE id = :i", i=upload)
    assert audit_seal.verify(db) == [f"Event {upload} was changed (seal 1)"]
    _as_owner("DELETE FROM audit_events WHERE id = :i", i=created)
    assert f"Event {created} was removed (seal 1)" in audit_seal.verify(db)
    # Removing the entry in the seal as well breaks the seal.
    _as_owner("DELETE FROM audit_sealed_events WHERE event_id = :i", i=created)
    assert "Seal 1 does not match its contents" in audit_seal.verify(db)


def test_an_event_slipped_in_later_and_a_shortened_log_are_found(sealed):
    api, db = sealed
    last = db.scalar(text("SELECT digest FROM audit_seals WHERE number = 2"))
    db.add(AuditEvent(action="document.view", resource_type="document", created_at=utcnow() - timedelta(days=3)))
    db.commit()
    audit_seal.seal_due()
    assert any("entered the log later (seal 3)" in p for p in audit_seal.verify(db))
    assert not any("expected" in p for p in audit_seal.verify(db, f"2:{last}"))
    db.rollback()
    for n in (3, 2):
        _as_owner("DELETE FROM audit_events WHERE id IN (SELECT event_id FROM audit_sealed_events WHERE seal_number = :n)", n=n)
        _as_owner("DELETE FROM audit_sealed_events WHERE seal_number = :n", n=n)
        _as_owner("DELETE FROM audit_seals WHERE number = :n", n=n)
    assert audit_seal.verify(db) == []  # a shorter chain is still a chain
    assert "cut off or rebuilt" in audit_seal.verify(db, f"2:{last}")[0]  # unless the last seal is known


def test_another_key_is_not_mistaken_for_tampering(sealed, monkeypatch):
    _, db = sealed
    monkeypatch.setattr(get_settings(), "audit_key", "k" * 40)
    assert audit_seal.verify(db) == ["Seal 1 was made with another key. Set VIDHI_AUDIT_KEY to the key in use at that time"]


def test_command_line(sealed, capsys):
    assert audit_seal.main(["verify"]) == 0
    assert "matches its 2 seals" in capsys.readouterr().out


def test_views_are_logged_but_not_shown_as_activity(register, case_pdf, ingest):
    api = register()
    m, d = _setup(api, case_pdf, ingest)
    api.get(f"/api/matters/{m['id']}/documents/{d['id']}/pages")
    seen = [e for e in api.get("/api/admin/audit", params={"action": "document.view"}).json()]
    assert [e["resource_id"] for e in seen] == [d["id"]]
    assert not any(e["action"].endswith(".view") for e in api.get(f"/api/matters/{m['id']}/activity").json())


# --- keeping and erasing -------------------------------------------------------------------------------------------------------------


def test_history_is_cleared_only_if_the_firm_asks(register, case_pdf, ingest):
    api = register()
    m, _ = _setup(api, case_pdf, ingest)
    base = f"/api/matters/{m['id']}"
    talk = api.post(f"{base}/conversations", json={"title": "Dates"}).json()["id"]
    api.post(f"{base}/ask", json={"question": "When were the goods delivered at Okhla?", "conversation_id": talk})
    assert api.patch("/api/team/policy", json={"ai_history_days": 7}).status_code == 422
    retention.run_due()
    assert len(api.get(f"{base}/conversations/{talk}").json()["turns"]) == 1
    assert api.patch("/api/team/policy", json={"ai_history_days": 365}).json()["ai_history_days"] == 365
    retention.run_due()  # not old enough
    assert api.get(f"{base}/conversations/{talk}").status_code == 200
    db = _db()
    db.execute(update(AIExecution).values(created_at=utcnow() - timedelta(days=400)))
    db.execute(update(Conversation).values(updated_at=utcnow() - timedelta(days=400)))
    db.commit()
    api.put(f"/api/admin/{base[5:]}/hold", json={"reason": "Appeal"})
    retention.run_due()
    assert api.get(f"{base}/conversations/{talk}").json()["turns"]  # a hold stops the timer
    api.put(f"/api/admin/{base[5:]}/hold", json={"reason": None})
    retention.run_due()
    assert db.query(Conversation).count() == 0
    run = db.scalar(select(AIExecution).where(AIExecution.workflow == "matter_qa"))
    assert run.query is None and "goods" not in str(run.output) and run.validation["citations_total"] and run.retrieved_source_ids
    assert db.scalar(select(AuditEvent.detail).where(AuditEvent.action == "retention.ai_history")) == {"conversations": 1, "ai_records": 1}
    assert db.query(Matter).count() == 1 and db.query(Document).count() == 1  # client files are not touched
    db.close()


def test_closed_matters_are_listed_and_a_hold_stops_deletion(client, register, case_pdf, ingest):
    owner = register()
    m, d = _setup(owner, case_pdf, ingest)
    base = f"/api/matters/{m['id']}"
    _member(client, owner, "advocate")
    _share(owner, m["id"], "advocate@chambers-a.in", "owner")
    owner.patch("/api/team/policy", json={"closed_matter_days": 30})
    owner.patch(base, json={"status": "closed"})
    assert owner.get("/api/admin/retention").json() == {"due": [], "on_hold": []}
    db = _db()
    db.get(Matter, m["id"]).closed_at = utcnow() - timedelta(days=31)
    db.commit()
    assert [x["id"] for x in owner.get("/api/admin/retention").json()["due"]] == [m["id"]]

    advocate = _member(client, owner, "admin", "second@chambers-a.in")
    assert advocate.put(f"/api/admin/matters/{m['id']}/hold", json={"reason": "Appeal is possible"}).json()["hold_reason"]
    draft = owner.post(f"{base}/drafts/list-of-dates", json={}).json()["id"]
    for url in (base, f"{base}/documents/{d['id']}", f"/api/drafts/{draft}"):
        assert owner.delete(url).status_code == 409, url
    owner.put(f"/api/admin/matters/{m['id']}/hold", json={"reason": None})
    assert owner.delete(base).status_code == 204
    db.close()


def test_a_firm_is_erased_with_its_files_and_nobody_else_is(client, register, case_pdf, ingest):
    a, b = register(), register("adv@chambers-b.in", "Chambers B")
    ma, _ = _setup(a, case_pdf, ingest)
    mb, _ = _setup(b, case_pdf, ingest)
    staff = _member(client, a, "staff")
    firm = a.get("/api/auth/me").json()["tenant_id"]
    db = _db()
    before = {k for k, _ in get_store().list()}
    with pytest.raises(retention.Refused):
        retention.delete_firm(db, firm, "Chambers")  # not the exact name
    a.put(f"/api/admin/matters/{ma['id']}/hold", json={"reason": "Under appeal"})
    with pytest.raises(retention.Refused, match="on hold"):
        retention.delete_firm(db, firm, "Chambers A")
    a.put(f"/api/admin/matters/{ma['id']}/hold", json={"reason": None})
    assert retention.main(["delete-firm", firm, "--name", "Chambers A"]) == 0
    db.expire_all()
    assert db.get(Tenant, firm) is None and db.scalars(select(User.email)).all() == ["adv@chambers-b.in"]
    left = {k for k, _ in get_store().list()}
    assert len(before) == 2 and len(left) == 1 and firm not in next(iter(left))
    assert a.get("/api/auth/me").status_code == staff.get("/api/auth/me").status_code == 401
    assert b.get(f"/api/matters/{mb['id']}").status_code == 200
    assert db.scalar(select(AuditEvent.detail).where(AuditEvent.action == "retention.delete_firm")) == {"matters": 1, "files": 1, "accounts": 2}
    db.close()


def test_a_person_is_erased_and_their_work_stays(client, register, case_pdf, ingest):
    owner = register()
    m, d = _setup(owner, case_pdf, ingest)
    staff = _member(client, owner, "staff")
    _share(owner, m["id"], "staff@chambers-a.in", "edit")
    staff.post(f"/api/matters/{m['id']}/notes", json={"text": "Called the client"})
    db = _db()
    with pytest.raises(retention.Refused, match="only owner"):
        retention.erase_user(db, "owner@chambers-a.in")
    db.rollback()
    retention.erase_user(db, "staff@chambers-a.in")
    assert staff.get("/api/auth/me").status_code == 401
    assert owner.get(f"/api/matters/{m['id']}/notes").json()[0]["author_name"] == "Former member"
    assert not db.scalar(select(User.id).where(User.email.like("staff%")))
    assert client.post("/api/auth/login", json={"email": "staff@chambers-a.in", "password": "another-pass-1"}).status_code == 401
    db.close()


def test_files_without_a_record_are_listed(register, case_pdf, ingest):
    _setup(register(), case_pdf, ingest)
    get_store().put("tenants/x/originals/aa/left-behind.pdf", b"x")
    db = _db()
    assert retention.orphans(db) == []  # it may still be arriving
    assert retention.orphans(db, timedelta(seconds=-5)) == ["tenants/x/originals/aa/left-behind.pdf"]
    db.close()


def test_spent_sessions_go(register):
    register()
    retention.run_due()
    db = _db()
    assert db.query(UserSession).count() == 1
    retention.run_due(utcnow() + timedelta(days=100))
    assert db.query(UserSession).count() == 0
    db.close()


# --- backup --------------------------------------------------------------------------------------------------------------------------


def _new_place(monkeypatch, tmp_path, url):
    from app import db, storage

    monkeypatch.setenv("VIDHI_DATABASE_URL", url)
    monkeypatch.setenv("VIDHI_STORAGE_DIR", str(tmp_path / "restored-objects"))
    get_settings.cache_clear()
    db.reset_engine()
    storage.reset_store()


def _pg_tools() -> bool:
    import shutil

    folder = os.environ.get("VIDHI_PG_BIN")
    return bool(shutil.which("pg_dump", path=folder) if folder else shutil.which("pg_dump"))


@pytest.mark.skipif(bool(POSTGRES) and not _pg_tools(), reason="needs pg_dump; set VIDHI_PG_BIN")
def test_backup_is_checked_and_restores_everything(client, register, case_pdf, ingest, monkeypatch, tmp_path):
    api = register()
    m, d = _setup(api, case_pdf, ingest)
    original = api.get(f"/api/matters/{m['id']}/documents/{d['id']}/original").content
    audit_seal.seal_due()
    if POSTGRES:
        with pytest.raises(backup.BackupError, match="row-level security"):
            backup.create(tmp_path)
        monkeypatch.setenv("VIDHI_DATABASE_URL", POSTGRES)
        get_settings.cache_clear()
        from app import db as database
        database.reset_engine()
    assert backup.main(["create", str(tmp_path)]) == 0
    folder = next(tmp_path.glob("vidhi-*"))
    assert backup.main(["check", str(folder)]) == 0
    assert backup.main(["restore", str(folder)]) == 1  # never over a live system

    if POSTGRES:
        from sqlalchemy import make_url

        name = make_url(POSTGRES).database + "_restore"
        admin = make_url(POSTGRES).set(database="postgres").render_as_string(hide_password=False)
        from sqlalchemy import create_engine
        engine = create_engine(admin, isolation_level="AUTOCOMMIT")
        with engine.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {name}"))
            c.execute(text(f"CREATE DATABASE {name}"))
        url = make_url(POSTGRES).set(database=name).render_as_string(hide_password=False)
    else:
        url = f"sqlite:///{(tmp_path / 'restored.db').as_posix()}"
    _new_place(monkeypatch, tmp_path, url)
    try:
        result = backup.restore(folder)
        assert result["files_bad"] == [] and result["audit_problems"] == [] and (result["matters"], result["documents"], result["files"]) == (1, 1, 1)
        # The same person, signed in with the same session, finds the same file.
        assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}/original").content == original
        if POSTGRES:
            with _db() as db:
                assert db.scalar(text("SELECT count(*) FROM pg_policies")) >= 25  # the locks came back too
    finally:
        from app import db as database
        database.reset_engine()
        if POSTGRES:
            with engine.connect() as c:
                c.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
            engine.dispose()

    stored = next(p for p in (folder / "files").rglob("*") if p.is_file())
    stored.write_bytes(stored.read_bytes() + b" ")
    with pytest.raises(backup.BackupError, match="missing or changed"):
        backup.check(folder)


# --- tracing --------------------------------------------------------------------------------------------------------------------------


def test_a_job_carries_the_id_of_its_request(register, case_pdf, ingest):
    api = register()
    m, _ = _setup(api, case_pdf, ingest)
    r = api.c.post(f"/api/matters/{m['id']}/ask?background=true", json={"question": "When were the goods delivered?"},
                   headers={**api.h, "X-Correlation-ID": "trace-me-1"})
    ingest()
    db = _db()
    assert db.get(Job, r.json()["id"]).correlation_id == "trace-me-1"
    assert set(db.scalars(select(AuditEvent.action).where(AuditEvent.correlation_id == "trace-me-1"))) == {"job.start", "ai.matter_qa"}
    db.close()


def test_worker_metrics_need_the_token(monkeypatch):
    import socket

    from app import metrics, ops

    with socket.socket() as s:
        s.bind(("", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(get_settings(), "worker_metrics_port", port)
    with pytest.raises(RuntimeError, match="METRICS_TOKEN"):
        ops.serve_worker_metrics()
    monkeypatch.setattr(get_settings(), "metrics_token", "t" * 20)
    ops.serve_worker_metrics()
    metrics.jobs.inc("ask", "succeeded")
    url = f"http://127.0.0.1:{port}/metrics"
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(url)
    body = urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": "Bearer " + "t" * 20})).read().decode()
    assert 'vidhi_jobs_total{kind="ask",outcome="succeeded"} 1' in body


def test_quality_report_counts_decisions(register, case_pdf, ingest):
    api = register()
    m, _ = _setup(api, case_pdf, ingest)
    base = f"/api/matters/{m['id']}"
    api.post(f"{base}/chronology/generate")
    events = api.get(f"{base}/events").json()
    api.patch(f"{base}/events/{events[0]['id']}", json={"review_status": "approved"})
    api.post(f"{base}/ask", json={"question": "When were the goods delivered at Okhla?"})
    q = api.get("/api/admin/quality").json()
    assert q["suggestions"]["events"] == {"suggested": len(events) - 1, "approved": 1, "rejected": 0}
    assert q["workflows"]["matter_qa"]["runs"] == 1 == q["workflows"]["matter_qa"]["without_model"] and q["workflows"]["matter_qa"]["citations_verified"] > 0
    assert AuditSealedEvent.__tablename__ == "audit_sealed_events"


# --- alerts ----------------------------------------------------------------------------------------------------------------------


def test_every_alert_uses_a_metric_that_exists_and_is_in_the_runbook(client):
    import re
    from pathlib import Path

    import yaml

    from app import metrics, ops

    root = Path(__file__).resolve().parents[2]
    rules = [r for g in yaml.safe_load((root / "ops/prometheus/alerts.yml").read_text(encoding="utf-8"))["groups"] for r in g["rules"]]
    runbook = (root / "docs/RUNBOOK.md").read_text(encoding="utf-8")
    labels = {m.name: set(m.labels) for m in metrics._REGISTRY}
    gauges = {line.split()[2] for line in ops.db_gauges() if line.startswith("# TYPE")}
    for r in rules:
        assert f"### {r['alert']}" in runbook, r["alert"]
        for name, selector in re.findall(r"\b(vidhi_\w+)(?:\{([^}]*)\})?", r["expr"]):
            base = re.sub(r"_(bucket|count|sum)$", "", name)
            assert name in gauges or base in labels, f"{r['alert']}: {name}"
            used = set(re.findall(r'(\w+)(?==~|!=|=)', selector))
            assert used <= labels.get(base, set()), f"{r['alert']}: {used}"


def test_backup_tools_of_another_version_are_refused(client, monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from app import backup

    class Server:
        def connect(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, _):
            return SimpleNamespace(scalar=lambda: "160004")

    monkeypatch.setattr(backup, "get_engine", Server)
    said = {"text": "pg_restore (PostgreSQL) 18.1"}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=said["text"]))
    with pytest.raises(backup.BackupError, match="version 16 tools"):
        backup._require_same_version("pg_restore")
    said["text"] = "pg_restore (PostgreSQL) 16.4 (Ubuntu 16.4-1)"
    backup._require_same_version("pg_restore")
