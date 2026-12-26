"""Deterministic citation validation.

What the code can establish, and what it cannot:

- `verified` on a citation: the source was supplied to the model and the quotation appears in it word
  for word (ignoring case and whitespace).
- `supported` on a fact or law statement: at least one of its citations is verified, and for law, that
  citation is a legal authority rather than a case document.
- `checks` on a statement: reasons to read it against the quotation, such as a date or amount that the
  quotation does not contain, or a "not" that appears on one side only.

None of this proves that the quotation supports the statement. That judgment stays with the lawyer,
which is why the interface says "quote found" and not "verified".
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from ..scripts_text import ascii_digits, canonical
from .dates import AMOUNT, find_dates

_WS = re.compile(r"\s+")
_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u2013": "-", "\u2014": "-"})

NEEDS_SUPPORT = {"fact", "law", "conflict"}


def norm(text: str) -> str:
    return _WS.sub(" ", canonical(text).translate(_QUOTES).lower()).strip().strip('"').strip("'").strip()


def quote_in(quote: str, passage: str) -> bool:
    q = norm(quote).rstrip(".…").strip()
    if len(q) < 8:
        return False
    if q in norm(passage):
        return True
    # Allow ellipsis-joined fragments: every fragment must be present.
    parts = [p.strip() for p in re.split(r"\.{3}|…", q) if p.strip()]
    return len(parts) > 1 and all(len(p) >= 8 and p in norm(passage) for p in parts)


# --- does the statement say what the quotation says? -----------------------------------------

_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent\b)", re.I)
_SCALE = {"hundred": 100, "thousand": 1000, "lakh": 10**5, "lac": 10**5, "crore": 10**7}
_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
          "seventeen eighteen nineteen").split()
_WORDS = {w: i for i, w in enumerate(_UNITS)} | {
    w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_NUMBER = re.compile(
    rf"(?<![\w.])(\d[\d,]*(?:\.\d+)?|{'|'.join(sorted(_WORDS, key=len, reverse=True))})(?:[\s-]*({'|'.join(_SCALE)})s?\b)?", re.I)
_NEGATION = re.compile(
    r"\b(?:not|no|never|nor|neither|none|without|cannot|denie[sd]|deny(?:ing)?|denial|refus\w+|fail(?:s|ed|ure|ing)?|"
    r"dispute[sd]?|reject\w*|unpaid|undelivered|absen\w+|lack\w*|false\w*|incorrect\w*|\w+n't)\b|नहीं|न ही|इनकार", re.I)


def _numbers(text: str) -> set[float]:
    out = set()
    for m in _NUMBER.finditer(text):
        raw = m.group(1).lower()
        value = float(_WORDS[raw]) if raw in _WORDS else float(raw.replace(",", ""))
        out.add(value)
        if m.group(2):
            out.add(round(value * _SCALE[m.group(2).lower()], 2))
    return out


def _dates(text: str) -> set[str]:
    out = {h.iso for h in find_dates(text) if h.iso}
    for m in _ISO.finditer(text):
        try:
            out.add(date(*map(int, m.groups())).isoformat())
        except ValueError:
            pass
    return out


def _amount_value(text: str) -> float | None:
    values = _numbers(re.sub(r"^\D+", "", text))
    return max(values) if values else None


def statement_checks(text: str, quotes: list[str], *, polarity: bool = True) -> list[str]:
    """Reasons a lawyer should compare the statement with its quotations. Empty when none was found."""
    text = ascii_digits(canonical(text))
    quotes = [ascii_digits(canonical(q)) for q in quotes]
    joined = "\n".join(quotes)
    checks = []
    if missing := sorted(_dates(text) - _dates(joined)):
        checks.append(f"Date not in the quoted text: {', '.join(date.fromisoformat(d).strftime('%d.%m.%Y') for d in missing)}")
    known = _numbers(joined)
    amounts = [m.group(0).strip() for m in AMOUNT.finditer(text) if _amount_value(m.group(0)) not in known]
    amounts += [m.group(0).strip() for m in _PERCENT.finditer(text) if float(m.group(1)) not in known]
    if amounts:
        checks.append(f"Figure not in the quoted text: {', '.join(dict.fromkeys(amounts))}")
    if polarity and quotes:
        negated = bool(_NEGATION.search(text))
        if all(bool(_NEGATION.search(q)) != negated for q in quotes):
            checks.append("The statement is negative but the quoted text is not" if negated
                          else "The quoted text is negative but the statement is not")
    return checks


def validate_statements(statements: list[dict[str, Any]], pack: dict[str, str],
                        kinds: dict[str, str] | None = None, known_citations: str = "",
                        warnings: dict[str, str] | None = None) -> dict[str, Any]:
    """Mutates statements in place: `verified` on citations, `supported` and `checks` on statements.

    `kinds` maps each source label to "document" or "authority"; law must rest on an authority.
    A case citation in a statement must appear in the supplied sources or in `known_citations`; the model
    may not add one from memory. `warnings` maps a source label to a reason for care, such as "overruled".
    """
    from ..citations import find, key

    supplied = {key(f.normal) for t in [*pack.values(), known_citations] for f in find(t)}
    total_cites = verified = unknown_ids = unsupported = to_check = 0
    for st in statements:
        kind = st.get("kind")
        quotes: list[str] = []
        authority = False
        for c in st.get("citations", []) or []:
            total_cites += 1
            sid = c.get("source_id", "")
            if sid not in pack:
                c["verified"] = False
                c["problem"] = "unknown_source_id"
                unknown_ids += 1
            elif quote_in(c.get("quote", ""), pack[sid]):
                c["verified"] = True
                verified += 1
                quotes.append(c["quote"])
                authority = authority or kinds is None or kinds.get(sid) == "authority"
            else:
                c["verified"] = False
                c["problem"] = "quote_not_found_in_source"
        needs = kind in NEEDS_SUPPORT
        supported = bool(quotes) and (kind != "law" or authority)
        st["supported"] = supported if needs else None
        st["checks"] = statement_checks(st.get("text", ""), quotes, polarity=kind != "conflict") if needs and quotes else []
        if kind == "conflict" and len(quotes) == 1:
            st["checks"].append("A conflict needs both passages, but only one was quoted")
        if kind == "law" and quotes and not authority:
            st["checks"].insert(0, "Cites a case document, not a legal authority")
        if invented := [f.text for f in find(st.get("text", "")) if key(f.normal) not in supplied]:
            st["checks"].insert(0, f"Names a citation that is not in the sources: {', '.join(dict.fromkeys(invented))}")
        cited = [warnings[c["source_id"]] for c in st.get("citations") or [] if warnings and c.get("source_id") in warnings]
        st["checks"] += dict.fromkeys(cited)
        if needs and not supported:
            unsupported += 1
        elif st["checks"]:
            to_check += 1
    return {
        "citations_total": total_cites,
        "citations_verified": verified,
        "citations_unknown_source": unknown_ids,
        "unsupported_statements": unsupported,
        "statements_to_check": to_check,
        "passed": verified == total_cites and unsupported == 0 and to_check == 0,
    }
