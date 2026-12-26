"""Divide text into the units lawyers cite: numbered paragraphs, clauses and sections.

Numbers are recognised only when they continue a sequence, so a date or an amount at the start of a
line does not become "paragraph 12".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .scripts_text import SENTENCE_END

PASSAGE_CHARS = 900
# A numbered paragraph is kept whole up to this size, then divided at sentence ends.
MAX_UNIT_CHARS = 2400
_SENTENCE = re.compile(rf"(?<=[{re.escape(SENTENCE_END)}])\s+")
_BLANK = re.compile(r"\n\s*\n")
_NUMBERED = re.compile(r"^\s*(?:para(?:graph)?\s+)?(\d{1,4})[.)]\s+(?=\S)", re.I)
_CLAUSE = re.compile(r"^\s*(?:clause\s+|cl\.\s*)?(\d{1,3}(?:\.\d{1,3}){1,3})[.)]?\s+(?=[A-Za-z(\"“])", re.I)
MAX_GAP = 3  # numbers may skip a little where a page was read badly


@dataclass
class Unit:
    text: str
    page: int
    label: str | None = None  # "12", "7.2"


def _break_long(text: str, limit: int) -> list[str]:
    out, buf = [], ""
    for s in _SENTENCE.split(text) if len(text) > limit else [text]:
        while len(s) > 2 * limit:  # no sentence ends, as in badly read scans and tables
            cut = s.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if buf:
                out.append(buf)
                buf = ""
            out.append(s[:cut])
            s = s[cut:].strip()
        if buf and len(buf) + len(s) > limit:
            out.append(buf)
            buf = ""
        buf = f"{buf}\n{s}" if buf else s
    return [*out, buf] if buf else out


class Numbering:
    """Follows paragraph numbers through a document. Quoted extracts restart at 1 and are left inside their paragraph."""

    def __init__(self) -> None:
        self.last = 0

    def take(self, line: str) -> str | None:
        if m := _CLAUSE.match(line):
            return m.group(1)
        if m := _NUMBERED.match(line):
            n = int(m.group(1))
            if self.last < n <= self.last + MAX_GAP:
                self.last = n
                return m.group(1)
        return None


def units(text: str, page: int, numbering: Numbering) -> list[Unit]:
    """The numbered or blank-line separated units on one page."""
    out: list[Unit] = []
    for block in _BLANK.split(text):
        lines: list[str] = []
        label: str | None = None
        for line in block.split("\n"):
            found = numbering.take(line)
            if found is not None:
                if any(x.strip() for x in lines):
                    out.append(Unit("\n".join(lines).strip(), page, label))
                lines, label = [], found
            lines.append(line)
        if any(x.strip() for x in lines):
            out.append(Unit("\n".join(lines).strip(), page, label))
    return out


def _span(labels: list[str]) -> str | None:
    if not labels:
        return None
    return f"para {labels[0]}" if len(labels) == 1 else f"paras {labels[0]}-{labels[-1]}"


def page_passages(text: str, page: int, numbering: Numbering) -> list[tuple[str | None, str]]:
    """(locator, text) for a page of a case document: whole paragraphs, grouped up to PASSAGE_CHARS."""
    out: list[tuple[str | None, str]] = []
    buf: list[str] = []
    labels: list[str] = []

    def flush() -> None:
        if buf:
            out.append((_span(labels), "\n".join(buf)))
            buf.clear()
            labels.clear()

    for u in units(text, page, numbering):
        if len(u.text) > PASSAGE_CHARS:
            flush()
            out += [(_span([u.label] if u.label else []), part) for part in _break_long(u.text, PASSAGE_CHARS)]
            continue
        if buf and sum(map(len, buf)) + len(u.text) > PASSAGE_CHARS:
            flush()
        buf.append(u.text)
        if u.label:
            labels.append(u.label)
    flush()
    return out


def judgment_passages(pages: list[tuple[int, str]]) -> list[tuple[str, int, str]]:
    """(locator, first page, text): one passage per numbered paragraph, also where it runs over a page."""
    numbering = Numbering()
    joined: list[Unit] = []
    for page, text in pages:
        for i, u in enumerate(units(text, page, numbering)):
            open_para = joined and joined[-1].label
            # Text before the first number on a page continues the paragraph from the page before.
            continues = i == 0 and open_para and not u.label and joined[-1].page == page - 1
            short = joined and not u.label and not open_para and joined[-1].page == page and len(joined[-1].text) < 300
            inside = i > 0 and open_para and not u.label
            if continues or short or inside:
                joined[-1].text += "\n" + u.text
            else:
                joined.append(Unit(u.text, u.page, u.label))
    out: list[tuple[str, int, str]] = []
    unnumbered: dict[int, int] = {}
    for u in joined:
        parts = _break_long(u.text, MAX_UNIT_CHARS if u.label else PASSAGE_CHARS)
        for n, part in enumerate(parts, start=1):
            if u.label:
                locator = f"p.{u.page} ¶{u.label}" + (f" (part {n})" if len(parts) > 1 else "")
            else:
                unnumbered[u.page] = unnumbered.get(u.page, 0) + 1
                locator = f"p.{u.page} §{unnumbered[u.page]}"
            out.append((locator, u.page, part))
    return out


# --- Acts and rules ------------------------------------------------------------------------------------

# India Code style: "138. Dishonour of cheque for insufficiency, etc.- Where any cheque ...". Amended text may start "1[138A."
_SECTION = re.compile(r"^[ \t]*(?:\d{0,2}\[)?(\d{1,4}[A-Z]{0,3})\.[ \t]*(?:\[)?((?:(?!\n[ \t]*(?:\d{0,2}\[)?\d{1,4}[A-Z]{0,3}\.[ \t])[^\u2014\u2013]){3,300}?)(?:\.\s*[\u2014\u2013-]{1,2}|\s*[\u2014\u2013]{1,2})",
                      re.M)
_ORDER = re.compile(r"^[ \t]*ORDER[ \t]+([IVXLC]+[A-Z]?)\b", re.M)
_FOOTNOTE = re.compile(r"^(?:Subs|Ins|Added|Omitted|Rep|The words?|Clause|Section|Sub-section|w\.e\.f)\b", re.I)


@dataclass
class ProvisionText:
    number: str  # "138", "Order VII Rule 11"
    heading: str
    text: str
    page: int


def _order_key(number: str) -> tuple[int, str]:
    m = re.match(r"(\d+)(.*)", number)
    return (int(m.group(1)), m.group(2)) if m else (0, number)


def provisions(pages: list[tuple[int, str]]) -> list[ProvisionText]:
    """Sections of an Act, or rules under an Order. Empty when the text does not follow the usual layout."""
    text, starts = "", []
    for page, body in pages:
        starts.append((len(text), page))
        text += body + "\n"

    def page_at(pos: int) -> int:
        return next(p for s, p in reversed(starts) if s <= pos)

    marks: list[tuple[int, str, str]] = []
    orders = [(m.start(), m.group(1)) for m in _ORDER.finditer(text)]
    last: tuple[str | None, tuple[int, str]] = (None, (0, ""))
    for m in _SECTION.finditer(text):
        heading = " ".join(m.group(2).split()).strip(" .[]")
        if _FOOTNOTE.match(heading):
            continue
        order = next((n for s, n in reversed(orders) if s <= m.start()), None)
        key = _order_key(m.group(1))
        if order == last[0] and key <= last[1]:
            continue  # a number inside the section, not the next one
        last = (order, key)
        marks.append((m.start(), f"Order {order} Rule {m.group(1)}" if order else m.group(1), heading[:300]))
    if len(marks) < 2:
        return []
    ends = [s for s, _, _ in marks[1:]] + [len(text)]
    return [ProvisionText(number, heading, text[s:e].strip(), page_at(s)) for (s, number, heading), e in zip(marks, ends)]


def statute_passages(pages: list[tuple[int, str]]) -> tuple[list[ProvisionText], list[tuple[str, int, str, int | None]]]:
    """Provisions, and (locator, page, text, provision index) passages. Text that is not in a section keeps page locators."""
    found = provisions(pages)
    if not found:
        return [], [(loc, page, text, None) for loc, page, text in judgment_passages(pages)]
    out: list[tuple[str, int, str, int | None]] = []
    first = found[0]
    lead = [(p, t) for p, t in pages if p < first.page]
    before = next(t for p, t in pages if p == first.page).split(first.text[:60])[0]
    for loc, page, text in judgment_passages([*lead, (first.page, before)] if before.strip() else lead):
        out.append((loc, page, text, None))
    for i, p in enumerate(found):
        name = p.number if p.number.startswith("Order") else f"s. {p.number}"
        parts = _break_long(p.text, MAX_UNIT_CHARS)
        for n, part in enumerate(parts, start=1):
            # Every part repeats the heading, so a later part can be found and understood alone.
            out.append((name + (f" (part {n})" if len(parts) > 1 else ""), p.page, part, i))
    return found, out
