"""Phase 3: facts, evidence links, matrix and statement comparison."""

from __future__ import annotations

import pytest

from app.ai.evidence import tone_check
from app.ai.provider import set_provider

from .test_accounts import _member, _share
from .test_ai_workflows import ScriptedProvider

PLAINT = ["PLAINT\nThe plaintiff most respectfully states in this plaint and petition:\n1. The parties signed a supply agreement on 10 June 2022 at Ludhiana.\n"
          "2. The second lot of yarn was delivered to the defendant on 16 August 2022.\n3. The cause of action arose in Ludhiana."]
REPLY = ["WRITTEN STATEMENT\nThis written statement and reply is filed by the defendant.\n1. The agreement of 10 June 2022 is admitted.\n"
         "2. It is denied that the second lot was delivered on time.\n3. The second lot of yarn was delivered to the defendant on 24 August 2022."]
RECEIPT = ["Goods receipt 5571. Second lot of yarn, 400 bags, received in good condition on 16 August 2022. See Invoice No. HY/2231."]


@pytest.fixture
def case(register, pdf, ingest):
    api = register()
    m = api.post("/api/matters", json={"title": "Himgiri v. Sutlej"}).json()["id"]
    ids = {}
    for name, pages in (("plaint", PLAINT), ("reply", REPLY), ("receipt", RECEIPT)):
        ids[name] = api.post(f"/api/matters/{m}/documents", files={"file": (f"{name}.pdf", pdf(pages))}).json()["id"]
    ingest()
    return api, f"/api/matters/{m}", ids


def test_rule_based_facts_come_from_pleadings(case):
    api, base, ids = case
    r = api.post(f"{base}/facts/generate").json()
    assert r["mode"] == "rule" and "numbered paragraphs" in r["notice"]
    facts = api.get(f"{base}/facts").json()
    assert {(f["document_id"], f["kind"], f["side"]) for f in facts} == {
        (ids["plaint"], "allegation", "claimant"), (ids["reply"], "admission", "defendant"), (ids["reply"], "denial", "defendant"),
        (ids["reply"], "allegation", "defendant")}
    assert all(f["review_status"] == "suggested" and f["source_quote"] for f in facts)
    assert not any("cause of action" in f["text"] for f in facts)


def _facts_model(user):
    out = [{"text": "The second lot was delivered on 16 August 2022.", "kind": "allegation", "side": "claimant", "source_id": "P1",
            "quote": "The second lot of yarn was delivered to the defendant on 16 August 2022"},
           {"text": "The defendant is insolvent.", "kind": "fact", "side": "other", "source_id": "P1", "quote": "the defendant is insolvent and cannot pay"}]
    return {"facts": out if 'file="plaint.pdf"' in user else []}


def test_only_quoted_facts_are_kept_and_decisions_survive(case):
    api, base, _ = case
    set_provider(ScriptedProvider(_facts_model))
    r = api.post(f"{base}/facts/generate").json()
    assert (r["facts_created"], r["facts_dropped_unverified"], r["mode"]) == (1, 1, "ai")
    fact = api.get(f"{base}/facts").json()[0]
    api.patch(f"{base}/facts/{fact['id']}", json={"review_status": "rejected"})
    api.post(f"{base}/facts", json={"text": "The defendant used the yarn in September.", "side": "claimant"})
    assert api.post(f"{base}/facts/generate").json()["facts_created"] == 0
    kept = {(f["origin"], f["review_status"]) for f in api.get(f"{base}/facts").json()}
    assert kept == {("ai", "rejected"), ("manual", "approved")}


def _label(user, filename):
    return user.split(f'file="{filename}"')[0].rsplit('id="', 1)[1].split('"')[0]


def _map_model(user):
    return {"links": [
        {"fact_id": "F1", "source_id": _label(user, "receipt.pdf"), "quote": "received in good condition on 16 August 2022", "relation": "supports", "explanation": "Same date."},
        {"fact_id": "F1", "source_id": _label(user, "reply.pdf"), "quote": "delivered to the defendant on 24 August 2022", "relation": "contradicts", "explanation": "Later date."},
        {"fact_id": "F1", "source_id": _label(user, "reply.pdf"), "quote": "words that are not in the reply", "relation": "supports", "explanation": ""},
        {"fact_id": "F9", "source_id": "S1", "quote": "received in good condition", "relation": "supports", "explanation": ""}]}


def test_matrix_shows_support_conflict_and_gaps(case):
    api, base, ids = case
    a = api.post(f"{base}/facts", json={"text": "The second lot of yarn was delivered on 16 August 2022.", "kind": "allegation", "side": "claimant"}).json()
    set_provider(ScriptedProvider(_map_model))
    r = api.post(f"{base}/evidence/map").json()
    assert (r["links_created"], r["links_dropped_unverified"]) == (2, 2)
    b = api.post(f"{base}/facts", json={"text": "The driver was Mohan Lal.", "side": "claimant"}).json()
    rows = {x["fact"]["id"]: x for x in api.get(f"{base}/evidence/matrix").json()["rows"]}
    assert {(x["document_id"], x["relation"]) for x in rows[a["id"]]["links"]} == {(ids["receipt"], "supports"), (ids["reply"], "contradicts")}
    assert (rows[a["id"]]["state"], rows[a["id"]]["gap"], rows[b["id"]]["state"], rows[b["id"]]["gap"]) == ("disputed", False, "no support found", True)

    # The exported matrix holds approved links only.
    draft = api.post(f"{base}/evidence/matrix/draft").json()
    assert "2 suggestion(s) awaiting review" in draft["content"] and "receipt.pdf" not in draft["content"]
    for x in rows[a["id"]]["links"]:
        api.patch(f"{base}/evidence/links/{x['id']}", json={"review_status": "approved"})
    draft = api.post(f"{base}/evidence/matrix/draft").json()
    assert "receipt.pdf, p.1 [E1]" in draft["content"] and "Disputed" in draft["content"]
    # Mapping again keeps reviewed links and does not repeat them.
    assert api.post(f"{base}/evidence/map").json()["links_created"] == 0
    assert len(api.get(f"{base}/evidence/matrix").json()["rows"][0]["links"]) == 2


def test_offline_mapping_never_claims_support(case):
    api, base, _ = case
    api.post(f"{base}/facts", json={"text": "The second lot of yarn was received on 16 August 2022."})
    api.post(f"{base}/evidence/map")
    links = api.get(f"{base}/evidence/matrix").json()["rows"][0]["links"]
    assert links and {x["relation"] for x in links} == {"mentions"}


def test_manual_link_needs_a_real_quotation_and_protects_its_fact(case):
    api, base, ids = case
    api.post(f"{base}/facts/generate")
    fact = next(f for f in api.get(f"{base}/facts").json() if f["document_id"] == ids["plaint"])
    link = {"fact_id": fact["id"], "document_id": ids["receipt"], "page_number": 1, "relation": "supports", "quote": "received in good condition"}
    assert api.post(f"{base}/evidence/links", json={**link, "quote": "not on this page at all"}).status_code == 422
    assert api.post(f"{base}/evidence/links", json={**link, "page_number": 9}).status_code == 404
    assert api.post(f"{base}/evidence/links", json=link).status_code == 201
    api.post(f"{base}/facts/generate")
    assert fact["id"] in {f["id"] for f in api.get(f"{base}/facts").json()}


def test_statement_comparison_offline_and_with_a_model(case):
    api, base, ids = case
    both = [ids["plaint"], ids["reply"]]
    r = api.post(f"{base}/statements/compare", json={"document_ids": [*both, ids["receipt"]]}).json()
    assert r["mode"] == "rule"
    found = api.get(f"{base}/findings").json()
    clash = next(f for f in found if f["kind"] == "inconsistency")
    assert "16 August 2022" in clash["text"] and "24 August 2022" in clash["text"] and "may be the same event" in clash["text"]
    assert len(clash["citations"]) == 2 and any("Invoice No. HY/2231" in f["text"] for f in found if f["kind"] == "missing")
    api.patch(f"{base}/findings/{clash['id']}", json={"review_status": "rejected"})
    assert api.post(f"{base}/statements/compare", json={"document_ids": both}).json()["created"] == 0  # not raised again

    def model(user):
        p, w = _label(user, "plaint.pdf"), _label(user, "reply.pdf")
        a, b = {"source_id": p, "quote": "delivered to the defendant on 16 August 2022"}, {"source_id": w, "quote": "It is denied that the second lot was delivered on time"}
        return {"missing": [], "inconsistencies": [
            {"kind": "conflict", "text": "The defendant lied about the second lot.", "citations": [a, b]},
            {"kind": "conflict", "text": "Only one side is quoted.", "citations": [a]}]}

    set_provider(ScriptedProvider(model))
    r = api.post(f"{base}/statements/compare", json={"document_ids": both}).json()
    assert (r["created"], r["dropped_unverified"]) == (1, 1)
    f = api.get(f"{base}/findings").json()[0]
    assert "accusation" in f["checks"][0]
    f = api.patch(f"{base}/findings/{f['id']}", json={"text": "The plaint and the written statement differ on delivery."}).json()
    assert f["checks"] == [] and f["review_status"] == "approved"


def test_tone_check_allows_words_the_document_uses():
    assert tone_check("The reply calls the receipt forged.", ["the receipt is forged"]) == []
    assert tone_check("The receipt was forged.", ["the signature is not ours"])


def test_who_may_do_what(case, client, register):
    api, base, ids = case
    mid = base.rsplit("/", 1)[1]
    api.post(f"{base}/facts/generate")
    fact = api.get(f"{base}/facts").json()[0]
    staff, viewer, other = _member(client, api, "staff"), _member(client, api, "advocate", "v@chambers-a.in"), register("b@chambers-b.in", "Chambers B")
    _share(api, mid, "staff@chambers-a.in", "edit")
    _share(api, mid, "v@chambers-a.in", "view")
    url = f"{base}/facts/{fact['id']}"
    assert staff.patch(url, json={"review_status": "approved"}).status_code == 403
    assert staff.patch(url, json={"text": "Edited by a clerk, so it needs review."}).json()["review_status"] == "suggested"
    assert viewer.get(f"{base}/evidence/matrix").status_code == 200 and viewer.post(f"{base}/facts/generate").status_code in (403, 404)
    for method, path in (("get", "/facts"), ("get", "/findings"), ("get", "/evidence/matrix"), ("post", "/evidence/map"), ("post", "/evidence/matrix/draft")):
        assert getattr(other, method)(base + path).status_code == 404
    m2 = other.post("/api/matters", json={"title": "Theirs"}).json()["id"]
    assert other.post(f"/api/matters/{m2}/statements/compare", json={"document_ids": [ids["plaint"]]}).status_code == 404
    assert other.patch(f"/api/matters/{m2}/facts/{fact['id']}", json={"text": "taken over"}).status_code == 404
