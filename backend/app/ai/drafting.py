"""Drafting and analysis outputs saved as Drafts (roadmap phase 4).

- List of Dates and Events: deterministic, built only from the lawyer-reviewed chronology.
  No model call, so nothing in it can be invented.
- Case review: one grounded pass over the whole case file for contradictions, missing
  evidence and likely opposing arguments, with every point validated against its source page.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import Ctx
from ..labels import place
from ..models import Document, DocumentPage, Draft, Matter, MatterEvent
from ..retrieval import Passage
from ..versions import exclusion_notice, superseded
from .dates import sentence_around
from .provider import LLMResult, ProviderUnavailable
from .validation import validate_statements
from .workflows import (
    DISCLAIMER,
    SYSTEM_RULES,
    _annotate,
    _join,
    _kinds,
    _matter_line,
    _record,
    _safe,
    _source_view,
    _statement_schema,
    build_pack,
    generate,
    sources_md,
    statement_md,
)

# --- List of Dates and Events ----------------------------------------------------------


def _cell(text: str) -> str:
    return " ".join(text.replace("|", "/").split())


def list_of_dates(db: Session, ctx: Ctx, matter: Matter, include_unreviewed: bool = False) -> Draft:
    events = db.scalars(
        select(MatterEvent).where(MatterEvent.matter_id == matter.id, MatterEvent.tenant_id == ctx.tenant_id,
                                  MatterEvent.review_status != "rejected")
    ).all()
    approved = [e for e in events if e.review_status == "approved"]
    unreviewed = [e for e in events if e.review_status == "suggested"]
    chosen = approved + (unreviewed if include_unreviewed else [])
    chosen.sort(key=lambda e: (e.event_date is None, e.event_date or "", e.page_number or 0))
    files = dict(db.execute(select(Document.id, Document.filename).where(Document.matter_id == matter.id)).all())

    parties = "; ".join(f"{p.get('name')} ({p.get('role')})" if p.get("role") else p.get("name", "") for p in matter.parties)
    lines = [
        f"> **DRAFT** - prepared from the matter chronology. {DISCLAIMER}",
        "",
        "# LIST OF DATES AND EVENTS",
        "",
        f"**Matter:** {matter.title}",
    ]
    if matter.court:
        lines.append(f"**Court:** {matter.court}")
    if matter.case_number:
        lines.append(f"**Case no.:** {matter.case_number}")
    if parties:
        lines.append(f"**Parties:** {parties}")
    lines += ["", "| Date | Event | Source |", "|---|---|---|"]
    sources: list[dict[str, Any]] = []
    for e in chosen:
        date = e.event_date or f"{e.date_text} (date not fully stated)"
        flag = " _(unreviewed)_" if e.review_status != "approved" else ""
        conflict = " **[Possible conflict: check]**" if e.conflict_note else ""
        src = f"{files.get(e.document_id, 'document')}, {place(files.get(e.document_id), e.page_number)}" if e.document_id else "Lawyer entry"
        lines.append(f"| {_cell(date)} | {_cell(e.description)}{flag}{conflict} | {_cell(src)} |")
        if e.document_id:
            sources.append({"label": f"E{len(sources) + 1}", "kind": "document", "document_id": e.document_id,
                            "filename": files.get(e.document_id), "page_number": e.page_number,
                            "text": e.source_quote or "", "score": 0})
    lines.append("")
    if not chosen:
        lines.append("_No approved chronology events yet. Review the Chronology tab first._")
    if unreviewed and not include_unreviewed:
        lines.append(f"_{len(unreviewed)} suggested event(s) awaiting review were left out._")

    draft = Draft(tenant_id=ctx.tenant_id, matter_id=matter.id, kind="list_of_dates",
                  title=f"List of Dates - {matter.title}"[:300], content="\n".join(lines), sources=sources,
                  created_by=ctx.user_id)
    db.add(draft)
    db.commit()
    return draft


# --- Case review -----------------------------------------------------------------------

CASE_REVIEW_PROMPT_VERSION = "case_review/2"
# Roughly 100k tokens of case file per review. Larger files are reviewed in part, and the
# omitted documents are named in the result rather than silently dropped.
CASE_REVIEW_MAX_CHARS = 400_000

CASE_REVIEW_SYSTEM = SYSTEM_RULES + """

Task: review the whole case file for the advocate. Report:
- overview: the core facts and each party's case, as briefly as possible.
- contradictions: places where documents (or one document) state different dates, amounts, quantities or facts.
  Cite every source involved.
- missing_evidence: documents or proof that the file refers to or that the case obviously needs but that are not
  in the file (e.g. invoices, notices, delivery records, board resolutions). Cite where they are referred to.
- opposing_arguments: the strongest points the other side is likely to raise, grounded in the file (kind "analysis").
- questions_for_client: specific factual questions the advocate should put to the client.
Prefer fewer, well-supported points over many weak ones."""

CASE_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "array", "items": _statement_schema(["fact", "analysis"])},
        "contradictions": {"type": "array", "items": _statement_schema(["fact", "analysis"])},
        "missing_evidence": {"type": "array", "items": _statement_schema(["fact", "analysis"])},
        "opposing_arguments": {"type": "array", "items": _statement_schema(["fact", "analysis"])},
        "questions_for_client": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["overview", "contradictions", "missing_evidence", "opposing_arguments", "questions_for_client"],
    "additionalProperties": False,
}

SECTIONS = [("overview", "Overview"), ("contradictions", "Contradictions and inconsistencies"),
            ("missing_evidence", "Missing or unproduced evidence"), ("opposing_arguments", "Likely opposing arguments")]

_REFERENCE = re.compile(
    r"\b((?:Annexure|Exhibit|Ex\.|Invoice No\.?|Receipt No\.?|Bill No\.?|Challan No\.?|Letter No\.?)\s*[A-Z0-9][A-Z0-9/\-]*)",
    re.IGNORECASE,
)


def _case_file(db: Session, ctx: Ctx, matter: Matter) -> tuple[list[Passage], list[str], dict[str, Document]]:
    older = superseded(db, ctx.tenant_id, matter.id)
    docs = db.scalars(select(Document).where(Document.matter_id == matter.id, Document.tenant_id == ctx.tenant_id,
                                             Document.status == "ready").order_by(Document.created_at)).all()
    passages: list[Passage] = []
    omitted: list[str] = []
    used = 0
    for doc in (d for d in docs if d.id not in older):
        pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == doc.id)
                           .order_by(DocumentPage.page_number)).all()
        size = sum(len(p.text) for p in pages)
        if used + size > CASE_REVIEW_MAX_CHARS:
            omitted.append(doc.filename)
            continue
        used += size
        passages += [
            Passage(source_id=f"D:{doc.id}:{p.page_number}:0", text=p.text,
                    meta={"kind": "document", "document_id": doc.id, "filename": doc.filename,
                          "page_number": p.page_number, "low_confidence": p.low_confidence, "version": doc.version})
            for p in pages if p.text.strip()
        ]
    return passages, omitted, older


def _deterministic_review(db: Session, ctx: Ctx, matter: Matter, by_label: dict[str, Passage]) -> dict[str, Any]:
    """Offline fallback: chronology conflicts and document references to check are on file."""
    label_of = {(p.meta["document_id"], p.meta["page_number"]): lbl for lbl, p in by_label.items()}
    contradictions = []
    for e in db.scalars(select(MatterEvent).where(MatterEvent.matter_id == matter.id, MatterEvent.tenant_id == ctx.tenant_id,
                                                  MatterEvent.conflict_note.is_not(None),
                                                  MatterEvent.review_status != "rejected")).all():
        lbl = label_of.get((e.document_id, e.page_number))
        contradictions.append({"text": f"{e.date_text}: {e.description} - {e.conflict_note}", "kind": "source_excerpt",
                               "citations": [{"source_id": lbl, "quote": e.source_quote or ""}] if lbl else []})
    seen: set[str] = set()
    references = []
    for lbl, p in by_label.items():
        for m in _REFERENCE.finditer(p.text):
            ref = " ".join(m.group(1).split())
            if ref.lower() in seen:
                continue
            seen.add(ref.lower())
            references.append({"text": f"Referenced: {ref} - check that it is on file.", "kind": "source_excerpt",
                               "citations": [{"source_id": lbl, "quote": sentence_around(p.text, m.start(), m.end())}]})
    return {"overview": [], "contradictions": contradictions, "missing_evidence": references[:40],
            "opposing_arguments": [], "questions_for_client": []}


def case_review(db: Session, ctx: Ctx, matter: Matter, focus: str | None = None) -> dict[str, Any]:
    passages, omitted, older = _case_file(db, ctx, matter)
    sources_xml, texts, by_label = build_pack(passages)
    result: LLMResult | None = None
    notice = None
    if omitted:
        notice = (f"The case file is larger than one review can cover; these documents were not reviewed: "
                  f"{', '.join(omitted)}. Run a focused review or split the matter.")
    notice = _join(notice, exclusion_notice(older))

    if not passages:
        out = {"overview": [], "contradictions": [], "missing_evidence": [], "opposing_arguments": [],
               "questions_for_client": [], "status": "insufficient_evidence"}
    else:
        focus_line = f"\n\nThe advocate asks you to focus on: <focus>{_safe(focus)}</focus>" if focus else ""
        user = (f"{_matter_line(matter)}\n\n"
                f"{sources_xml}\n\nReview this case file.{focus_line}")
        try:
            result = generate(db, ctx, "case_review", matter.id, system=CASE_REVIEW_SYSTEM, user=user, schema=CASE_REVIEW_SCHEMA)
            out = result.data
        except ProviderUnavailable as exc:
            out = _deterministic_review(db, ctx, matter, by_label)
            msg = (f"{exc}. Showing deterministic checks only: chronology date conflicts and documents the file refers to. "
                   "Generated analysis (overview, opposing arguments, questions) was not produced.")
            notice = _join(notice, msg)
        out["status"] = "reviewed" if result else "partial"

    statements = [s for key, _ in SECTIONS for s in out.get(key, [])]
    validation = validate_statements(statements, texts, _kinds(by_label))
    _annotate(statements, by_label)
    ex = _record(db, ctx, matter_id=matter.id, workflow="case_review", prompt_version=CASE_REVIEW_PROMPT_VERSION,
                 query=focus, source_ids=[p.source_id for p in passages], output=out,
                 validation={**validation, "omitted_documents": omitted, "older_versions_excluded": len(older)}, result=result)

    # Keep only cited pages with the draft, not a copy of the whole case file.
    cited = {c.get("source_id") for s in statements for c in s.get("citations", [])}
    cited_labels = {lbl: p for lbl, p in by_label.items() if lbl in cited}

    lines = [f"> **DRAFT** - {DISCLAIMER}", "", f"# Case review - {matter.title}", ""]
    if focus:
        lines += [f"**Focus:** {focus}", ""]
    if notice:
        lines += [f"_{notice}_", ""]
    for key, heading in SECTIONS:
        if out.get(key):
            lines += [f"## {heading}", ""] + [statement_md(s) for s in out[key]] + [""]
    if out.get("questions_for_client"):
        lines += ["## Questions for the client", ""] + [f"- {q}" for q in out["questions_for_client"]] + [""]
    draft = Draft(tenant_id=ctx.tenant_id, matter_id=matter.id, kind="case_review",
                  title=(f"Case review - {focus}" if focus else f"Case review - {matter.title}")[:300],
                  content="\n".join(lines + sources_md(cited_labels)),
                  sources=[_source_view(lbl, p) for lbl, p in cited_labels.items()],
                  ai_execution_id=ex.id, created_by=ctx.user_id)
    db.add(draft)
    db.commit()
    return {"execution_id": ex.id, "draft_id": draft.id, **out, "validation": validation, "omitted_documents": omitted,
            "provider": ex.provider, "degraded": result is None, "notice": notice, "disclaimer": DISCLAIMER}
