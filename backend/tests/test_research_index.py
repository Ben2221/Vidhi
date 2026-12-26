"""Phase 2: passages, provisions, citations and treatment links. All cases and Acts here are invented."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import select, text

from app import citations
from app.chunks import Numbering, judgment_passages, page_passages, provisions
from app.db import system_session
from app.models import AuthorityPassage, DocumentPassage

from .test_ai_workflows import _corpus as _source

ACT = [
    "THE SAMPLE CHEQUES ACT, 1999\nARRANGEMENT OF SECTIONS\n1. Short title.\n2. Definitions.\n138. Dishonour of cheque.\n139. Presumption.",
    "1. Short title.\u2014This Act may be called the Sample Cheques Act.\n2. Definitions.\u2014In this Act, \u201cdrawer\u201d means the person who signs\n"
    "a cheque.\n1. Subs. by Act 5 of 2002.\n138. Dishonour of cheque for insufficiency of funds.\u2014Where a cheque is returned unpaid the drawer\n"
    "shall be liable. Provided that notice is given within thirty days.",
    "1[138A. Interim payment.\u2014The Court may order the drawer to pay interim compensation.]\n139. Presumption in favour of holder.\u2014It shall be\n"
    "presumed that the holder received the cheque for a debt.",
]
JUDGMENT = [
    "IN THE SAMPLE HIGH COURT\nAlpha Traders v. Beta Mills\n1. The appellant challenges the decree.\n2. The agreement was signed on\n"
    "12. 09. 2019 at Pune and the goods were rejected.",
    "The rejection was never notified to the seller.\n3. In Gamma v. Delta, (2011) 4 SCC 123 the notice was held mandatory. We are bound by it.\n"
    "4. The decision in Omega v. Sigma AIR 1998 SC 456 stands overruled and cannot help the appellant.\n5. The appeal is dismissed.",
]


def _pages(texts):
    return list(enumerate(texts, start=1))


def test_sections_of_an_act():
    found = provisions(_pages(ACT))
    assert [p.number for p in found] == ["1", "2", "138", "138A", "139"]
    s138 = found[2]
    assert (s138.heading, s138.page) == ("Dishonour of cheque for insufficiency of funds", 2)
    assert "thirty days" in s138.text and "Interim payment" not in s138.text


def test_rules_under_an_order():
    text = "ORDER VI\n1. Pleading.\u2014Pleading shall mean plaint.\nORDER VII\n1. Particulars.\u2014The plaint shall contain.\n11. Rejection of plaint.\u2014The plaint shall be rejected."
    assert [p.number for p in provisions([(1, text)])] == ["Order VI Rule 1", "Order VII Rule 1", "Order VII Rule 11"]


def test_plain_text_is_not_mistaken_for_sections():
    assert provisions([(1, "1. The plaintiff is a company.\n2. The defendant is a firm.")]) == []


def test_judgment_paragraphs_run_over_pages():
    out = judgment_passages(_pages(JUDGMENT))
    assert [loc for loc, _, _ in out] == ["p.1 §1", "p.1 ¶1", "p.1 ¶2", "p.2 ¶3", "p.2 ¶4", "p.2 ¶5"]
    assert "12. 09. 2019" in out[2][2] and "never notified" in out[2][2]  # a date is not paragraph 12


def test_document_paragraphs_keep_their_numbers():
    body = "\n".join(f"{i}. " + "The plaintiff states a fact in this paragraph. " * 6 for i in range(1, 7))
    out = page_passages(body, 1, Numbering())
    assert out[0][0] == "paras 1-3" and all(len(t) <= 900 for _, t in out)
    clauses = page_passages("7.1 Payment is due in 45 days.\n7.2 Interest runs after that.", 1, Numbering())
    assert clauses[0][0] == "paras 7.1-7.2"
    assert len(page_passages("x" * 50_000, 1, Numbering())) > 10  # a page without spaces or sentence ends


@pytest.mark.parametrize("written, normal", [
    ("(2019) 4 SCC 123", "(2019) 4 SCC 123"), ("(2019) 4 S.C.C. 123", "(2019) 4 SCC 123"), ("(2005) 3 SCC (Cri) 77", "(2005) 3 SCC (Cri) 77"),
    ("2023 INSC 45", "2023 INSC 45"), ("2023:DHC:1234-DB", "2023:DHC:1234"), ("2022/DHC/001234", "2022:DHC:1234"),
    ("AIR 1998 SC 456", "AIR 1998 SC 456"), ("A.I.R. 1998 S.C. 456", "AIR 1998 SC 456"), ("2019 SCC OnLine Del 9876", "2019 SCC OnLine Del 9876"),
    ("[1973] Supp. SCR 1", "[1973] Supp SCR 1"), ("JT 2001 (3) SC 100", "JT 2001 (3) SC 100"), ("2010 Cri LJ 55", "2010 CriLJ 55"),
])
def test_citation_forms(written, normal):
    found = citations.find(f"as held in {written}, the rule applies")
    assert [f.normal for f in found] == ([normal] if normal else [])


def test_ordinary_text_has_no_citations():
    assert citations.find("Invoice MT/118 dated 05.01.2023 for Rs. 18,40,000; CS (COMM) No. 4521/2024; Act 26 of 1881") == []


def test_treatment_is_suggested_from_the_sentence():
    got = [(c.normal, t) for c, t, _ in citations.suggest_treatments(JUDGMENT[1])]
    assert got == [("AIR 1998 SC 456", "overruled")]


# --- through the API -----------------------------------------------------------------------------------------


def _add(admin, source_id, pdf, ingest, pages, **fields):
    r = admin.post("/api/corpus/authorities", files={"file": ("a.pdf", pdf(pages), "application/pdf")}, data={"source_id": source_id, **fields})
    assert r.status_code == 201, r.text
    ingest()
    return r.json()["id"]


def _corpus(register, pdf, ingest):
    admin, source = _source(None, register)
    admin.patch(f"/api/corpus/sources/{source['id']}", json={"name": "Invented", "terms_review_date": "2026-12-01", "commercial_use": "allowed"})
    source = source["id"]
    act = _add(admin, source, pdf, ingest, [t.replace("\u2014", " - ").replace("\u201c", '"').replace("\u201d", '"').replace(". - ", ".- ") for t in ACT],
               authority_type="act", title="Sample Cheques Act", citation="Act 99 of 1999", effective_date="1999-04-01")
    old = _add(admin, source, pdf, ingest, ["1. The notice period runs from receipt of the memo."], authority_type="judgment",
               title="Omega v. Sigma", citation="AIR 1998 SC 456; 1998 INSC 77", court_or_issuer="Sample Court", decision_date="1998-02-02")
    new = _add(admin, source, pdf, ingest, JUDGMENT, authority_type="judgment", title="Alpha Traders v. Beta Mills",
               citation="2021 INSC 900", court_or_issuer="Sample Court", decision_date="2021-05-05")
    return admin, act, old, new


def test_search_by_section_and_citation(register, pdf, ingest):
    admin, act, old, _ = _corpus(register, pdf, ingest)
    hits = admin.get("/api/research/search", params={"q": "section 138 notice"}).json()
    assert hits[0]["authority_id"] == act and hits[0]["locator"] == "s. 138" and hits[0]["provision"] == "138"
    by_citation = admin.get("/api/research/search", params={"q": "1998 INSC 77"}).json()  # a parallel citation, not in the text
    assert by_citation[0]["authority_id"] == old
    with_words = admin.get("/api/research/search", params={"q": "notice 1998 INSC 77"}).json()
    assert with_words[0]["authority_id"] == old
    assert with_words[0]["treatment_warning"]["treatment"] == "overruled"
    assert with_words[0]["treatment_warning"]["status"] == "suggested"


def test_other_words_for_the_same_thing_are_found(register, pdf, ingest):
    api = register()
    m = api.post("/api/matters", json={"title": "Synonyms"}).json()
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("a.pdf", pdf(["1. The buyer refused the consignment.", "2. Weather was fine."]))})
    ingest()
    hits = api.get(f"/api/matters/{m['id']}/search", params={"q": "purchaser rejection of goods"}).json()
    assert hits and hits[0]["page_number"] == 1 and hits[0]["locator"] == "para 1"
    with system_session() as db:
        assert db.scalars(select(DocumentPassage.seq)).all() == [0, 0]


def test_index_is_rebuilt_in_the_background(register, pdf, ingest, monkeypatch):
    from app import indexing

    admin, act, *_ = _corpus(register, pdf, ingest)
    m = admin.post("/api/matters", json={"title": "Old index"}).json()
    admin.post(f"/api/matters/{m['id']}/documents", files={"file": ("a.pdf", pdf(["The rent was paid on 3 May 2020."]))})
    ingest()
    with system_session() as db:  # as after an upgrade from a version without the index
        db.execute(text("DELETE FROM document_passages"))
        db.execute(text("UPDATE documents SET index_version = 0"))
        db.commit()
    search = lambda: admin.get(f"/api/matters/{m['id']}/search", params={"q": "when was rent paid"}).json()  # noqa: E731
    assert len(search()) == 1  # still found, from the pages
    assert indexing.refresh() == 1 and indexing.refresh() == 0
    assert len(search()) == 1
    monkeypatch.setattr(indexing, "INDEX_VERSION", 2)
    assert indexing.refresh() == 4
    assert admin.get("/api/research/search", params={"q": "section 139 presumption"}).json()[0]["provision"] == "139"


@pytest.mark.skipif(not os.environ.get("VIDHI_TEST_DATABASE_URL"), reason="needs PostgreSQL")
def test_corpus_search_can_use_the_inverted_index(register, pdf, ingest):
    from sqlalchemy import Text, cast
    from sqlalchemy.dialects.postgresql import ARRAY, dialect

    from app.retrieval import term_array

    _corpus(register, pdf, ingest)
    stmt = select(AuthorityPassage.id).where(term_array().overlap(cast(["notice"], ARRAY(Text))))
    sql = str(stmt.compile(dialect=dialect(), compile_kwargs={"literal_binds": True}))
    with system_session() as db:
        db.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(db.scalars(text("EXPLAIN " + sql)))
    assert "ix_authority_passages_term_list" in plan
