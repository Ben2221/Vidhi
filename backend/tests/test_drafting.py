"""Phase 4 drafting: List of Dates (deterministic) and case review (grounded, validated)."""

from __future__ import annotations

from app.ai.provider import LLMResult, set_provider


class Scripted:
    name, model = "scripted", "scripted-1"

    def __init__(self, data):
        self.data = data
        self.users: list[str] = []

    def generate_json(self, *, system, user, schema, effort=None):
        self.users.append(user)
        return LLMResult(data=self.data, provider=self.name, model=self.model, latency_ms=1)


def _matter_with_doc(api, case_pdf, ingest):
    m = api.post("/api/matters", json={"title": "Acme v. Zenith", "court": "Delhi High Court", "case_number": "CS (COMM) 123/2023",
                                       "parties": [{"name": "Acme", "role": "Plaintiff"}]}).json()
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("plaint.pdf", case_pdf, "application/pdf")})
    ingest()
    return m


def test_list_of_dates_uses_only_approved_events(register, case_pdf, ingest):
    api = register()
    m = _matter_with_doc(api, case_pdf, ingest)
    api.post(f"/api/matters/{m['id']}/chronology/generate")
    events = api.get(f"/api/matters/{m['id']}/events").json()
    notice_event = next(e for e in events if e["event_date"] == "2022-01-10")
    api.patch(f"/api/matters/{m['id']}/events/{notice_event['id']}", json={"review_status": "approved"})

    d = api.post(f"/api/matters/{m['id']}/drafts/list-of-dates", json={}).json()
    assert d["kind"] == "list_of_dates" and d["status"] == "draft"
    body = d["content"]
    assert "LIST OF DATES AND EVENTS" in body and "CS (COMM) 123/2023" in body and "Acme (Plaintiff)" in body
    rows = [line for line in body.splitlines() if line.startswith("| 20")]
    assert len(rows) == 1 and "2022-01-10" in rows[0] and "plaint.pdf, p.2" in rows[0]
    assert "awaiting review were left out" in body

    d2 = api.post(f"/api/matters/{m['id']}/drafts/list-of-dates", json={"include_unreviewed": True}).json()
    rows2 = [line for line in d2["content"].splitlines() if line.startswith("| 20")]
    assert len(rows2) == len(events) and sum("(unreviewed)" in r for r in rows2) == len(events) - 1
    dates = [r.split("|")[1].strip() for r in rows2]
    assert dates == sorted(dates)


def test_case_review_validates_every_point(register, case_pdf, ingest):
    api = register()
    m = _matter_with_doc(api, case_pdf, ingest)
    p = Scripted({
        "overview": [{"text": "Supply agreement dated 12.03.2021.", "kind": "fact",
                      "citations": [{"source_id": "S1", "quote": "supply agreement with the defendant on 12.03.2021"}]}],
        "contradictions": [{"text": "Invented contradiction.", "kind": "fact",
                            "citations": [{"source_id": "S2", "quote": "the goods were never delivered"}]}],
        "missing_evidence": [{"text": "Delivery receipt for 2 June 2021 is not on file.", "kind": "analysis",
                              "citations": [{"source_id": "S2", "quote": "The goods were delivered on 2 June 2021"}]}],
        "opposing_arguments": [],
        "questions_for_client": ["Who signed for the delivery at Okhla?"],
    })
    set_provider(p)
    r = api.post(f"/api/matters/{m['id']}/case-review", json={"focus": "delivery"}).json()
    # Whole case file was given, page by page, as untrusted sources; the focus is passed along.
    assert 'id="S1"' in p.users[0] and 'id="S2"' in p.users[0] and "<focus>delivery</focus>" in p.users[0]
    assert r["overview"][0]["supported"] is True and r["overview"][0]["citations"][0]["page_number"] == 1
    assert r["contradictions"][0]["supported"] is False
    assert r["validation"]["unsupported_statements"] == 1 and r["omitted_documents"] == []
    draft = api.get(f"/api/drafts/{r['draft_id']}").json()
    assert draft["kind"] == "case_review" and "[Unsupported - verify before use]" in draft["content"]
    assert "Who signed for the delivery" in draft["content"]
    assert {s["label"] for s in draft["sources"]} == {"S1", "S2"}  # only cited pages are kept


def test_case_review_offline_gives_deterministic_checks(register, pdf, ingest):
    api = register()
    data = pdf(["The plaintiff relies on Invoice No. MT/118 and Annexure P-3 for the delivery of goods on 3 April 2023.",
                "The defendant says the goods were delivered on 19 April 2023 and relies on Exhibit D-1."])
    m = api.post("/api/matters", json={"title": "Offline review"}).json()
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("file.pdf", data, "application/pdf")})
    ingest()
    r = api.post(f"/api/matters/{m['id']}/case-review", json={}).json()
    assert r["degraded"] is True and "deterministic checks" in r["notice"]
    refs = " ".join(s["text"] for s in r["missing_evidence"])
    assert "Invoice No. MT/118" in refs and "Annexure P-3" in refs and "Exhibit D-1" in refs
    assert all(c["verified"] for s in r["missing_evidence"] for c in s["citations"])


def test_case_review_names_omitted_documents(register, pdf, ingest, monkeypatch):
    from app.ai import drafting

    monkeypatch.setattr(drafting, "CASE_REVIEW_MAX_CHARS", 120)
    api = register()
    m = api.post("/api/matters", json={"title": "Big file"}).json()
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("a.pdf", pdf(["Agreement signed on 1 May 2020 by both parties."]), "application/pdf")})
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("b.pdf", pdf(["Notice issued on 5 June 2021 to the defendant company."] * 3), "application/pdf")})
    ingest()
    r = api.post(f"/api/matters/{m['id']}/case-review", json={}).json()
    assert r["omitted_documents"] == ["b.pdf"] and "b.pdf" in r["notice"]


def test_drafting_requires_edit_access(client, register, case_pdf, ingest):
    from tests.conftest import Api

    owner = register()
    m = _matter_with_doc(owner, case_pdf, ingest)
    owner.post("/api/team/members", json={"email": "v@chambers-a.in", "name": "V", "role": "staff", "password": "viewer-password-1"})
    owner.post(f"/api/matters/{m['id']}/access", json={"email": "v@chambers-a.in", "permission": "view"})
    viewer = Api(client, client.post("/api/auth/login", json={"email": "v@chambers-a.in", "password": "viewer-password-1"}).json()["access_token"])
    assert viewer.post(f"/api/matters/{m['id']}/case-review", json={}).status_code == 403
    assert viewer.post(f"/api/matters/{m['id']}/drafts/list-of-dates", json={}).status_code == 403
    other = register("x@chambers-b.in", "Chambers B")
    assert other.post(f"/api/matters/{m['id']}/case-review", json={}).status_code == 404


def test_draft_exports_to_word(register, case_pdf, ingest):
    import io

    import docx

    api = register()
    m = _matter_with_doc(api, case_pdf, ingest)
    api.post(f"/api/matters/{m['id']}/chronology/generate")
    d = api.post(f"/api/matters/{m['id']}/drafts/list-of-dates", json={"include_unreviewed": True}).json()
    r = api.get(f"/api/drafts/{d['id']}/export.docx")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    doc = docx.Document(io.BytesIO(r.content))
    assert any("LIST OF DATES" in p.text for p in doc.paragraphs)
    table = doc.tables[0]
    assert [c.text for c in table.rows[0].cells] == ["Date", "Event", "Source"]
    assert len(table.rows) > 3 and "plaint.pdf" in table.rows[1].cells[2].text
    other = register("x@chambers-b.in", "Chambers B")
    assert other.get(f"/api/drafts/{d['id']}/export.docx").status_code == 404
