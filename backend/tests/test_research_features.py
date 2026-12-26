"""Citation checks, treatment review, provision dates, summaries, comparison and saved conversations."""

from __future__ import annotations

import pytest

from app.ai.provider import set_provider
from app.config import get_settings

from .test_ai_workflows import ScriptedProvider, _setup
from .test_research_index import _corpus


def test_citation_check_finds_reports_and_warns(register, pdf, ingest):
    admin, _, old, new = _corpus(register, pdf, ingest)
    text = "We rely on Omega v. Sigma AIR 1998 SC 456, on 2021 INSC 900 and on (2010) 9 SCC 999. See again A.I.R. 1998 S.C. 456."
    got = {c["citation"]: c for c in admin.post("/api/research/citations/check", json={"text": text}).json()}
    assert set(got) == {"AIR 1998 SC 456", "2021 INSC 900", "(2010) 9 SCC 999"}
    assert got["2021 INSC 900"]["authority"]["id"] == new and got["2021 INSC 900"]["warning"] is None
    assert got["(2010) 9 SCC 999"]["found"] is False
    warning = got["AIR 1998 SC 456"]["warning"]
    assert warning["treatment"] == "overruled" and "not yet checked" in warning["text"]


def test_treatment_is_reviewed_by_corpus_admins(register, pdf, ingest):
    admin, _, old, new = _corpus(register, pdf, ingest)
    other = register("adv@chambers-b.in", "Chambers B")
    waiting = admin.get("/api/corpus/treatments").json()
    assert [(t["treatment"], t["target_id"], t["by_id"]) for t in waiting] == [("overruled", old, new)]
    tid = waiting[0]["id"]
    assert other.get("/api/corpus/treatments").status_code == 403
    assert other.patch(f"/api/corpus/treatments/{tid}", json={"status": "verified"}).status_code == 403

    admin.patch(f"/api/corpus/treatments/{tid}", json={"status": "verified"})
    d = other.get(f"/api/corpus/authorities/{old}").json()
    assert d["treatment_warning"]["text"].startswith("Overruled by Alpha Traders v. Beta Mills")
    admin.patch(f"/api/corpus/treatments/{tid}", json={"status": "rejected"})
    assert other.get(f"/api/corpus/authorities/{old}").json()["treatment_warning"] is None

    body = {"citation": "1998 INSC 77", "treatment": "distinguished", "quote": "The decision in Omega v. Sigma"}
    assert admin.post(f"/api/corpus/authorities/{new}/treatments", json={**body, "quote": "words that are not there"}).status_code == 422
    assert admin.post(f"/api/corpus/authorities/{new}/treatments", json=body).status_code == 201
    d = other.get(f"/api/corpus/authorities/{old}").json()
    assert [t["treatment"] for t in d["treatments"]] == ["distinguished"] and d["treatment_warning"] is None
    cites = other.get(f"/api/corpus/authorities/{new}").json()["cites"]
    assert {(c["citation"], c["authority_id"]) for c in cites} == {("(2011) 4 SCC 123", None), ("AIR 1998 SC 456", old)}


def test_provision_dates_need_a_source_and_drive_search(register, pdf, ingest):
    from app import indexing

    admin, act, *_ = _corpus(register, pdf, ingest)
    p = next(p for p in admin.get(f"/api/corpus/authorities/{act}").json()["provisions"] if p["number"] == "138A")
    url = f"/api/corpus/provisions/{p['id']}"
    assert admin.patch(url, json={"effective_from": "2018-09-01"}).status_code == 422
    body = {"effective_from": "2018-09-01", "amendment_source": "Sample Amendment Act 20 of 2018, s. 3"}
    assert admin.patch(url, json=body).status_code == 200
    find = lambda day: {h.get("provision") for h in admin.get("/api/research/search", params={"q": "interim compensation", "as_of": day}).json()}  # noqa: E731
    assert "138A" in find("2020-01-01") and "138A" not in find("2010-01-01")
    # What people recorded survives a rebuild of the index.
    indexing.INDEX_VERSION += 1
    try:
        indexing.refresh()
    finally:
        indexing.INDEX_VERSION -= 1
    assert "138A" not in find("2010-01-01")


def _part(text, quote, kind="law"):
    return [{"text": text, "kind": kind, "citations": [{"source_id": "S2", "quote": quote}]}]


def test_judgment_summary_is_checked_and_shared(register, pdf, ingest):
    admin, act, _, new = _corpus(register, pdf, ingest)
    url = f"/api/research/authorities/{new}/summary"
    assert admin.post(url).status_code == 503  # no model: no summary, rather than a guess
    assert admin.post(f"/api/research/authorities/{act}/summary").status_code == 422
    empty = dict.fromkeys(("facts", "issues", "arguments", "holding", "reasons", "relief", "statutes"), [])
    model = ScriptedProvider(lambda user: {**empty, "facts": _part("The appellant challenges the decree.", "The appellant challenges the decree", "fact"),
                                           "holding": _part("The court followed (2015) 7 SCC 777.", "The appellant challenges the decree")})
    set_provider(model)
    s = admin.post(url).json()
    parts = {p["key"]: p["statements"] for p in s["parts"]}
    assert parts["facts"][0]["supported"] and parts["facts"][0]["citations"][0]["authority_id"] == new
    assert "not in the sources: (2015) 7 SCC 777" in parts["holding"][0]["checks"][0]
    assert s["validation"]["passed"] is False
    other = register("adv@chambers-b.in", "Chambers B")
    assert other.post(url).json()["parts"] == s["parts"] and len(model.calls) == 1  # made once
    assert other.get(f"/api/corpus/authorities/{new}").json()["summary"]["parts"] == s["parts"]


def test_compare_judgments(register, pdf, ingest):
    admin, act, old, new = _corpus(register, pdf, ingest)
    assert admin.post("/api/research/compare", json={"authority_ids": [old, old], "question": "notice period"}).status_code == 422
    assert admin.post("/api/research/compare", json={"authority_ids": [old, act], "question": "notice period"}).status_code == 422
    r = admin.post("/api/research/compare", json={"authority_ids": [old, new], "question": "when must notice be given"}).json()
    draft = admin.get(f"/api/drafts/{r['draft_id']}").json()
    assert r["degraded"] and draft["kind"] == "case_comparison" and draft["status"] == "draft"
    assert "Omega v. Sigma" in draft["content"] and "May have been overruled" in draft["content"]


def test_research_note_carries_the_treatment_warning(register, pdf, ingest):
    admin, _, old, _ = _corpus(register, pdf, ingest)

    def note(user):
        label = user.split('authority="Omega v. Sigma"')[0].rsplit('id="', 1)[1].split('"')[0]
        return {"title": "Notice", "status": "answered", "gaps": [], "contrary_or_limiting": [], "issues": [{"issue": "Start", "statements": [
            {"text": "The notice period runs from receipt of the memo.", "kind": "law",
             "citations": [{"source_id": label, "quote": "The notice period runs from receipt of the memo"}]}]}]}

    set_provider(ScriptedProvider(note))
    r = admin.post("/api/research/notes", json={"question": "when does the notice period run"}).json()
    st = r["issues"][0]["statements"][0]
    assert st["supported"] and any("May have been overruled" in c for c in st["checks"])
    assert r["validation"]["statements_to_check"] == 1 and "May have been overruled" in r["markdown"]


def test_coverage_says_what_the_corpus_holds(register, pdf, ingest):
    api = register("adv@chambers-b.in", "Chambers B")
    assert api.get("/api/research/coverage").json()["total"] == 0
    _corpus(register, pdf, ingest)
    c = api.get("/api/research/coverage").json()
    assert c["total"] == 3 and c["sources"] == ["Invented"]
    j = next(g for g in c["groups"] if g["type"] == "judgment")
    assert (j["count"], j["from"], j["to"]) == (2, "1998-02-02", "2021-05-05")


def _answer(user):
    return {"status": "answered", "statements": [{"text": "The goods were delivered on 2 June 2021.", "kind": "fact", "citations": [
        {"source_id": "S1", "quote": "The goods were delivered on 2 June 2021"}]}], "conflicts": [], "missing_evidence": [], "uncertainty": ""}


def test_conversation_is_saved_private_and_used_for_follow_ups(register, case_pdf, ingest):
    api = register()
    m, _ = _setup(api, case_pdf, ingest)
    base = f"/api/matters/{m['id']}"
    c = api.post(f"{base}/conversations", json={"title": "Delivery"}).json()
    model = ScriptedProvider(_answer)
    set_provider(model)
    api.post(f"{base}/ask", json={"question": "When were the goods delivered?", "conversation_id": c["id"]})
    # Nothing in this question names the subject; the one before does.
    r = api.post(f"{base}/ask", json={"question": "Where was that?", "conversation_id": c["id"]}).json()
    assert r["sources"]
    prompt = model.calls[1]["user"]
    assert "Advocate asked: When were the goods delivered?" in prompt.split("<earlier>")[1].split("</earlier>")[0]
    saved = api.get(f"{base}/conversations/{c['id']}").json()
    assert [t["question"] for t in saved["turns"]] == ["When were the goods delivered?", "Where was that?"]
    assert saved["turns"][0]["answer"]["statements"][0]["citations"][0]["page_number"] == 2

    other = register("b@chambers-b.in", "Chambers B")
    assert other.get(f"{base}/conversations/{c['id']}").status_code == 404
    m2 = api.post("/api/matters", json={"title": "Another"}).json()
    assert api.post(f"/api/matters/{m2['id']}/ask", json={"question": "When was it?", "conversation_id": c["id"]}).status_code == 404
    assert api.delete(f"{base}/conversations/{c['id']}").status_code == 204
    assert api.get(f"{base}/conversations").json() == []
    assert len(api.get(f"{base}/ai-executions").json()) == 2  # the record of the runs stays


def test_a_colleague_cannot_open_my_conversation(register, client, case_pdf, ingest):
    from .test_accounts import _member

    api = register()
    m, _ = _setup(api, case_pdf, ingest)
    c = api.post(f"/api/matters/{m['id']}/conversations", json={"title": "Private"}).json()
    colleague = _member(client, api, "admin")
    assert colleague.get(f"/api/matters/{m['id']}").status_code == 200
    assert colleague.get(f"/api/matters/{m['id']}/conversations/{c['id']}").status_code == 404


def test_expansion_and_reranking_are_optional(register, case_pdf, ingest, monkeypatch):
    api = register()
    m, _ = _setup(api, case_pdf, ingest)

    def model(user):
        if "<sources>" not in user:
            return {"searches": ["goods delivered Okhla"]}
        return {"best_first": ["S1", "S999"]} if "Question from" not in user else _answer(user)

    p = ScriptedProvider(model)
    set_provider(p)
    api.post(f"/api/matters/{m['id']}/ask", json={"question": "goods delivered when"})
    assert len(p.calls) == 1  # off by default
    monkeypatch.setattr(get_settings(), "query_expansion", "model")
    monkeypatch.setattr(get_settings(), "rerank", "model")
    r = api.post(f"/api/matters/{m['id']}/ask", json={"question": "zzz unknown words"}).json()
    assert r["sources"] and r["status"] == "answered"  # found only through the other wording


@pytest.mark.parametrize("text, normal", [("no citations here", 0), ("2021 INSC 900 and (2021) INSC 900", 1)])
def test_check_counts_each_case_once(register, text, normal):
    assert len(register().post("/api/research/citations/check", json={"text": text}).json()) == normal
