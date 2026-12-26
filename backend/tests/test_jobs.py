"""Background jobs, AI usage limits, authority ingestion and reminders (T1, T2, T4, T7, S5, S12)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app import jobs, mailer, reminders
from app.ai.provider import LLMResult, ProviderUnavailable, set_provider
from app.clock import IST
from app.config import get_settings
from app.db import system_session
from app.models import AIExecution, AIUsage, Job, LegalAuthority, MatterEvent, Membership, User, utcnow

from .test_accounts import Outbox, _member, _share
from .test_ai_workflows import _corpus
from .test_phase1_fixes import _matter, _upload
from .test_scanning import FakeClamd, _free_port, _use_clamav

QA = {"status": "answered", "statements": [], "conflicts": [], "missing_evidence": [], "uncertainty": ""}


class Metered:
    """A provider that reports token use and can run a hook during the call."""

    name, model = "metered", "m-1"

    def __init__(self, data, tokens=100, during=None, error=None):
        self.data, self.tokens, self.during, self.error, self.calls = data, tokens, during, error, 0

    def generate_json(self, *, system, user, schema, effort=None):
        self.calls += 1
        if self.during:
            self.during()
        usage = {"input_tokens": self.tokens, "output_tokens": 10}
        if self.error:
            raise ProviderUnavailable(self.error, usage=usage, provider=self.name, model=self.model)
        return LLMResult(data=self.data, provider=self.name, model=self.model, latency_ms=5, usage=usage)


@pytest.fixture
def matter(register, case_pdf, ingest):
    api = register()
    mid = _matter(api)
    _upload(api, mid, case_pdf)
    ingest()
    return api, mid


def _ask(api, mid, **params):
    return api.post(f"/api/matters/{mid}/ask", params=params, json={"question": "When were the goods delivered at Okhla?"})


# --- jobs --------------------------------------------------------------------------------------------


def test_ask_in_the_background(matter, register):
    api, mid = matter
    set_provider(Metered(QA))
    r = _ask(api, mid, background=True)
    assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["result"] is None
    url = f"/api/jobs/{r.json()['id']}"
    assert [j["id"] for j in api.get(f"/api/matters/{mid}/jobs").json()] == [r.json()["id"]]
    jobs.drain()
    done = api.get(url).json()
    assert done["status"] == "succeeded" and done["result"]["status"] == "answered" and done["result"]["execution_id"]
    assert api.get(f"/api/matters/{mid}/jobs").json() == []
    assert register("other@chambers-b.in", "Chambers B").get(url).status_code == 404


def test_jobs_are_private_to_the_person_who_started_them(client, matter):
    api, mid = matter
    colleague = _member(client, api, "admin")
    job = _ask(api, mid, background=True).json()
    assert colleague.get(f"/api/jobs/{job['id']}").status_code == 404
    assert colleague.post(f"/api/jobs/{job['id']}/cancel").status_code == 404


def test_access_is_checked_again_when_the_job_runs(client, matter):
    api, mid = matter
    junior = _member(client, api, "advocate")
    _share(api, mid, "advocate@chambers-a.in", "edit")
    provider = Metered(QA)
    set_provider(provider)
    job = _ask(junior, mid, background=True).json()
    uid = junior.get("/api/auth/me").json()["id"]
    assert api.delete(f"/api/matters/{mid}/access/{uid}").status_code == 204
    jobs.drain()
    with system_session() as db:
        row = db.get(Job, job["id"])
        assert row.status == "failed" and "not found" in row.error.lower() and provider.calls == 0


def test_one_chronology_at_a_time(client, matter):
    api, mid = matter
    colleague = _member(client, api, "admin")
    url = f"/api/matters/{mid}/chronology/generate?background=true"
    first = api.post(url).json()
    assert api.post(url).json()["id"] == first["id"]
    assert colleague.post(url).status_code == 409
    jobs.drain()
    done = api.get(f"/api/jobs/{first['id']}").json()
    assert done["status"] == "succeeded" and done["progress_done"] == done["progress_total"] == 1
    assert api.get(f"/api/matters/{mid}/events").json()


def test_cancelling(matter):
    api, mid = matter
    waiting = _ask(api, mid, background=True).json()
    assert api.post(f"/api/jobs/{waiting['id']}/cancel").json()["status"] == "cancelled"
    api.post(f"/api/matters/{mid}/chronology/generate")  # offline: rule-based suggestions
    before = {e["id"] for e in api.get(f"/api/matters/{mid}/events").json()}
    job = api.post(f"/api/matters/{mid}/chronology/generate?background=true").json()
    set_provider(Metered({"events": []}, during=lambda: api.post(f"/api/jobs/{job['id']}/cancel")))
    jobs.drain()
    assert api.get(f"/api/jobs/{job['id']}").json()["status"] == "cancelled"
    assert {e["id"] for e in api.get(f"/api/matters/{mid}/events").json()} == before  # nothing was replaced


def test_review_during_extraction_is_honoured(matter):
    api, mid = matter
    api.post(f"/api/matters/{mid}/chronology/generate")
    e = next(e for e in api.get(f"/api/matters/{mid}/events").json() if e["event_date"] == "2021-06-02")
    event = {"date_text": e["date_text"], "date_iso": e["event_date"], "description": e["description"], "actors": [],
             "amounts": [], "source_id": "P2", "quote": e["source_quote"]}
    # The lawyer approves the event while the model is working; the database must not be locked meanwhile.
    approve = lambda: api.patch(f"/api/matters/{mid}/events/{e['id']}", json={"review_status": "approved"})  # noqa: E731
    set_provider(Metered({"events": [event]}, during=approve))
    r = api.post(f"/api/matters/{mid}/chronology/generate").json()
    assert r["events_already_reviewed"] == 1 and r["events_created"] == 0
    assert [(x["id"], x["review_status"]) for x in api.get(f"/api/matters/{mid}/events").json()] == [(e["id"], "approved")]


def test_abandoned_jobs_run_once_more_then_fail(matter):
    api, mid = matter
    job = _ask(api, mid, background=True).json()
    long_ago = utcnow() - timedelta(hours=2)

    def crash():
        with system_session() as db:
            db.query(Job).update({"status": "running", "heartbeat_at": long_ago, "attempts": Job.attempts + 1})
            db.commit()
        jobs.recover_stale(utcnow())
        return api.get(f"/api/jobs/{job['id']}").json()

    assert crash()["status"] == "queued"
    last = crash()
    assert last["status"] == "failed" and "interrupted" in last["error"]


def test_a_failed_job_does_not_show_internal_details(matter, monkeypatch):
    api, mid = matter
    monkeypatch.setitem(jobs.handlers(), "ask", lambda *a: 1 / 0)
    job = _ask(api, mid, background=True).json()
    jobs.drain()
    assert api.get(f"/api/jobs/{job['id']}").json()["error"] == "Something went wrong (ZeroDivisionError). Try again."


def test_one_firm_cannot_fill_the_queue(matter, monkeypatch):
    api, mid = matter
    codes = [_ask(api, mid, background=True).status_code for _ in range(11)]
    assert codes == [202] * 10 + [429]
    with system_session() as db:
        for j in db.query(Job).limit(get_settings().jobs_per_firm):
            j.status, j.heartbeat_at = "running", utcnow()
        db.commit()
    assert jobs.drain() == 0  # already at the firm's limit


# --- usage --------------------------------------------------------------------------------------------


def _limit(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(f"VIDHI_{k}", str(v))
    get_settings.cache_clear()


def test_every_model_call_is_recorded(matter):
    api, mid = matter
    set_provider(Metered(QA))
    _ask(api, mid)
    set_provider(Metered(QA, error="Model output was truncated"))
    assert "truncated" in _ask(api, mid).json()["notice"]
    with system_session() as db:
        assert [(u.input_tokens, u.output_tokens, u.ok) for u in db.query(AIUsage).order_by(AIUsage.created_at)] == [(100, 10, True), (100, 10, False)]
    u = api.get("/api/admin/usage").json()
    assert u["firm_used_this_month"] == 220 and u["rows"][0]["name"] == "Owner" and u["rows"][0]["calls"] == 2


def test_chronology_adds_up_its_calls(register, pdf, ingest, monkeypatch):
    from app.ai import workflows

    monkeypatch.setattr(workflows, "CHRONO_CHUNK_CHARS", 10)
    api = register()
    mid = _matter(api)
    _upload(api, mid, pdf(["Goods were delivered on 2 June 2021.", "Notice was sent on 3 July 2021."]))
    ingest()
    set_provider(Metered({"events": []}))
    api.post(f"/api/matters/{mid}/chronology/generate")
    with system_session() as db:
        ex = db.query(AIExecution).one()
        assert ex.usage == {"input_tokens": 200, "output_tokens": 20, "calls": 2} and ex.latency_ms == 10


def test_limits_stop_model_calls_but_not_the_product(client, matter, monkeypatch):
    api, mid = matter
    _limit(monkeypatch, AI_USER_DAILY_TOKENS=100, AI_FIRM_MONTHLY_TOKENS=300)
    provider = Metered(QA)
    set_provider(provider)
    assert _ask(api, mid).json()["degraded"] is False
    r = _ask(api, mid).json()
    assert provider.calls == 1 and r["degraded"] and "allowance for today" in r["notice"] and r["sources"]
    colleague = _member(client, api, "admin")
    assert _ask(colleague, mid).json()["degraded"] is False
    other = _member(client, api, "admin", "third@chambers-a.in")
    assert _ask(other, mid).json()["degraded"] is False  # 220 of 300 used before this call
    fourth = _member(client, api, "admin", "fourth@chambers-a.in")
    assert "allowance for this month" in _ask(fourth, mid).json()["notice"]


# --- authorities in the worker ---------------------------------------------------------------------------


def _add_act(client, register, pdf, body="Interest on delayed payment shall be payable at twelve percent per annum."):
    admin, src = _corpus(client, register)
    admin.patch(f"/api/corpus/sources/{src['id']}", json={"name": "India Code", "terms_review_date": "2026-12-01", "commercial_use": "allowed"})
    data = body if isinstance(body, bytes) else pdf([body])
    form = {"source_id": src["id"], "authority_type": "act", "title": "Sample Act"}
    return admin, lambda: admin.post("/api/corpus/authorities", data=form, files={"file": ("a.pdf", data, "application/pdf")})


def test_infected_authority_is_never_opened(client, register, pdf, ingest, monkeypatch):
    clamd = FakeClamd()
    try:
        _use_clamav(monkeypatch, clamd.port)
        admin, add = _add_act(client, register, pdf, pdf(["x"]) + b"\n%EICAR-TEST-STRING\n")
        assert add().status_code == 201
        ingest()
    finally:
        clamd.close() if hasattr(clamd, "close") else None
    a = admin.get("/api/corpus/authorities").json()[0]
    assert a["status"] == "quarantined" and a["is_current"] is False
    assert admin.get("/api/research/search", params={"q": "interest"}).json() == []
    assert admin.get(f"/api/corpus/authorities/{a['id']}/original").status_code == 403


def test_authority_waits_for_the_scanner(client, register, pdf, ingest, monkeypatch):
    _use_clamav(monkeypatch, _free_port())
    admin, add = _add_act(client, register, pdf)
    add()
    jobs.drain()
    with system_session() as db:
        job = db.query(Job).one()
        assert job.status == "queued" and job.attempts == 0 and "malware scanner" in job.error
        assert db.query(LegalAuthority).one().status == "queued"


def test_unreadable_authority_fails_and_can_be_sent_again(client, register, pdf, ingest):
    admin, add = _add_act(client, register, pdf, b"%PDF-1.7\nbroken")
    first = add().json()
    ingest()
    a = admin.get("/api/corpus/authorities").json()[0]
    assert a["status"] == "failed" and a["error"]
    assert add().json()["id"] == first["id"]
    other = register("adv@other.in", "Other")
    assert other.get("/api/corpus/authorities").json() == []  # only platform admins see unfinished uploads


# --- reminders ------------------------------------------------------------------------------------------------


def _at(hour, day=26):
    return datetime(2026, 12, day, hour, 30, tzinfo=IST)


def test_daily_reminder(client, register):
    box = Outbox()
    mailer.set_mailer(box)
    api = register()
    assert api.put("/api/reminders", json={"detail": "minimal"}).status_code == 409  # address not confirmed
    with system_session() as db:
        db.query(User).update({"email_verified_at": utcnow()})
        db.commit()
    box.sent.clear()
    mid = api.post("/api/matters", json={"title": "Secret Client v. State", "case_number": "WP 12/2026"}).json()["id"]
    for title, day in (("Arguments", "2026-12-28"), ("File reply", "2026-12-26"), ("Far away", "2027-03-01"), ("Missed", "2026-12-20")):
        api.post(f"/api/matters/{mid}/tasks", json={"kind": "deadline", "title": title, "due_date": day})
    assert reminders.send_due(_at(9)) == 0  # off by default
    assert api.put("/api/reminders", json={"detail": "minimal"}).status_code == 200
    assert reminders.send_due(_at(6)) == 0 and reminders.send_due(_at(9)) == 1 and reminders.send_due(_at(10)) == 0
    body = box.sent[0].body
    assert "WP 12/2026" in body and "Secret Client" not in body and "Arguments" not in body
    assert body.index("20.12.2026") < body.index("Today") < body.index("28.12.2026") and "2027" not in body
    api.put("/api/reminders", json={"detail": "full"})
    assert reminders.send_due(_at(9, 27)) == 1 and "Arguments | Secret Client v. State" in box.sent[1].body


def test_failed_reminder_is_sent_later(register):
    class Down:
        def send(self, mail):
            raise OSError("down")

    api = register()
    mid = _matter(api)
    api.post(f"/api/matters/{mid}/tasks", json={"kind": "hearing", "title": "Hearing", "due_date": "2026-12-26"})
    with system_session() as db:
        db.query(User).update({"email_verified_at": utcnow()})
        db.query(Membership).update({"reminders": "minimal"})
        db.commit()
    mailer.set_mailer(Down())
    assert reminders.send_due(_at(9)) == 0
    box = Outbox()
    mailer.set_mailer(box)
    assert reminders.send_due(_at(9)) == 1


def test_events_survive_when_a_document_is_deleted_during_extraction(matter):
    api, mid = matter
    doc = api.get(f"/api/matters/{mid}/documents").json()[0]
    event = {"date_text": "2 June 2021", "date_iso": "2021-06-02", "description": "Delivery", "actors": [], "amounts": [],
             "source_id": "P2", "quote": "The goods were delivered on 2 June 2021"}
    set_provider(Metered({"events": [event]}, during=lambda: api.delete(f"/api/matters/{mid}/documents/{doc['id']}")))
    assert api.post(f"/api/matters/{mid}/chronology/generate").json()["events_created"] == 0
    with system_session() as db:
        assert db.query(MatterEvent).count() == 0
