"""Phase 4: templates, documents from approved facts, versions, checks before approval, Word output."""

from __future__ import annotations

import io

import pytest
from docx import Document as Docx

from app.ai.provider import set_provider
from app.export_docx import markdown_to_docx
from app.templates import BUILT_IN, problems

from .test_accounts import _member, _share
from .test_ai_workflows import ScriptedProvider


@pytest.fixture
def case(register, pdf, ingest):
    api = register()
    m = api.post("/api/matters", json={"title": "Himgiri v. Sutlej", "court": "Commercial Court, Ludhiana", "parties": [
        {"name": "Himgiri Yarns", "role": "Plaintiff"}, {"name": "Sutlej Knits", "role": "Defendant"}]}).json()["id"]
    page = "PLAINT\nThe plaintiff most respectfully states in this plaint:\n1. Invoice HY/2231 for Rs. 4,00,000 fell due on 30 September 2022.\n2. The defendant has not paid it."
    api.post(f"/api/matters/{m}/documents", files={"file": ("plaint_final_v2.pdf", pdf([page]))})
    ingest()
    base = f"/api/matters/{m}"
    api.post(f"{base}/facts/generate")
    facts = api.get(f"{base}/facts").json()
    assert len(facts) == 2
    api.patch(f"{base}/facts/{facts[0]['id']}", json={"review_status": "approved"})
    return api, base, facts


def _write(api, base, **body):
    r = api.post(f"{base}/documents/write", json={"kind": "legal_notice", **body})
    assert r.status_code == 200, r.text
    return r.json(), api.get(f"/api/drafts/{r.json()['draft_id']}").json()


def test_built_in_templates_are_valid_and_name_no_provision():
    for t in BUILT_IN.values():
        assert problems(t.body) == [], t.kind
        assert not any(w in t.body for w in ("Section", "section ", "Order ", "Act,")), t.kind


@pytest.mark.parametrize("kind", list(BUILT_IN))
def test_offline_document_has_structure_approved_facts_and_gaps(case, kind):
    api, base, facts = case
    r, d = _write(api, base, kind=kind)
    assert r["degraded"] and d["kind"] == kind and "{{" not in d["content"]
    assert "Invoice HY/2231" in d["content"] and "[S1]" in d["content"]
    assert "The defendant has not paid it" not in d["content"]  # not approved
    assert "[TO FILL: " in d["content"] and "plaint_final_v2.pdf, page 1" in d["content"]


def test_details_fill_the_template_and_cannot_add_fields(case):
    api, base, _ = case
    _, d = _write(api, base, kind="petition", details={"Reliefs sought": "Decree for {{firm}} Rs. 4,00,000\nand costs"})
    assert "Decree for {{firm}} Rs. 4,00,000 and costs" in d["content"]
    assert "IN THE Commercial Court, Ludhiana" in d["content"] and "**Himgiri Yarns** ... [TO FILL: How the first party" in d["content"]
    assert "[TO FILL: Case number]" in d["content"]


def test_model_text_is_checked_and_gaps_stay_visible(case):
    api, base, _ = case

    def model(user):
        assert "The defendant has not paid it" not in user  # unapproved facts are not sent
        quote = "Invoice HY/2231 for Rs. 4,00,000 fell due on 30 September 2022"
        return {"parts": [
            {"id": "P1", "missing": ["Date of the supply agreement"], "paragraphs": [
                {"text": "Invoice HY/2231 for Rs. 4,00,000 fell due on 30 September 2022.", "kind": "fact", "citations": [{"source_id": "S1", "quote": quote}]},
                {"text": "The recipient admitted the debt.", "kind": "fact", "citations": [{"source_id": "S1", "quote": "the debt is admitted by us"}]}]},
            {"id": "P2", "missing": [], "paragraphs": [
                {"text": "The rule in (2010) 9 SCC 999 applies.", "kind": "law", "citations": []},
                {"text": "My client is therefore entitled to Rs. 9,00,000.", "kind": "submission", "citations": [{"source_id": "S1", "quote": quote}]}]},
            {"id": "P99", "missing": [], "paragraphs": [{"text": "Not a part that was asked for.", "kind": "formal", "citations": []}]}]}

    set_provider(ScriptedProvider(model))
    r, d = _write(api, base, acting_for="claimant")
    text = d["content"]
    assert "1. Invoice HY/2231 for Rs. 4,00,000 fell due on 30 September 2022. [S1]" in text
    assert "2. **[Unsupported - verify before use]** The recipient admitted the debt." in text
    assert "[TO FILL: Date of the supply agreement]" in text and "Names a citation that is not in the sources" in text
    assert "Figure not in the quoted text: Rs. 9,00,000" in text and "Not a part" not in text
    assert r["validation"]["passed"] is False


def test_approval_needs_the_open_points_to_be_accepted(case):
    api, base, _ = case
    _, d = _write(api, base)
    url = f"/api/drafts/{d['id']}"
    r = api.patch(url, json={"status": "approved"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "draft_issues"
    assert {i["kind"] for i in r.json()["detail"]["issues"]} == {"missing"}
    assert api.get(url).json()["status"] == "draft"
    assert api.get(f"{url}/clean").status_code == 409

    edited = ("# LEGAL NOTICE\n\n1. Invoice HY/2231 for Rs. 5,00,000 fell due on 30 September 2022. [S1]\n\n2. You were reminded on 4 October 2022.\n\n"
              "3. As it says, \"the whole amount was accepted without any objection\" [S1] [S7]\n\n4. See (2010) 9 SCC 999.\n\n5. Pay now.")
    d = api.patch(url, json={"content": edited, "base_version": 1}).json()
    found = api.get(f"{url}/issues").json()["issues"]
    texts = " | ".join(i["text"] for i in found)
    assert "Rs. 5,00,000" in texts and "without a source" in texts and "[S7] is not one of" in texts
    assert "quotation is not in the source" in texts and "(2010) 9 SCC 999 is not in the legal corpus" in texts
    assert len(found) == 5

    assert api.patch(url, json={"status": "approved", "base_version": 1}).status_code == 409  # read an older text
    r = api.patch(url, json={"status": "approved", "base_version": 2, "confirm_issues": True})
    assert r.json()["status"] == "approved"
    clean = api.get(f"{url}/clean").json()["content"]
    assert "[S1]" not in clean and "Invoice HY/2231" in clean
    paragraphs = [p.text for p in Docx(io.BytesIO(api.get(f"{url}/export.docx", params={"clean": True}).content)).paragraphs]
    assert "2.\tYou were reminded on 4 October 2022." in paragraphs and not any("[S1]" in p for p in paragraphs)
    log = api.get("/api/admin/audit").json()
    assert any(e["action"] == "draft.update" and e["detail"].get("issues_accepted") == 5 for e in log)


def test_versions_are_kept_and_compared(case):
    api, base, _ = case
    _, d = _write(api, base)
    url = f"/api/drafts/{d['id']}"
    api.patch(url, json={"content": "1. The sum due is Rs. 4,00,000.\n\n2. Pay in fifteen days."})
    api.patch(url, json={"content": "1. The sum due is Rs. 6,00,000.\n\n2. Pay in fifteen days."})
    assert api.patch(url, json={"content": "stale", "base_version": 2}).status_code == 409
    listed = api.get(f"{url}/versions").json()
    assert [v["number"] for v in listed] == [3, 2, 1] and listed[1]["replaced_by"]
    assert api.get(f"{url}/versions/1").json()["content"] == d["content"]
    r = api.get(f"{url}/compare", params={"old": 2, "new": 3}).json()
    assert r["summary"]["changed"] == 1 and any("4,00,000" in m for m in r["changes"][0]["material"])
    assert api.get(f"{url}/versions/9").status_code == 404
    api.patch(url, json={"status": "draft"})  # nothing changed, so no new version
    assert api.get(url).json()["version"] == 3


def test_firm_templates(case, client, register):
    api, base, _ = case
    body = {"kind": "application", "name": "Our adjournment request", "body": "# REQUEST\n\nCourt: {{court}}\n\n{{facts: Why the date does not suit}}\n\n{{ask: New date}}"}
    assert "Unknown field: {{judge}}" in api.post("/api/templates", json={**body, "body": "{{judge}} and {{facts: inline}}"}).json()["detail"]
    t = api.post("/api/templates", json=body).json()
    assert t["asks"] == ["New date"] and not t["built_in"]
    _, d = _write(api, base, kind="application", template_id=t["id"], details={"New date": "9 January 2027"})
    assert "Court: Commercial Court, Ludhiana" in d["content"] and "9 January 2027" in d["content"]

    staff, other = _member(client, api, "staff"), register("b@chambers-b.in", "Chambers B")
    assert staff.post("/api/templates", json=body).status_code == 403 and staff.put(f"/api/templates/{t['id']}", json=body).status_code == 403
    assert t["id"] in {x["id"] for x in staff.get("/api/templates").json()}
    assert t["id"] not in {x["id"] for x in other.get("/api/templates").json()}
    assert other.put(f"/api/templates/{t['id']}", json=body).status_code == 404
    mine = other.post("/api/matters", json={"title": "Theirs"}).json()["id"]
    assert other.post(f"/api/matters/{mine}/documents/write", json={"kind": "application", "template_id": t["id"]}).status_code == 404
    for path in ("issues", "versions", "versions/1", "compare?old=1&new=1", "clean"):
        assert other.get(f"/api/drafts/{d['id']}/{path}").status_code == 404
    assert other.post(f"{base}/documents/write", json={"kind": "memo"}).status_code == 404
    assert api.delete(f"/api/templates/{t['id']}").status_code == 204

    _share(api, base.rsplit("/", 1)[1], "staff@chambers-a.in", "edit")
    api.patch(f"/api/drafts/{d['id']}", json={"status": "approved", "confirm_issues": True})
    assert staff.delete(f"/api/drafts/{d['id']}").status_code == 403


def test_word_output_keeps_file_names_and_numbering():
    d = Docx(io.BytesIO(markdown_to_docx("t", "# HEAD\n\n1. First line\n2. Second, see plaint_final_v2.pdf and _this_\n\n| not a table", header="DRAFT")))
    assert [p.text for p in d.paragraphs] == ["HEAD", "1.\tFirst line", "2.\tSecond, see plaint_final_v2.pdf and this", "| not a table"]
    assert d.sections[0].header.paragraphs[0].text == "DRAFT" and round(d.sections[0].page_width.cm) == 21


def test_only_chosen_authorities_reach_the_document(register, pdf, ingest):
    from .test_research_index import _corpus

    admin, _, old, new = _corpus(register, pdf, ingest)
    base = f"/api/matters/{admin.post('/api/matters', json={'title': 'Cheque'}).json()['id']}"

    def model(user):
        assert "Omega v. Sigma" in user and "Alpha Traders" not in user
        return {"parts": [{"id": "P2", "missing": [], "paragraphs": [{"text": "The notice period runs from receipt of the memo.", "kind": "law", "citations": [
            {"source_id": "S1", "quote": "The notice period runs from receipt of the memo"}]}]}]}

    set_provider(ScriptedProvider(model))
    r, d = _write(admin, base, authority_ids=[old])
    assert d["sources"][0]["authority_id"] == old and r["validation"]["citations_verified"] == 1
    assert "overruled by Alpha Traders" in d["content"]  # later treatment is marked in the text
    assert admin.post(f"{base}/documents/write", json={"kind": "memo", "authority_ids": [new, "nope"]}).status_code == 404
