"""Deterministic citation validation.

The model may only cite source IDs that were in the evidence pack, and each quote must appear
verbatim (whitespace/case-insensitive) in the cited passage. Anything else is marked unverified,
and factual/legal statements with no verified citation are flagged as unsupported.
"""

from __future__ import annotations

import re
from typing import Any

_WS = re.compile(r"\s+")
_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u2013": "-", "\u2014": "-"})

NEEDS_SUPPORT = {"fact", "law"}


def norm(text: str) -> str:
    return _WS.sub(" ", text.translate(_QUOTES).lower()).strip().strip('"').strip("'").strip()


def quote_in(quote: str, passage: str) -> bool:
    q = norm(quote).rstrip(".…").strip()
    if len(q) < 8:
        return False
    if q in norm(passage):
        return True
    # Allow ellipsis-joined fragments: every fragment must be present.
    parts = [p.strip() for p in re.split(r"\.{3}|…", q) if p.strip()]
    return len(parts) > 1 and all(len(p) >= 8 and p in norm(passage) for p in parts)


def validate_statements(statements: list[dict[str, Any]], pack: dict[str, str]) -> dict[str, Any]:
    """Mutates statements in place, adding `verified` to citations and `supported` to statements."""
    total_cites = verified = unknown_ids = unsupported = 0
    for st in statements:
        ok_any = False
        for c in st.get("citations", []) or []:
            total_cites += 1
            sid = c.get("source_id", "")
            if sid not in pack:
                c["verified"] = False
                c["problem"] = "unknown_source_id"
                unknown_ids += 1
                continue
            if quote_in(c.get("quote", ""), pack[sid]):
                c["verified"] = True
                verified += 1
                ok_any = True
            else:
                c["verified"] = False
                c["problem"] = "quote_not_found_in_source"
        needs = st.get("kind") in NEEDS_SUPPORT
        st["supported"] = ok_any if needs else None
        if needs and not ok_any:
            unsupported += 1
    return {
        "citations_total": total_cites,
        "citations_verified": verified,
        "citations_unknown_source": unknown_ids,
        "unsupported_statements": unsupported,
        "passed": unknown_ids == 0 and unsupported == 0,
    }
