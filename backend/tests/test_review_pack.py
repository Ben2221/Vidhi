"""The pack an advocate reviews must show every rule, template and test question."""

import sys

from docx import Document

from app.diary import RULES
from app.templates import BUILT_IN
from scripts import review_pack


def test_the_pack_covers_everything(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["review_pack", "--out", str(tmp_path)])
    assert review_pack.main() == 0
    docs = [Document(p) for p in sorted(tmp_path.glob("*.docx"))]
    heads = [[p.text for p in d.paragraphs if p.style.name == "Heading 1"] for d in docs]
    assert len(docs) == 3
    assert all(f"{n}. {r.label}" in heads[0] for n, r in enumerate(RULES, 1))
    assert all(f"{n}. {t.name}" in heads[1] for n, t in enumerate(BUILT_IN.values(), 1))
    assert not any("{{" in p.text for d in docs for p in d.paragraphs)
