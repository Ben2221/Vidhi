"""Regression tests for the second stabilisation batch (audit findings D1, D4, D6, D7, D8, D9, S6)."""

from __future__ import annotations

import io
import json
import subprocess
import zipfile

import pytest

from app.ai.provider import set_provider
from app.ai.validation import statement_checks, validate_statements

from .test_ai_workflows import ScriptedProvider, _corpus
from .test_phase1_fixes import _matter, _upload


def _st(text, quote, kind="fact", sid="S1"):
    return {"text": text, "kind": kind, "citations": [{"source_id": sid, "quote": quote}]}


# --- D1: a real quotation under a false statement -------------------------------------------

NOTICE = "A legal notice was issued on 10/01/2022 demanding the balance of Rs. 12,00,000 with interest at 12% per annum."


@pytest.mark.parametrize("text, expected", [
    ("The notice was issued on 10 January 2022.", None),
    ("The notice demanded Rs. 12 lakh.", None),
    ("The notice demanded Rs. 12,00,000 with 12 per cent interest.", None),
    ("The notice was issued on 10 January 2021.", "Date not in the quoted text: 10.01.2021"),
    ("The notice demanded Rs. 21,00,000.", "Figure not in the quoted text: Rs. 21,00,000"),
    ("The notice claimed interest at 18%.", "Figure not in the quoted text: 18%"),
    ("No legal notice was issued.", "The statement is negative but the quoted text is not"),
])
def test_statement_is_compared_with_its_quote(text, expected):
    st = _st(text, NOTICE)
    v = validate_statements([st], {"S1": NOTICE}, {"S1": "document"})
    assert st["citations"][0]["verified"] and st["supported"] is True
    assert st["checks"] == ([expected] if expected else [])
    assert v["passed"] is (expected is None) and v["statements_to_check"] == (1 if expected else 0)


def test_words_and_indian_digits_count_as_the_same_figure():
    assert statement_checks("The payment was Rs. 5 lakh.", ["he paid rupees five lakh in cash"]) == []
    assert statement_checks("The deed is dated 12.03.2021.", ["यह विलेख १२.०३.२०२१ को"]) == []


def test_law_must_rest_on_an_authority():
    text = "The plaintiff submits that interest is payable at eighteen percent."
    st = _st("Interest is payable at eighteen percent.", text, kind="law")
    v = validate_statements([st], {"S1": text}, {"S1": "document"})
    assert st["supported"] is False and v["unsupported_statements"] == 1 and v["passed"] is False
    assert st["checks"][0] == "Cites a case document, not a legal authority"
    assert validate_statements([st], {"S1": text}, {"S1": "authority"})["passed"]


def test_conflicts_carry_checked_quotes(register, case_pdf, ingest):
    api = register()
    mid = _matter(api)
    _upload(api, mid, case_pdf)
    ingest()

    def answer(user):
        return {"status": "answered", "statements": [], "missing_evidence": [], "uncertainty": "", "conflicts": [
            {"text": "Delivery dates differ.", "kind": "conflict",
             "citations": [{"source_id": "S1", "quote": "this text is in no document at all"}]}]}

    set_provider(ScriptedProvider(answer))
    r = api.post(f"/api/matters/{mid}/ask", json={"question": "When were the goods delivered to the warehouse?"}).json()
    assert r["conflicts"][0]["supported"] is False and r["validation"]["passed"] is False


# --- D4: replaced versions -------------------------------------------------------------------

AGREEMENT = ("SUPPLY AGREEMENT between Acme Traders and Zenith Industries for supply of steel rods.\n"
             "The purchase price payable by the buyer is Rs. {price} on or before {day}.")


def _two_versions(api, pdf, ingest):
    mid = _matter(api)
    old = _upload(api, mid, pdf([AGREEMENT.format(price="5,00,000", day="01.02.2021")]), "agreement.pdf")
    new = _upload(api, mid, pdf([AGREEMENT.format(price="7,00,000", day="01.03.2021")]), "agreement.pdf")
    ingest()
    return mid, old, new


def test_answers_use_the_newest_version(register, pdf, ingest):
    api = register()
    mid, old, new = _two_versions(api, pdf, ingest)
    q = {"question": "What purchase price is payable by the buyer?"}
    r = api.post(f"/api/matters/{mid}/ask", json=q).json()
    assert {s["document_id"] for s in r["sources"]} == {new["id"]}
    assert "Older versions were not used: agreement.pdf (version 1)." in r["notice"]
    both = api.post(f"/api/matters/{mid}/ask", json={**q, "include_older_versions": True}).json()
    assert {s["document_id"]: s["superseded"] for s in both["sources"]} == {old["id"]: True, new["id"]: False}
    chosen = api.post(f"/api/matters/{mid}/ask", json={**q, "document_ids": [old["id"]]}).json()
    assert {s["document_id"] for s in chosen["sources"]} == {old["id"]}


def test_chronology_and_review_use_the_newest_version(register, pdf, ingest):
    api = register()
    mid, old, new = _two_versions(api, pdf, ingest)
    r = api.post(f"/api/matters/{mid}/chronology/generate").json()
    assert r["older_versions_excluded"] == 1 and "agreement.pdf (version 1)" in r["notice"]
    assert {e["document_id"] for e in api.get(f"/api/matters/{mid}/events").json()} == {new["id"]}
    set_provider(ScriptedProvider(lambda u: {"overview": [], "contradictions": [], "missing_evidence": [],
                                             "opposing_arguments": [], "questions_for_client": []}))
    review = api.post(f"/api/matters/{mid}/case-review", json={}).json()
    assert "agreement.pdf (version 1)" in review["notice"]


def test_events_approved_on_an_older_version_are_not_suggested_again(register, pdf, ingest):
    api = register()
    mid = _matter(api)
    page = "The goods were delivered on 2 June 2021 at the Okhla warehouse of the defendant company."
    _upload(api, mid, pdf([page]), "note.pdf")
    ingest()
    api.post(f"/api/matters/{mid}/chronology/generate")
    e = api.get(f"/api/matters/{mid}/events").json()[0]
    api.patch(f"/api/matters/{mid}/events/{e['id']}", json={"review_status": "approved"})
    _upload(api, mid, pdf([page + "\nSigned by the manager."]), "note.pdf")
    ingest()
    r = api.post(f"/api/matters/{mid}/chronology/generate").json()
    assert r["events_already_reviewed"] == 1 and r["events_created"] == 0


def test_different_files_with_one_name_are_all_used(register, pdf, ingest):
    api = register()
    mid = _matter(api)
    a = _upload(api, mid, pdf(["Bank statement showing a transfer of money to Zenith Industries in March."]), "scan.pdf")
    b = _upload(api, mid, pdf(["Medical certificate issued by Dr. Rao for the witness Mohan after a transfer."]), "scan.pdf")
    ingest()
    hits = api.get(f"/api/matters/{mid}/search", params={"q": "transfer"}).json()
    assert {h["document_id"] for h in hits} == {a["id"], b["id"]}


# --- D9: Indian scripts ------------------------------------------------------------------------


@pytest.mark.parametrize("text, query", [
    ("வாதி பிரதிவாதிக்கு அறிவிப்பு அனுப்பினார்", "அறிவிப்பு"),
    ("বাদী বিবাদীকে নোটিশ পাঠিয়েছেন", "নোটিশ"),
    ("వాది ప్రతివాదికి నోటీసు పంపారు", "నోటీసు"),
    ("वादी ने प्रतिवादी को नोटिस भेजा।", "नोटिस"),
    ("مدعی نے مدعا علیہ کو نوٹس بھیجا۔", "نوٹس"),
])
def test_search_works_in_indian_scripts(text, query):
    from app.retrieval import Passage, _bm25, tokenize

    other = Passage("D:2", "Unrelated English text about a warehouse lease.")
    assert [p.source_id for p in _bm25(query, [Passage("D:1", text), other], 5)] == ["D:1"]
    assert tokenize(query) == [query]  # one word, not split at vowel signs


def test_indian_script_pages_are_not_marked_as_scans():
    from app.scripts_text import meaningful_chars

    assert meaningful_chars("வாதி பிரதிவாதிக்கு அறிவிப்பு அனுப்பினார்") >= 25
    assert meaningful_chars("।।  -- ॥ ..") == 0


# --- S6: hostile or unreadable files --------------------------------------------------------------


def _docx(extra: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"<w/>")
        for name, data in extra.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_docx_that_expands_too_far_is_rejected(register, monkeypatch):
    from app.ingestion import extract

    monkeypatch.setattr(extract, "MAX_DOCX_XML_BYTES", 1000)
    api = register()
    mid = _matter(api)
    r = api.post(f"/api/matters/{mid}/documents",
                 files={"file": ("bomb.docx", _docx({"word/styles.xml": b" " * 100_000}), "application/octet-stream")})
    assert r.status_code == 422 and "too large when unpacked" in r.text


def _encrypted(data: bytes, password: str, algorithm: str = "AES-256") -> bytes:
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    w.encrypt(user_password=password, owner_password="owner", algorithm=algorithm)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def test_password_protected_pdf_fails_once_with_a_clear_message(register, case_pdf, ingest):
    api = register()
    mid = _matter(api)
    _upload(api, mid, _encrypted(case_pdf, "secret"), "locked.pdf")
    _upload(api, mid, _encrypted(case_pdf, ""), "print-restricted.pdf")
    ingest()
    docs = {d["filename"]: d for d in api.get(f"/api/matters/{mid}/documents").json()}
    assert docs["locked.pdf"]["status"] == "failed"
    assert docs["locked.pdf"]["error"].startswith("This PDF is password-protected.")
    assert docs["print-restricted.pdf"]["status"] == "ready" and docs["print-restricted.pdf"]["page_count"] == 2


def test_page_limit(pdf):
    from app.ingestion.extract import FileRejected, extract

    with pytest.raises(FileRejected, match="limit is 2"):
        extract(".pdf", pdf(["a", "b", "c"]), max_pages=2)


def _isolated(monkeypatch, **env):
    from app.config import get_settings

    monkeypatch.setenv("VIDHI_PARSER_ISOLATION", "true")
    for k, v in env.items():
        monkeypatch.setenv(f"VIDHI_{k}", v)
    get_settings.cache_clear()


def test_isolated_parser_gives_the_same_pages(case_pdf, monkeypatch):
    from app.ingestion import extract, isolate

    _isolated(monkeypatch)
    assert isolate.extract(".pdf", case_pdf) == extract.extract(".pdf", case_pdf)
    with pytest.raises(extract.FileRejected, match="password"):
        isolate.extract(".pdf", _encrypted(case_pdf, "secret"))


def test_isolated_parser_is_limited_and_gets_no_secrets(monkeypatch):
    from app.ingestion import isolate
    from app.ingestion.extract import FileRejected

    _isolated(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    seen = {}

    def slow(cmd, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(isolate.subprocess, "run", slow)
    with pytest.raises(FileRejected, match="too long"):
        isolate.extract(".pdf", b"%PDF-")
    assert seen["timeout"] > 0
    assert not [k for k in seen["env"] if k.startswith(("VIDHI_", "ANTHROPIC"))]


# --- D6, D8 ------------------------------------------------------------------------------------------


def test_first_appeals_warn_about_commercial_disputes(register):
    api = register()
    rules = {r["key"]: r for r in api.get("/api/limitation-rules").json()["rules"]}
    from datetime import date

    from app.diary import compute

    for key in ("appeal_high_court", "appeal_other_court"):
        assert "60 days" in rules[key]["note"]
        assert any("Commercial Courts Act" in w for w in compute(key, date(2026, 1, 5)).warnings)
    assert "not yet been reviewed by an advocate" in compute("review", date(2026, 1, 5)).basis()


def test_law_as_it_stood_on_a_date(client, register, pdf, ingest):
    admin, src = _corpus(client, register)
    admin.patch(f"/api/corpus/sources/{src['id']}", json={"name": "India Code", "terms_review_date": "2026-12-01",
                                                          "terms_reviewed_by": "Counsel", "commercial_use": "allowed"})

    def add(rate, effective, supersedes=None):
        form = {"source_id": src["id"], "authority_type": "act", "title": "Sample Act", "effective_date": effective}
        if supersedes:
            form["supersedes_id"] = supersedes
        data = pdf([f"2. Interest on delayed payment shall be payable at {rate} percent per annum."])
        r = admin.post("/api/corpus/authorities", data=form, files={"file": ("a.pdf", data, "application/pdf")})
        assert r.status_code == 201, r.text
        ingest()
        return r.json()["id"]

    v1 = add("twelve", "2000-01-01")
    v2 = add("eighteen", "2010-01-01", v1)

    def found(**params):
        return {h["authority_id"] for h in admin.get("/api/research/search", params={"q": "interest delayed payment", **params}).json()}

    assert found() == {v2}
    assert found(as_of="2005-06-01") == {v1}
    assert found(as_of="2010-01-01") == {v2}
    assert found(as_of="1999-12-31") == set()
    assert found(date_from="2009-01-01") == {v2} and found(date_from="2011-01-01") == set()
    note = admin.post("/api/research/notes", json={"question": "interest on delayed payment", "as_of": "2005-06-01"}).json()
    assert {s["authority_id"] for s in note["sources"]} == {v1}
    json.dumps(note)


# --- Word files (T9) --------------------------------------------------------------------------------


def _word_file() -> bytes:
    import io

    import docx

    d = docx.Document()
    d.add_paragraph("The supply agreement was signed on 4 January 2021 at Pune.")
    t = d.add_table(rows=1, cols=3)
    t.cell(0, 0).merge(t.cell(0, 1)).text = "Price"
    t.cell(0, 2).text = "Rs. 5,00,000"
    d.add_paragraph("The goods were delivered on 2 June 2021 to the buyer.")
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def test_word_tables_stay_where_they_are_in_the_document():
    from app.ingestion.extract import extract_docx

    text = extract_docx(_word_file())[0].text
    assert text.index("supply agreement") < text.index("Price | Rs. 5,00,000") < text.index("goods were delivered")
    assert text.count("Price") == 1  # a merged cell is read once


def test_word_files_are_cited_by_part_not_page(register, ingest):
    api = register()
    m = api.post("/api/matters", json={"title": "Word matter"}).json()
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("agreement.docx", _word_file(), "application/octet-stream")})
    ingest()
    api.post(f"/api/matters/{m['id']}/chronology/generate")
    events = api.get(f"/api/matters/{m['id']}/events").json()
    assert events and {e["document_name"] for e in events} == {"agreement.docx"}
    draft = api.post(f"/api/matters/{m['id']}/drafts/list-of-dates", json={"include_unreviewed": True}).json()
    assert "agreement.docx, part 1" in draft["content"] and "p.1" not in draft["content"]


def test_place_names():
    from app.labels import place

    assert (place("a.pdf", 3), place("a.PDF", 3, 4), place("a.pdf", 3, long=True)) == ("p.3", "pp.3-4", "page 3")
    assert (place("a.docx", 3), place("a.docx", 3, 4), place("a.docx", 3, 3)) == ("part 3", "parts 3-4", "part 3")
