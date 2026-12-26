"""Deterministic comparison of two documents (e.g. two drafts of a plaint, or an agreement and its amendment).

Text is split into paragraphs across page breaks (so a paragraph that moves to the next page in the
new version is not reported as changed), paragraphs are aligned, and changed paragraphs get a
word-level diff. Changes to amounts, dates, numbers and words that flip legal meaning
("shall"/"may", "not") are flagged as material.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .ai.dates import AMOUNT, find_dates
from .labels import place

# A numbered paragraph or clause starts a new unit even without a blank line before it.
_PARA_START = re.compile(r"^\s*(?:\d{1,3}(?:\.\d{1,3})*[.)]|\([a-z0-9]{1,4}\)|[A-Z][A-Z .]{6,}$)")
_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"\S+")
MEANING_WORDS = {
    "not", "no", "never", "shall", "may", "must", "will", "should", "only", "without", "except", "unless",
    "and", "or", "nor", "before", "after", "within", "exclusive", "non-exclusive", "jointly", "severally",
    "plaintiff", "defendant", "petitioner", "respondent", "appellant",
}
MAX_UNITS = 6000


@dataclass
class Unit:
    text: str
    page: int
    end_page: int

    @property
    def norm(self) -> str:
        return _WS.sub(" ", self.text).strip().lower()


def paragraphs(pages: list[tuple[int, str]]) -> list[Unit]:
    """pages: (page_number, text). A page break is a soft line break, not a paragraph end."""
    units: list[Unit] = []
    buf: list[str] = []
    start = end = 0

    def flush():
        nonlocal buf
        text = _WS.sub(" ", " ".join(buf)).strip()
        if text:
            units.append(Unit(text, start, end))
        buf = []

    for page_no, text in pages:
        for line in text.splitlines():
            if not line.strip():
                flush()
                continue
            if _PARA_START.match(line):
                flush()
            if not buf:
                start = page_no
            buf.append(line.strip())
            end = page_no
    flush()
    return units


@dataclass
class Segment:
    op: str  # equal | insert | delete
    text: str


@dataclass
class Change:
    kind: str  # changed | added | removed | moved
    old: Unit | None
    new: Unit | None
    segments: list[Segment] = field(default_factory=list)
    material: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        u = lambda x: {"text": x.text, "page": x.page, "end_page": x.end_page} if x else None  # noqa: E731
        return {"kind": self.kind, "old": u(self.old), "new": u(self.new),
                "segments": [{"op": s.op, "text": s.text} for s in self.segments], "material": self.material}


def word_diff(old: str, new: str) -> list[Segment]:
    a, b = _TOKEN.findall(old), _TOKEN.findall(new)
    sm = SequenceMatcher(None, [t.lower() for t in a], [t.lower() for t in b], autojunk=False)
    out: list[Segment] = []

    def push(op: str, toks: list[str]):
        if not toks:
            return
        text = " ".join(toks)
        if out and out[-1].op == op:
            out[-1].text += " " + text
        else:
            out.append(Segment(op, text))

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            push("equal", b[j1:j2])
        else:
            push("delete", a[i1:i2])
            push("insert", b[j1:j2])
    return out


def _amounts(text: str) -> list[str]:
    return [_WS.sub(" ", m.group(0)).strip() for m in AMOUNT.finditer(text)]


def _dates(text: str) -> list[str]:
    return [h.text for h in find_dates(text)]


def material_flags(old: str, new: str, segments: list[Segment]) -> list[str]:
    flags: list[str] = []
    oa, na = _amounts(old), _amounts(new)
    if oa != na:
        gone, came = [x for x in oa if x not in na], [x for x in na if x not in oa]
        if gone or came:
            flags.append("Amount: " + (", ".join(gone) or "none") + " → " + (", ".join(came) or "none"))
    od, nd = _dates(old), _dates(new)
    if od != nd:
        gone, came = [x for x in od if x not in nd], [x for x in nd if x not in od]
        if gone or came:
            flags.append("Date: " + (", ".join(gone) or "none") + " → " + (", ".join(came) or "none"))
    changed = [s for s in segments if s.op != "equal"]
    words = {w.strip(".,;:()\"'").lower() for s in changed for w in s.text.split()}
    if hit := sorted(words & MEANING_WORDS):
        flags.append("Wording that can change meaning: " + ", ".join(hit))
    if not oa and not na and not od and not nd and any(re.search(r"\d", s.text) for s in changed):
        flags.append("Number changed")
    return flags


def _pair(old_block: list[Unit], new_block: list[Unit]) -> list[Change]:
    """Within a replaced block, pair paragraphs that are recognisably the same paragraph, in order."""
    out: list[Change] = []
    j = 0
    for o in old_block:
        best, best_r = None, 0.0
        for k in range(j, len(new_block)):
            r = SequenceMatcher(None, o.norm, new_block[k].norm, autojunk=False).ratio()
            if r > best_r:
                best, best_r = k, r
        if best is not None and best_r >= 0.5:
            for k in range(j, best):
                out.append(Change("added", None, new_block[k]))
            n = new_block[best]
            segs = word_diff(o.text, n.text)
            out.append(Change("changed", o, n, segs, material_flags(o.text, n.text, segs)))
            j = best + 1
        else:
            out.append(Change("removed", o, None))
    for k in range(j, len(new_block)):
        out.append(Change("added", None, new_block[k]))
    return out


@dataclass
class Comparison:
    changes: list[Change]
    unchanged: int
    old_units: int
    new_units: int

    def summary(self) -> dict:
        count = lambda k: sum(1 for c in self.changes if c.kind == k)  # noqa: E731
        return {"changed": count("changed"), "added": count("added"), "removed": count("removed"),
                "moved": count("moved"), "unchanged": self.unchanged, "material": sum(1 for c in self.changes if c.material)}


def compare(old_pages: list[tuple[int, str]], new_pages: list[tuple[int, str]]) -> Comparison:
    a, b = paragraphs(old_pages), paragraphs(new_pages)
    if len(a) > MAX_UNITS or len(b) > MAX_UNITS:
        raise ValueError(f"Documents are too long to compare (more than {MAX_UNITS} paragraphs)")
    sm = SequenceMatcher(None, [u.norm for u in a], [u.norm for u in b], autojunk=False)
    changes: list[Change] = []
    unchanged = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            unchanged += i2 - i1
        elif tag == "delete":
            changes += [Change("removed", u, None) for u in a[i1:i2]]
        elif tag == "insert":
            changes += [Change("added", None, u) for u in b[j1:j2]]
        else:
            changes += _pair(a[i1:i2], b[j1:j2])

    # A paragraph removed in one place and added unchanged in another has moved.
    added = {c.new.norm: c for c in changes if c.kind == "added"}
    merged: list[Change] = []
    for c in changes:
        if c.kind == "removed" and c.old.norm in added:
            twin = added.pop(c.old.norm)
            twin.kind, twin.old = "moved", c.old
            continue
        merged.append(c)
    return Comparison(merged, unchanged, len(a), len(b))


# --- report ------------------------------------------------------------------------------


def _md(text: str) -> str:
    # The draft renderer treats * and _ as emphasis and | as a table cell edge.
    return text.replace("*", "∗").replace("_", "＿").replace("|", "¦")


def _redline(segments: list[Segment], side: str) -> str:
    keep = "delete" if side == "old" else "insert"
    parts = []
    for s in segments:
        if s.op == "equal":
            parts.append(_md(s.text))
        elif s.op == keep:
            parts.append(f"**{_md(s.text)}**")
    return " ".join(parts)


def _where(u: Unit, filename: str | None = None) -> str:
    return place(filename, u.page, u.end_page)


def report_markdown(title_old: str, title_new: str, cmp: Comparison, ocr_note: str | None,
                    files: tuple[str, str] = ("", "")) -> str:
    file_old, file_new = files
    s = cmp.summary()
    lines = [
        "_Draft comparison generated by Vidhi from the extracted text. Check against the originals before relying on it._",
        "",
        "# DOCUMENT COMPARISON",
        "",
        f"**Earlier:** {_md(title_old)}",
        f"**Later:** {_md(title_new)}",
        "",
        f"{s['changed']} paragraph(s) changed, {s['added']} added, {s['removed']} removed, {s['moved']} moved; "
        f"{s['unchanged']} unchanged. {s['material']} change(s) flagged as material.",
    ]
    if ocr_note:
        lines += ["", f"_{ocr_note}_"]
    material = [c for c in cmp.changes if c.material]
    if material:
        lines += ["", "## Material changes", "", "| Earlier | Later | What changed |", "|---|---|---|"]
        for c in material:
            lines.append(f"| {_where(c.old, file_old)} | {_where(c.new, file_new)} | {_md('; '.join(c.material))} |")
    lines += ["", "## All changes", "", "In each pair, words in bold were removed (Earlier) or added (Later)."]
    for n, c in enumerate(cmp.changes, start=1):
        if c.kind == "changed":
            lines += ["", f"### {n}. Changed (earlier {_where(c.old, file_old)}, later {_where(c.new, file_new)})", "",
                      f"> Earlier: {_redline(c.segments, 'old')}", "", f"> Later: {_redline(c.segments, 'new')}"]
        elif c.kind == "added":
            lines += ["", f"### {n}. Added (later {_where(c.new, file_new)})", "", f"> {_md(c.new.text)}"]
        elif c.kind == "removed":
            lines += ["", f"### {n}. Removed (earlier {_where(c.old, file_old)})", "", f"> {_md(c.old.text)}"]
        else:
            lines += ["", f"### {n}. Moved (earlier {_where(c.old, file_old)}, later {_where(c.new, file_new)})", "", f"> {_md(c.new.text)}"]
    if not cmp.changes:
        lines += ["", "_No differences found in the extracted text._"]
    return "\n".join(lines)
