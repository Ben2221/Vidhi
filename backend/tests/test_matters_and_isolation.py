"""FR-01, FR-02, FR-03, FR-09: matters, uploads with provenance, tenant isolation, matter permissions."""

from __future__ import annotations


def _matter(api, title="Acme v. Zenith"):
    r = api.post("/api/matters", json={"title": title, "court": "Delhi High Court", "case_number": "CS (COMM) 123/2023",
                                        "practice_area": "Commercial", "parties": [{"name": "Acme", "role": "plaintiff"}]})
    assert r.status_code == 201, r.text
    return r.json()


def test_register_login_me(client, register):
    api = register()
    me = api.get("/api/auth/me").json()
    assert me["role"] == "owner" and me["tenant_name"] == "Chambers A"
    r = client.post("/api/auth/login", json={"email": "owner@chambers-a.in", "password": "correct-horse-1"})
    assert r.status_code == 200
    assert client.post("/api/auth/login", json={"email": "owner@chambers-a.in", "password": "wrong-password"}).status_code == 401
    assert client.get("/api/matters").status_code == 401


def test_matter_crud_search_archive(register):
    api = register()
    m = _matter(api)
    assert m["permission"] == "owner"
    _matter(api, "State v. Kumar")
    assert len(api.get("/api/matters", params={"q": "Kumar"}).json()) == 1
    r = api.patch(f"/api/matters/{m['id']}", json={"status": "archived"})
    assert r.json()["status"] == "archived"
    assert len(api.get("/api/matters", params={"status": "active"}).json()) == 1


def test_upload_checksum_pages_and_dedupe(register, case_pdf, ingest):
    api = register()
    m = _matter(api)
    r = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")})
    assert r.status_code == 201, r.text
    doc = r.json()
    import hashlib

    assert doc["sha256"] == hashlib.sha256(case_pdf).hexdigest()
    assert doc["status"] == "queued"
    ingest()
    doc = api.get(f"/api/matters/{m['id']}/documents/{doc['id']}").json()
    assert doc["status"] == "ready" and doc["page_count"] == 2
    assert "CS (COMM) No. 123/2023" in doc["extracted_metadata"]["case_numbers"]
    page2 = api.get(f"/api/matters/{m['id']}/documents/{doc['id']}/pages", params={"page": 2}).json()
    assert "Okhla warehouse" in page2[0]["text"]
    # Original bytes are preserved exactly.
    orig = api.get(f"/api/matters/{m['id']}/documents/{doc['id']}/original")
    assert orig.content == case_pdf
    # Same bytes again -> idempotent, no new document.
    r2 = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("copy.pdf", case_pdf, "application/pdf")})
    assert r2.status_code == 200 and r2.json()["id"] == doc["id"]
    # Search opens the correct document and page.
    hits = api.get(f"/api/matters/{m['id']}/search", params={"q": "Okhla warehouse delivered"}).json()
    assert hits[0]["document_id"] == doc["id"] and hits[0]["page_number"] == 2


def test_rejects_spoofed_and_unsupported_files(register):
    api = register()
    m = _matter(api)
    r = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("evil.pdf", b"MZ\x90\x00not a pdf", "application/pdf")})
    assert r.status_code == 422
    r = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("x.exe", b"%PDF-1.4", "application/octet-stream")})
    assert r.status_code == 422


def test_blank_scanned_page_is_flagged_not_lost(register, pdf, ingest):
    api = register()
    m = _matter(api)
    data = pdf(["The agreement was signed on 1 January 2020 between the parties to this suit.", ""])
    d = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("scan.pdf", data, "application/pdf")}).json()
    ingest()
    d = api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()
    assert d["page_count"] == 2 and d["low_confidence_pages"] == 1


def test_cross_tenant_access_fails_safely(register, case_pdf, ingest):
    a = register("owner@chambers-a.in", "Chambers A")
    b = register("owner@chambers-b.in", "Chambers B")
    m = _matter(a)
    d = a.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")}).json()
    ingest()
    mid, did = m["id"], d["id"]
    assert b.get("/api/matters").json() == []
    for url in (f"/api/matters/{mid}", f"/api/matters/{mid}/documents", f"/api/matters/{mid}/documents/{did}",
                f"/api/matters/{mid}/documents/{did}/original", f"/api/matters/{mid}/documents/{did}/pages",
                f"/api/matters/{mid}/events", f"/api/matters/{mid}/tasks", f"/api/matters/{mid}/export"):
        assert b.get(url).status_code == 404, url
    assert b.get(f"/api/matters/{mid}/search", params={"q": "agreement"}).status_code == 404
    assert b.post(f"/api/matters/{mid}/ask", json={"question": "When was the agreement signed?"}).status_code == 404
    assert b.post("/api/research/notes", json={"question": "agreement", "matter_id": mid}).status_code == 404
    assert b.patch(f"/api/matters/{mid}", json={"title": "pwned"}).status_code == 404
    assert b.delete(f"/api/matters/{mid}").status_code == 404
    # Tenant B uploading identical bytes gets its own document, not A's.
    mb = _matter(b)
    db_ = b.post(f"/api/matters/{mb['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")})
    assert db_.status_code == 201 and db_.json()["id"] != did


def test_matter_level_permissions(client, register):
    owner = register()
    r = owner.post("/api/team/members", json={"email": "staff@chambers-a.in", "name": "Staff", "role": "staff", "password": "staff-password-1"})
    assert r.status_code == 201
    from tests.conftest import Api

    tok = client.post("/api/auth/login", json={"email": "staff@chambers-a.in", "password": "staff-password-1"}).json()["access_token"]
    staff = Api(client, tok)
    m = _matter(owner)
    assert staff.get(f"/api/matters/{m['id']}").status_code == 404
    assert staff.get("/api/matters").json() == []
    assert staff.get("/api/admin/audit").status_code == 403
    owner.post(f"/api/matters/{m['id']}/access", json={"email": "staff@chambers-a.in", "permission": "view"})
    assert staff.get(f"/api/matters/{m['id']}").json()["permission"] == "view"
    assert staff.patch(f"/api/matters/{m['id']}", json={"title": "x"}).status_code == 403
    r = staff.post(f"/api/matters/{m['id']}/documents", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")})
    assert r.status_code == 403
    owner.delete(f"/api/matters/{m['id']}/access/{staff.get('/api/auth/me').json()['id']}")
    assert staff.get(f"/api/matters/{m['id']}").status_code == 404


def test_audit_and_export(register, case_pdf, ingest):
    import io
    import zipfile

    api = register()
    m = _matter(api)
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")})
    ingest()
    z = zipfile.ZipFile(io.BytesIO(api.get(f"/api/matters/{m['id']}/export").content))
    names = z.namelist()
    assert "matter.json" in names and "documents/manifest.json" in names
    assert any(n.endswith("plaint.pdf") and z.read(n) == case_pdf for n in names)
    actions = {e["action"] for e in api.get("/api/admin/audit").json()}
    assert {"matter.create", "document.upload", "matter.export"} <= actions
    # Audit details never contain document text.
    assert all("Okhla" not in str(e["detail"]) for e in api.get("/api/admin/audit").json())


def test_delete_matter_removes_documents(register, case_pdf, ingest, tmp_path):
    api = register()
    m = _matter(api)
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")})
    ingest()
    assert api.delete(f"/api/matters/{m['id']}").status_code == 204
    assert api.get(f"/api/matters/{m['id']}").status_code == 404
    assert not list((tmp_path / "objects").rglob("*.pdf"))


def test_document_is_claimed_once(register, case_pdf):
    from app.db import session_factory
    from app.ingestion.pipeline import _claim, process_document
    from app.models import Document

    api = register()
    m = _matter(api)
    d = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")}).json()
    db = session_factory()()
    assert _claim(db, d["id"]) is True
    assert _claim(db, d["id"]) is False  # a second worker gets nothing
    process_document(d["id"])  # no-op: already claimed by the first worker
    assert db.get(Document, d["id"]).status == "processing"
    db.close()


def test_interrupted_processing_is_recovered(register, case_pdf, ingest):
    from datetime import timedelta

    from app.db import session_factory
    from app.ingestion.pipeline import _claim, recover_stale
    from app.models import Document, utcnow

    api = register()
    m = _matter(api)
    d = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")}).json()
    db = session_factory()()
    assert _claim(db, d["id"])  # a worker takes the job, then "crashes"
    db.close()
    assert recover_stale() == 0  # not stale yet
    assert recover_stale(now=utcnow() + timedelta(hours=1)) == 1
    db = session_factory()()
    doc = db.get(Document, d["id"])
    assert doc.status == "queued" and "interrupted" in doc.error
    db.close()
    ingest()
    assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()["status"] == "ready"
