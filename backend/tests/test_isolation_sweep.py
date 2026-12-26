"""Every route of the API, tried by people who should not get in. A new route is covered as soon as it exists.

Firm A has one of everything. Then each route is called with firm A's ids: by nobody, by firm B, by firm B under its own
matter, by a colleague without access, and by a colleague who may only read.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from sqlalchemy import func, select

from app import models as M
from app.row_security import SCOPED, UNSCOPED

from .test_accounts import _db, _member, _share
from .test_ai_workflows import _setup

# Routes that anyone may call. Each is checked by its own tests.
OPEN = {"GET /health", "GET /ready", "POST /api/auth/register", "POST /api/auth/login", "POST /api/auth/password/forgot", "POST /api/auth/password/reset",
        "POST /api/auth/verify", "POST /api/auth/invitations/lookup", "POST /api/auth/invitations/accept", "GET /api/calendar/feed/{token}.ics"}
# Public law, shared by every firm. Changing it needs a platform admin, which the sweep checks.
SHARED_READ = {"GET /api/corpus/authorities/{authority_id}", "GET /api/corpus/authorities/{authority_id}/original", "POST /api/research/authorities/{authority_id}/summary"}
# What a person who may only read a matter can still start: questions and work of their own that changes nothing in it.
VIEWER_MAY = {"POST /api/matters/{matter_id}/ask", "POST /api/matters/{matter_id}/conversations", "DELETE /api/matters/{matter_id}/conversations/{conversation_id}",
              "POST /api/matters/{matter_id}/compare", "POST /api/matters/{matter_id}/deadlines", "POST /api/ai-executions/{execution_id}/feedback"}


def _routes(app) -> list[tuple[str, str, dict]]:
    return [(method.upper(), path, op) for path, ops in app.openapi()["paths"].items() for method, op in ops.items()]


def _example(schema: dict, defs: dict) -> Any:
    """The smallest value that a schema accepts, so that a refusal is about access and not about the form."""
    if "$ref" in schema:
        return _example(defs[schema["$ref"].rsplit("/", 1)[1]], defs)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    for k in ("oneOf", "anyOf"):
        if k in schema:
            return _example(schema[k][0], defs)
    kind = schema.get("type")
    if kind == "object":
        return {k: _example(v, defs) for k, v in schema.get("properties", {}).items() if k in schema.get("required", [])}
    if kind == "array":
        return [_example(schema["items"], defs)] * schema.get("minItems", 0)
    if kind == "string":
        if schema.get("format") == "email":
            return "someone@chambers-x.in"
        return "2026-01-05" if "date" in schema.get("description", "") or schema.get("pattern") else "x" * max(schema.get("minLength", 1), 10)
    return {"integer": 1, "number": 1, "boolean": True}.get(kind)


BODIES = {  # where the smallest accepted value is not enough
    "POST /api/matters/{matter_id}/tasks": {"title": "x", "due_date": "2027-01-05"},
    "POST /api/matters/{matter_id}/events": {"event_date": "2021-01-05", "date_text": "5.1.2021", "description": "x"},
    "POST /api/matters/{matter_id}/deadlines": {"rule": "ws_ordinary", "trigger_date": "2026-01-05"},
    "POST /api/matters/{matter_id}/tasks/{task_id}/outcome": {"outcome": "Adjourned", "next_date": "2027-01-05"},
}


def _call(client, app, method: str, path: str, op: dict, ids: dict[str, str], headers: dict):
    url = re.sub(r"\{(\w+)\}", lambda m: str(ids[m.group(1)]), path)
    params = {p["name"]: _example(p["schema"], {}) for p in op.get("parameters", []) if p["in"] == "query" and p.get("required")}
    kw: dict[str, Any] = {}
    content = op.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        kw["json"] = BODIES.get(f"{method} {path}") or _example(content["application/json"]["schema"], app.openapi()["components"]["schemas"])
    elif content:
        kw["files"] = {"file": ("a.pdf", b"%PDF-1.4 x", "application/pdf")}
    return client.request(method, url, params=params, headers=headers, **kw)


@pytest.fixture
def firm_a(client, register, case_pdf, ingest):
    """One row for every id that a route can take."""
    a = register()
    m, d = _setup(a, case_pdf, ingest)
    base = f"/api/matters/{m['id']}"
    me = a.get("/api/auth/me").json()
    a.post(f"{base}/chronology/generate")
    a.post(f"{base}/facts/generate")
    a.post(f"{base}/notes", json={"text": "private note"})
    a.post(f"{base}/conversations", json={"title": "private talk"})
    a.post(f"{base}/tasks", json={"title": "private task", "kind": "hearing"})
    a.post(f"{base}/orders", json={"title": "Order"})
    a.post(f"{base}/drafts/list-of-dates", json={})
    a.post("/api/clients", json={"name": "Private Client"})
    a.post("/api/team/invitations", json={"email": "new@chambers-a.in", "role": "staff"})
    a.post(f"{base}/plans", json={"request": "Extract the facts"})
    a.post(f"{base}/ask?background=true", json={"question": "Which goods were delivered?"})
    ingest()
    db = _db()
    t, mid, uid = me["tenant_id"], m["id"], me["id"]
    fact = db.scalar(select(M.Fact.id)) or ""
    source = M.LegalSource(name="Invented")
    db.add(source)
    db.flush()
    authority = M.LegalAuthority(source_id=source.id, authority_type="act", title="Invented Act", sha256="0" * 64, storage_key="corpus/none", status="ready")
    db.add(authority)
    db.flush()
    provision = M.Provision(authority_id=authority.id, number="1", heading="x", page_number=1, seq=1)
    db.add_all([M.EvidenceLink(tenant_id=t, matter_id=mid, fact_id=fact, document_id=d["id"], page_number=1, quote="q", relation="supports", origin="ai"),
                M.Finding(tenant_id=t, matter_id=mid, kind="missing", text="x", origin="ai"), provision,
                M.CourtHoliday(tenant_id=t, holiday_date="2027-01-26", description="x", created_by=uid),
                M.DraftTemplate(tenant_id=t, kind="memo", name="Ours", body="x", updated_by=uid)]) if fact else pytest.fail("the sample file gave no facts")
    db.commit()
    r = a.post("/api/intakes", json={"form": {"client_name": "Private Person", "description": "They told us in confidence."}})
    intake = r.json()["id"]
    assert a.post(f"/api/intakes/{intake}/items", json={"kind": "fact", "text": "Private fact"}).status_code == 201
    first = lambda model, *w: db.scalar(select(model.id).where(*w).limit(1))  # noqa: E731
    ids = {"matter_id": mid, "document_id": d["id"], "user_id": uid, "note_id": first(M.MatterNote), "conversation_id": first(M.Conversation),
           "execution_id": first(M.AIExecution), "event_id": first(M.MatterEvent), "task_id": first(M.Task), "holiday_id": first(M.CourtHoliday),
           "order_id": first(M.CourtOrder), "template_id": first(M.DraftTemplate), "draft_id": first(M.Draft), "number": "1", "fact_id": fact,
           "link_id": first(M.EvidenceLink), "finding_id": first(M.Finding), "client_id": first(M.Client), "intake_id": intake, "item_id": "x",
           "job_id": first(M.Job), "plan_id": first(M.Plan), "invitation_id": first(M.Invitation), "source_id": source.id, "authority_id": authority.id,
           "provision_id": provision.id, "treatment_id": "x"}
    ids["item_id"] = a.get(f"/api/intakes/{intake}").json()["items"][0]["id"]
    db.close()
    missing = [k for k, v in ids.items() if not v]
    assert not missing, missing
    return a, ids


def _state(tenant_id: str) -> dict[str, int]:
    db = _db()
    try:
        tables = M.Base.metadata.tables
        return {n: db.scalar(select(func.count()).select_from(tables[n]).where(tables[n].c.tenant_id == tenant_id))
                for n in [*SCOPED, *UNSCOPED] if n not in ("audit_events", "user_sessions")}
    finally:
        db.close()


def _with_ids(app):
    return [(m, p, op) for m, p, op in _routes(app) if "{" in p and f"{m} {p}" not in OPEN | SHARED_READ]


def test_nothing_opens_without_signing_in(client, firm_a):
    app, ids = client.app, firm_a[1] | {"token": "x"}
    for method, path, op in _routes(app):
        if f"{method} {path}" not in OPEN:
            assert _call(client, app, method, path, op, ids, {}).status_code == 401, f"{method} {path}"


def test_another_firm_gets_nowhere(client, register, firm_a):
    app, (a, ids) = client.app, firm_a
    b = register("owner@chambers-b.in", "Chambers B")
    tenant = a.get("/api/auth/me").json()["tenant_id"]
    before = _state(tenant)
    own = b.post("/api/matters", json={"title": "B's own"}).json()["id"]
    for method, path, op in _with_ids(app):
        r = _call(client, app, method, path, op, ids, b.h)
        assert r.status_code in (403, 404), f"{method} {path}: {r.status_code} {r.text[:200]}"
        assert "rivate" not in r.text and "plaint" not in r.text.lower(), f"{method} {path}"
        if "{matter_id}/" in path and path.count("{") > 1:  # its own matter, with a document or task of firm A
            r = _call(client, app, method, path, op, ids | {"matter_id": own}, b.h)
            assert r.status_code == 404, f"{method} {path} under another matter: {r.status_code} {r.text[:200]}"
    assert _state(tenant) == before


def test_a_colleague_without_access_gets_nowhere(client, firm_a):
    app, (a, ids) = client.app, firm_a
    colleague = _member(client, a, "advocate")
    me = colleague.get("/api/auth/me").json()
    before = _state(me["tenant_id"])
    firm_wide = ("{client_id}", "{template_id}", "{holiday_id}", "{user_id}", "{invitation_id}", "corpus")  # not tied to a matter
    for method, path, op in _with_ids(app):
        if any(x in path for x in firm_wide) and "{matter_id}" not in path:
            continue
        r = _call(client, app, method, path, op, ids, colleague.h)
        assert r.status_code in (403, 404), f"{method} {path}: {r.status_code} {r.text[:200]}"
    assert _state(me["tenant_id"]) == before


def test_a_reader_changes_nothing(client, firm_a):
    app, (a, ids) = client.app, firm_a
    reader = _member(client, a, "advocate")
    _share(a, ids["matter_id"], "advocate@chambers-a.in", "view")
    for method, path, op in _with_ids(app):
        if method == "GET" or not re.search(r"\{(matter|draft|plan|execution)_id\}", path) or f"{method} {path}" in VIEWER_MAY:
            continue
        r = _call(client, app, method, path, op, ids, reader.h)
        assert r.status_code in (403, 404), f"{method} {path}: {r.status_code} {r.text[:200]}"


def test_corpus_changes_need_a_platform_admin(client, firm_a):
    app, (a, ids) = client.app, firm_a
    for method, path, op in _routes(app):
        if "/corpus/" in path and method != "GET":
            r = _call(client, app, method, path, op, ids, a.h)
            assert r.status_code in (403, 422), f"{method} {path}: {r.status_code}"  # 422: the upload form is read first


def test_nothing_in_a_matter_on_hold_can_be_deleted(client, firm_a):
    app, (a, ids) = client.app, firm_a
    assert a.put(f"/api/admin/matters/{ids['matter_id']}/hold", json={"reason": "Under appeal"}).status_code == 200
    tenant = a.get("/api/auth/me").json()["tenant_id"]
    before, tried = _state(tenant), 0
    for method, path, op in _with_ids(app):
        if method == "DELETE" and ("{matter_id}" in path or "{draft_id}" in path) and "/access/" not in path:  # access is not content
            assert _call(client, app, method, path, op, ids, a.h).status_code == 409, path
            tried += 1
    assert tried >= 9 and _state(tenant) == before
