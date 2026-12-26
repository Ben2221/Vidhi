"""Rule-based date/event extraction (deterministic fallback for chronology) and conflict detection."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",),
            ("june", "jun"), ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"),
            ("october", "oct"), ("november", "nov"), ("december", "dec"),
        ],
        start=1,
    )
    for m in names
}
_MON = "|".join(sorted(MONTHS, key=len, reverse=True))

NUMERIC = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")  # Indian convention: dd/mm/yyyy
DAY_MONTH = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+day\s+of)?\s+({_MON})\.?,?\s+(\d{{4}})\b", re.I)
MONTH_DAY = re.compile(rf"\b({_MON})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
AMOUNT = re.compile(r"(?:Rs\.?|INR|₹)\s?[\d,]+(?:\.\d+)?(?:\s?(?:lakhs?|crores?|/-))?", re.I)


def _iso(y: int, m: int, d: int) -> str | None:
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


@dataclass
class DateHit:
    start: int
    end: int
    text: str
    iso: str | None


def find_dates(text: str) -> list[DateHit]:
    hits: list[DateHit] = []
    taken: list[tuple[int, int]] = []

    def add(m: re.Match, iso: str | None) -> None:
        if any(not (m.end() <= s or m.start() >= e) for s, e in taken):
            return
        taken.append((m.start(), m.end()))
        hits.append(DateHit(m.start(), m.end(), m.group(0), iso))

    for m in DAY_MONTH.finditer(text):
        add(m, _iso(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1))))
    for m in MONTH_DAY.finditer(text):
        add(m, _iso(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))))
    for m in NUMERIC.finditer(text):
        add(m, _iso(int(m.group(3)), int(m.group(2)), int(m.group(1))))
    hits.sort(key=lambda h: h.start)
    return hits


ABBREV = {
    "rs", "no", "nos", "pvt", "ltd", "co", "inc", "vs", "v", "mr", "mrs", "ms", "dr", "sh", "smt", "hon", "ors", "anr",
    "cl", "art", "sec", "s", "u", "viz", "etc", "e.g", "i.e", "st", "rd", "w.e.f", "approx", "para", "paras", "p", "pp",
}
_BOUNDARY = re.compile(r"(?<=[.;?!])\s+|\n\s*\n")
_LAST_WORD = re.compile(r"([A-Za-z.]+)\.$")


def _boundaries(text: str) -> list[int]:
    out = []
    for m in _BOUNDARY.finditer(text):
        before = text[max(0, m.start() - 12) : m.start()]
        w = _LAST_WORD.search(before)
        if w and w.group(1).lower().rstrip(".") in ABBREV:
            continue  # "Rs. 5,000", "No. 12" are not sentence ends
        out.append(m.end())
    return out


def sentence_around(text: str, start: int, end: int, limit: int = 320) -> str:
    # Single line breaks inside PDF text are layout, not sentence ends.
    flat = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    bounds = _boundaries(flat)
    left = max((b for b in bounds if b <= start), default=0)
    right = min((b for b in bounds if b >= end), default=len(flat))
    s = re.sub(r"^\s*\d{1,3}\.\s+", "", flat[left:right]).strip()
    s = re.sub(r"[ \t]{2,}", " ", s)
    if len(s) > limit:
        rel = start - left
        lo = max(0, rel - limit // 2)
        s = s[lo : lo + limit].strip()
    return s


def rule_events(text: str) -> list[dict]:
    out = []
    seen = set()
    for h in find_dates(text):
        sent = sentence_around(text, h.start, h.end)
        key = (h.iso or h.text, sent)
        if key in seen or len(sent) < 12:
            continue
        seen.add(key)
        out.append(
            {
                "date_text": h.text,
                "date_iso": h.iso or "",
                "description": sent,
                "actors": [],
                "amounts": [a.group(0) for a in AMOUNT.finditer(sent)],
                "quote": sent,
            }
        )
    return out


_WORD = re.compile(r"[a-z]{3,}")
_IGNORE = set(MONTHS) | {
    "the", "and", "dated", "date", "with", "that", "this", "from", "said", "was", "were", "has", "have", "under", "for", "on",
}
_ORDINALS = {"first", "second", "third", "fourth", "fifth", "sixth", "last", "final", "initial", "subsequent", "another"}


def _sig(desc: str) -> set[str]:
    return {w for w in _WORD.findall(desc.lower()) if w not in _IGNORE}


def conflicting_pairs(events: list[dict], threshold: float = 0.55) -> list[tuple[int, int]]:
    """Pairs that describe a similar event with different dates. Candidates only, not conclusions."""
    pairs = []
    sigs = [_sig(e["description"]) for e in events]
    for i in range(len(events)):
        for j in range(i + 1, len(events)):
            a, b = events[i], events[j]
            if not a.get("event_date") or not b.get("event_date") or a["event_date"] == b["event_date"]:
                continue
            si, sj = sigs[i], sigs[j]
            if len(si) < 3 or len(sj) < 3 or (a["description"] == b["description"] and a.get("where") == b.get("where")):
                continue  # same sentence mentioning two dates is not a conflict
            if (si & _ORDINALS) != (sj & _ORDINALS) and si & _ORDINALS and sj & _ORDINALS:
                continue  # "first consignment" vs "second consignment" are different events
            jac = len(si & sj) / len(si | sj)
            if jac >= threshold:
                pairs.append((i, j))
    return pairs


def find_conflicts(events: list[dict]) -> dict[int, str]:
    notes: dict[int, list[str]] = {}
    for i, j in conflicting_pairs(events):
        a, b = events[i], events[j]
        notes.setdefault(i, []).append(f"Similar event dated {b['event_date']} ({b.get('where', 'another source')})")
        notes.setdefault(j, []).append(f"Similar event dated {a['event_date']} ({a.get('where', 'another source')})")
    return {k: "Possible conflict: " + "; ".join(v[:3]) for k, v in notes.items()}
