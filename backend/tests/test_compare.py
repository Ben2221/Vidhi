"""Document comparison: alignment across page breaks, word diffs, material-change flags, API and report."""

from __future__ import annotations

from app.compare import compare, paragraphs, report_markdown, word_diff

V1 = [
    (1, "SUPPLY AGREEMENT\n1. The Supplier shall deliver 40,000 metres of fabric.\n"
        "2. Payment is due within 45 days of each delivery.\n3. The price is Rs. 18,40,000 for the first consignment."),
    (2, "4. Disputes shall be referred to arbitration at New Delhi.\n5. This agreement is dated 05.01.2023."),
]
V2 = [
    (1, "SUPPLY AGREEMENT\n1. The Supplier shall deliver 40,000 metres of fabric.\n"
        "2. Payment may be made within 60 days of each delivery.\n3. The price is Rs. 19,40,000 for the first consignment.\n"
        "4. Disputes shall be referred"),
    (2, "to arbitration at New Delhi.\n5. This agreement is dated 06.01.2023.\n6. Time is of the essence."),
]


def test_paragraphs_join_across_page_breaks():
    units = paragraphs(V2)
    four = next(u for u in units if u.text.startswith("4."))
    assert four.text == "4. Disputes shall be referred to arbitration at New Delhi."
    assert (four.page, four.end_page) == (1, 2)


def test_compare_finds_changes_and_flags_material_ones():
    cmp = compare(V1, V2)
    s = cmp.summary()
    assert s == {"changed": 3, "added": 1, "removed": 0, "moved": 0, "unchanged": 3, "material": 3}
    by_start = {c.new.text[:2]: c for c in cmp.changes if c.new}
    pay = by_start["2."]
    assert any("Wording that can change meaning: may" in m for m in pay.material)
    assert any(seg.op == "delete" and "45" in seg.text for seg in pay.segments)
    assert any(seg.op == "insert" and "60" in seg.text for seg in pay.segments)
    assert any(m == "Amount: Rs. 18,40,000 → Rs. 19,40,000" for m in by_start["3."].material)
    assert any(m.startswith("Date: 05.01.2023 → 06.01.2023") for m in by_start["5."].material)
    assert by_start["6."].kind == "added"
    # Paragraph 4 only moved across a page break: not a change.
    assert "4." not in by_start


def test_moved_paragraph_detected():
    a = [(1, "1. Alpha clause text here.\n\n2. Beta clause text here.\n\n3. Gamma clause text here.")]
    b = [(1, "1. Alpha clause text here.\n\n3. Gamma clause text here.\n\n2. Beta clause text here.")]
    cmp = compare(a, b)
    assert [c.kind for c in cmp.changes] == ["moved"]


def test_word_diff_and_report():
    segs = word_diff("The defendant shall not pay", "The defendant shall pay")
    assert [(s.op, s.text) for s in segs] == [("equal", "The defendant shall"), ("delete", "not"), ("equal", "pay")]
    md = report_markdown("old.pdf", "new.pdf", compare(V1, V2), None)
    assert "# DOCUMENT COMPARISON" in md and "## Material changes" in md
    assert "**45**" in md and "**60**" in md
    assert "| p. 1 | p. 1 |" in md


def test_compare_api_and_draft(register, pdf, ingest):
    api = register()
    m = api.post("/api/matters", json={"title": "Agreement review"}).json()
    for pages in ([t for _, t in V1], [t for _, t in V2]):
        r = api.post(f"/api/matters/{m['id']}/documents", files={"file": ("agreement.pdf", pdf(pages), "application/pdf")})
        assert r.status_code == 201, r.text
    ingest()
    docs = sorted(api.get(f"/api/matters/{m['id']}/documents").json(), key=lambda d: d["version"])
    assert [d["version"] for d in docs] == [1, 2]

    body = {"old_document_id": docs[0]["id"], "new_document_id": docs[1]["id"]}
    r = api.post(f"/api/matters/{m['id']}/compare", json=body).json()
    assert r["summary"]["material"] == 3 and r["old"]["version"] == 1 and "draft_id" not in r
    assert any(c["kind"] == "added" and c["new"]["text"].startswith("6.") for c in r["changes"])

    saved = api.post(f"/api/matters/{m['id']}/compare", json={**body, "save_draft": True}).json()
    d = api.get(f"/api/drafts/{saved['draft_id']}").json()
    assert d["kind"] == "comparison" and "Rs. 19,40,000" in d["content"]
    assert api.get(f"/api/drafts/{saved['draft_id']}/export.docx").status_code == 200

    assert api.post(f"/api/matters/{m['id']}/compare", json={**body, "new_document_id": docs[0]["id"]}).status_code == 422
    other = register("owner@chambers-b.in", "Chambers B")
    assert other.post(f"/api/matters/{m['id']}/compare", json=body).status_code == 404
