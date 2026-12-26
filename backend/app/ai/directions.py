"""What an order tells someone to do. Each direction becomes a suggested task.

A model or a rule may find the sentence. The date is always worked out here by code, from the words of the order, and only
when the order says what the period runs from.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import Ctx
from ..diary import add_months
from ..models import CourtOrder, Document, DocumentPage, Matter, Task
from ..retrieval import Passage
from .dates import find_dates
from .provider import LLMResult, ProviderUnavailable
from .validation import _WORDS, norm, quote_in, statement_checks
from .workflows import SYSTEM_RULES, _chunks, _combined, _record, build_pack, generate

PROMPT_VERSION = "directions/1"
SYSTEM = SYSTEM_RULES + """

Task: list the directions in this court order: what the court told a party, the registry or an authority to do.
- text: one short sentence that says who must do what. Leave the date out; it is worked out separately.
- quote: the whole sentence of the order that contains the direction and its time limit, copied verbatim.
- Leave out submissions, history, and what the court only considered. Leave out the next date of hearing.
- If there is no direction, return an empty list."""
SCHEMA = {
    "type": "object",
    "properties": {"directions": {"type": "array", "items": {
        "type": "object", "properties": {"text": {"type": "string"}, "source_id": {"type": "string"}, "quote": {"type": "string"}},
        "required": ["text", "source_id", "quote"], "additionalProperties": False}}},
    "required": ["directions"],
    "additionalProperties": False,
}

_ACTS = (r"file|pay|deposit|produce|serve|furnish|appear|submit|supply|remove|cure|complete|comply|implead|amend|lead|place\s+on\s+record|"
         r"issue|release|maintain|refrain|hand\s+over|bring\s+on\s+record")
_ORDER_WORDS = re.compile(rf"\b(?:shall|(?:is|are|stands?)\s+(?:hereby\s+)?(?:directed|ordered|granted|permitted|restrained)|let)\b.{{0,160}}?\b(?:{_ACTS})\b|"
                          rf"\b(?:{_ACTS}|be\s+filed|be\s+served|be\s+paid|be\s+deposited)\b.{{0,120}}?\bwithin\b", re.I | re.S)
_PERIOD = re.compile(rf"\bwithin\s+(?:a\s+(?:further\s+)?period\s+of\s+)?(?:a\s+further\s+)?(\d{{1,3}}|{'|'.join(_WORDS)}|a)\s*(?:\(\s*\w+\s*\)\s*)?(day|week|month)s?\b(.{{0,90}})", re.I | re.S)
_FROM_ORDER = re.compile(r"^\W*(?:from\s+(?:today|the\s+date\s+of\s+(?:this|the\s+present)\s+order|this\s+date|date\s+hereof)|of\s+(?:today|this\s+order)|hence)", re.I)
_FROM_OTHER = re.compile(r"^\W*(?:from|of|after|thereafter|there\s*from)\b", re.I)
_BY = re.compile(r"\b(?:on\s+or\s+before|not\s+later\s+than|latest\s+by|by|before|till|until)\s*(?:the\s+)?$", re.I)
# "Rs. 50,000", "No. 5" and "Dr. Rao" do not end a sentence.
_SENTENCE = re.compile(r"(?<=[.;])(?<!\bRs\.)(?<!\bNo\.)(?<!\bNos\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bDr\.)(?<!\bSr\.)\s+(?=[A-Z0-9(])|\n\s*(?=\d{1,3}[.)]\s)")


def due(sentence: str, order_date: str | None) -> tuple[str | None, str]:
    """The date, if the words fix one, and how it was reached."""
    flat = " ".join(sentence.split())
    for h in find_dates(flat):
        if h.iso and _BY.search(flat[:h.start]):
            return h.iso, f"The order names the date {h.text}."
    m = _PERIOD.search(flat)
    if not m:
        return None, "The order gives no time limit in this sentence."
    raw, unit, rest = m.group(1).lower(), m.group(2).lower(), m.group(3)
    n = 1 if raw == "a" else _WORDS[raw] if raw in _WORDS else int(raw)
    period = f"{n} {unit}{'' if n == 1 else 's'}"
    if _FROM_OTHER.match(rest) and not _FROM_ORDER.match(rest):
        return None, f"{period.capitalize()}, but not from the date of the order: \u201c{rest.strip()[:80]}\u201d. Enter the date yourself."
    if not order_date:
        return None, f"{period.capitalize()}. Enter the date of the order to work out the last day."
    start = date.fromisoformat(order_date)
    end = add_months(start, n) if unit == "month" else start + timedelta(days=n * (7 if unit == "week" else 1))
    said = "" if _FROM_ORDER.match(rest) else " The order does not say what the period runs from; the date of the order was assumed."
    return end.isoformat(), f"{period.capitalize()} from the order of {start.strftime('%d.%m.%Y')}, not counting that day.{said} Court holidays were not considered."


def rule_directions(text: str) -> list[str]:
    out = []
    for s in _SENTENCE.split(text):
        s = " ".join(s.split())
        if 15 <= len(s) <= 700 and _ORDER_WORDS.search(s) and s not in out:
            out.append(s)
    return out


def extract(db: Session, ctx: Ctx, matter: Matter, order: CourtOrder, progress=None) -> dict[str, Any]:
    doc = db.scalar(select(Document).where(Document.id == order.document_id, Document.matter_id == matter.id, Document.tenant_id == ctx.tenant_id))
    pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == doc.id).order_by(DocumentPage.page_number)).all()
    found: list[tuple[str, int, str]] = []
    results: list[LLMResult] = []
    mode, notice, dropped = "ai", None, 0
    chunks = _chunks(pages)
    for i, chunk in enumerate(chunks):
        if progress:
            progress(i, len(chunks))
        if mode == "ai":
            xml, _, by_label = build_pack([Passage(source_id=f"D:{doc.id}:{p.page_number}:0", text=p.text, meta={
                "kind": "document", "document_id": doc.id, "filename": doc.filename, "page_number": p.page_number}) for p in chunk])
            try:
                r = generate(db, ctx, "directions", matter.id, system=SYSTEM, user=f"{xml}\n\nList the directions.", schema=SCHEMA)
                results.append(r)
                for x in r.data["directions"]:
                    p = by_label.get(x["source_id"])
                    if p is None or not quote_in(x["quote"], p.text):
                        dropped += 1
                    else:
                        found.append((x["text"], p.meta["page_number"], x["quote"]))
            except ProviderUnavailable as exc:
                mode = "rule"
                notice = f"{exc}. Sentences that read like directions are listed as they stand; some may be missing."
        if mode == "rule":
            found += [(s, p.page_number, s) for p in chunk for s in rule_directions(p.text)]
    seen = {norm(t.source_quote or "") for t in db.scalars(select(Task).where(Task.order_id == order.id))}
    created = 0
    for text, page, quote in found:
        if norm(quote) in seen:
            continue
        seen.add(norm(quote))
        when, basis = due(quote, order.order_date)
        checks = statement_checks(text, [quote])
        db.add(Task(tenant_id=ctx.tenant_id, matter_id=matter.id, order_id=order.id, kind="deadline" if when else "task", title=" ".join(text.split())[:300],
                    due_date=when, basis="\n".join([basis, *checks]), origin="direction", review_status="suggested", document_id=doc.id, page_number=page,
                    source_quote=quote, created_by=ctx.user_id))
        created += 1
    _record(db, ctx, matter_id=matter.id, workflow="directions", prompt_version=PROMPT_VERSION, query=None, source_ids=[f"D:{doc.id}"],
            output={"created": created}, validation={"dropped_unverified": dropped}, result=_combined(results))
    db.commit()
    return {"created": created, "dropped_unverified": dropped, "mode": mode, "notice": notice}
