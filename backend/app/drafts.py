"""Versions of drafts, checks that run on the text as it now stands, and the clean copy of an approved draft."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from . import citations
from .ai.dates import AMOUNT, find_dates
from .ai.validation import quote_in, statement_checks
from .models import Draft, DraftVersion
from .templates import BUILT_IN

PLACEHOLDER = re.compile(r"\[TO FILL: ([^\]]*)\]")
_REF = re.compile(r"\s*\[([SE]\d+)\](?: \(quote not found\))?")
_MARK = re.compile(r"\*\*\[(Unsupported|Check:|Possible conflict)[^\n]*?\]\*\* ?")
_QUOTED = re.compile(r"[\"\u201c]([^\"\u201c\u201d]{25,600})[\"\u201d]")
_NUMBERED = re.compile(r"^\d+\.\s+")
_SOURCES = re.compile(r"^## Sources\s*$", re.M)


def body_of(content: str) -> str:
    """The text without the list of sources at its end."""
    parts = list(_SOURCES.finditer(content))
    return content[:parts[-1].start()] if parts else content


def keep_version(db: Session, d: Draft, actor_id: str) -> None:
    """Store the text as it was, before it changes."""
    db.add(DraftVersion(tenant_id=d.tenant_id, draft_id=d.id, number=d.version, title=d.title, content=d.content, status=d.status,
                        replaced_by=actor_id))
    d.version += 1


def without_marks(text: str) -> str:
    """The words of a draft, without source labels and marks."""
    return _MARK.sub("", _REF.sub("", text))


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 160 else text[:157] + "..."


def issues(db: Session, d: Draft) -> list[dict[str, Any]]:
    """What a lawyer should settle before approving. Found by rules, so an empty list does not mean the draft is right."""
    out: list[dict[str, Any]] = []

    def add(kind: str, text: str, where: str = "") -> None:
        if {"kind": kind, "text": text, "where": where} not in out:
            out.append({"kind": kind, "text": text, "where": where})

    body = body_of(d.content)
    texts = {s.get("label"): s.get("text") or "" for s in d.sources}
    for m in PLACEHOLDER.finditer(body):
        add("missing", f"To fill in: {m.group(1)}")
    for line in body.splitlines():
        plain = _short(_MARK.sub("", _REF.sub("", line)))
        marks = [m.group(1) for m in _MARK.finditer(line)]
        if "Unsupported" in marks:
            add("unsupported", "No source supports this statement", plain)
        if "Check:" in marks:
            add("check", "Marked for checking against its source", plain)
        if not texts:
            continue
        refs = [m.group(1) for m in _REF.finditer(line)]
        for r in refs:
            if r not in texts:
                add("source", f"[{r}] is not one of this draft's sources", plain)
        cited = [texts[r] for r in refs if texts.get(r)]
        for q in _QUOTED.findall(line) if cited else []:
            if not any(quote_in(q, t) for t in cited):
                add("quote", "This quotation is not in the source it cites", _short(q))
        if d.kind in BUILT_IN and _NUMBERED.match(line) and not marks:
            words = _NUMBERED.sub("", _REF.sub("", line))
            if cited:
                for c in statement_checks(words, cited, polarity=False):
                    add("check", c, plain)
            elif find_dates(words) or AMOUNT.search(words):
                add("unsupported", "States a date or an amount without a source", plain)
    words = without_marks(body)
    for x in (d.model_review or {}).get("doubts", []):  # those whose wording has not been changed since
        if quote_in(x["quote"], body) or quote_in(x["quote"], words):
            add("doubt", f"Second reading: {x['concern']}", _short(x["quote"]))
    for c in citations.check_text(db, body):
        if not c["found"]:
            add("citation", f"{c['written']} is not in the legal corpus. Check it in an official or licensed source")
        elif c["warning"]:
            add("citation", f"{c['written']}: {c['warning']['text']}")
    return out


def clean(content: str) -> str:
    """The text for filing or sending: without the draft notice, source labels, marks and list of sources."""
    text = _MARK.sub("", _REF.sub("", body_of(content))).replace("_Analysis:_ ", "")
    text = re.sub(r"^> \*\*DRAFT\*\*[^\n]*\n*", "", text, flags=re.M)
    return text.strip() + "\n"
