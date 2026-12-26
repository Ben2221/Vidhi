"""Reading judgments: a structured summary of one, and a comparison of several. Every point quotes the judgment."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import citations
from ..deps import Ctx
from ..indexing import INDEX_VERSION
from ..models import AuthorityPassage, AuthoritySummary, Draft, LegalAuthority
from ..retrieval import Passage, search_authorities
from .provider import LLMResult, ProviderUnavailable
from .workflows import (DISCLAIMER, SYSTEM_RULES, _record, _safe, _source_view, _statement_schema, build_pack, check_statements, generate,
                        sources_md, statement_md)

SUMMARY_PROMPT_VERSION = "judgment_summary/1"
MAX_CHARS = 400_000
SUMMARY_PARTS = [("facts", "Facts"), ("issues", "Questions before the court"), ("arguments", "Arguments"), ("holding", "What the court held"),
                 ("reasons", "Reasons"), ("relief", "Order or relief"), ("statutes", "Provisions considered")]
SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {key: {"type": "array", "items": _statement_schema(["law", "fact", "analysis"])} for key, _ in SUMMARY_PARTS},
    "required": [key for key, _ in SUMMARY_PARTS],
    "additionalProperties": False,
}
SUMMARY_SYSTEM = SYSTEM_RULES + """

Task: summarise this judgment for an advocate. Use kind "fact" for the facts and arguments, "law" for what the court held and why.
Under arguments, always say whose argument it is; never present an argument as the court's view. Under holding, give only what the court
decided, not what it recorded as submissions, and mark remarks that were not needed for the decision as kind "analysis" with the word "obiter".
If there is a dissent or a separate opinion, say so and keep it apart. Leave a part empty if the judgment does not contain it."""


def _passages(db: Session, a: LegalAuthority) -> tuple[list[Passage], bool]:
    out, used = [], 0
    for ap in db.scalars(select(AuthorityPassage).where(AuthorityPassage.authority_id == a.id).order_by(AuthorityPassage.seq)):
        used += len(ap.text)
        if used > MAX_CHARS:
            return out, True
        out.append(_passage(a, ap))
    return out, False


def _passage(a: LegalAuthority, ap: AuthorityPassage) -> Passage:
    return Passage(source_id=f"A:{ap.id}", text=ap.text, meta={
        "kind": "authority", "authority_id": a.id, "title": a.title, "citation": a.citation, "court_or_issuer": a.court_or_issuer,
        "authority_type": a.authority_type, "decision_date": a.decision_date, "effective_date": a.effective_date, "source_url": a.source_url,
        "version": a.version, "superseded": not a.is_current, "locator": ap.locator, "page_number": ap.page_number})


def stored_summary(db: Session, a: LegalAuthority) -> AuthoritySummary | None:
    s = db.scalar(select(AuthoritySummary).where(AuthoritySummary.authority_id == a.id))
    return s if s and s.index_version == INDEX_VERSION and s.prompt_version == SUMMARY_PROMPT_VERSION else None


def summary_view(s: AuthoritySummary) -> dict[str, Any]:
    return {"parts": s.output["parts"], "truncated": s.output.get("truncated", False), "validation": s.validation, "model": s.model,
            "created_at": s.created_at, "disclaimer": DISCLAIMER}


def judgment_summary(db: Session, ctx: Ctx, a: LegalAuthority) -> dict[str, Any]:
    """Raises ProviderUnavailable without a model: picking sentences by rule could present an argument as the holding."""
    if s := stored_summary(db, a):
        return summary_view(s)
    passages, truncated = _passages(db, a)
    xml, texts, by_label = build_pack(passages)
    result = generate(db, ctx, "judgment_summary", None, system=SUMMARY_SYSTEM, user=f"{xml}\n\nSummarise this judgment.", schema=SUMMARY_SCHEMA)
    parts = [{"key": k, "heading": h, "statements": result.data.get(k, [])} for k, h in SUMMARY_PARTS]
    statements = [s for p in parts for s in p["statements"]]
    validation = check_statements(statements, texts, by_label)
    _record(db, ctx, matter_id=None, workflow="judgment_summary", prompt_version=SUMMARY_PROMPT_VERSION, query=a.title,
            source_ids=[a.id], output={"parts": parts}, validation=validation, result=result)
    old = db.scalar(select(AuthoritySummary).where(AuthoritySummary.authority_id == a.id))
    s = old or AuthoritySummary(authority_id=a.id)
    s.model, s.prompt_version, s.index_version = result.model, SUMMARY_PROMPT_VERSION, INDEX_VERSION
    s.output, s.validation = {"parts": parts, "truncated": truncated}, validation
    db.add(s)
    db.commit()
    return summary_view(s)


# --- comparison -------------------------------------------------------------------------------------------------

COMPARE_PROMPT_VERSION = "case_comparison/1"
COMPARE_SCHEMA = {
    "type": "object",
    "properties": {
        "points": {"type": "array", "items": {
            "type": "object",
            "properties": {"point": {"type": "string"},
                           "positions": {"type": "array", "items": _statement_schema(["law", "fact", "analysis"])}},
            "required": ["point", "positions"], "additionalProperties": False}},
        "reconciliation": {"type": "array", "items": _statement_schema(["law", "analysis"])},
        "gaps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["points", "reconciliation", "gaps"],
    "additionalProperties": False,
}
COMPARE_SYSTEM = SYSTEM_RULES + """

Task: compare these judgments on the advocate's question. For each point, state each judgment's position separately, naming the judgment, with
its own quotation. Points worth making: the facts that mattered, the rule applied, the result, and any limits the court put on its ruling.
Under reconciliation, say whether the judgments can stand together, considering the court, the size of the bench and the date only where the
sources state them. Under gaps, say what the sources do not settle."""


def compare_judgments(db: Session, ctx: Ctx, authorities: list[LegalAuthority], question: str, matter_id: str | None) -> dict[str, Any]:
    each = max(4, 24 // len(authorities))
    passages: list[Passage] = []
    unmatched = []
    for a in authorities:
        hits = search_authorities(db, question, k=each, current_only=False, authority_ids=[a.id])
        if not hits:
            unmatched.append(a.title)
        passages += hits
    xml, texts, by_label = build_pack(passages)
    result: LLMResult | None = None
    notice = f"Nothing on this question was found in: {', '.join(unmatched)}." if unmatched else None
    out: dict[str, Any]
    try:
        if not passages:
            raise ProviderUnavailable("No passage matched the question")
        result = generate(db, ctx, "case_comparison", matter_id, system=COMPARE_SYSTEM, user=f"{xml}\n\n<question>{_safe(question)}</question>",
                          schema=COMPARE_SCHEMA)
        out = result.data
    except ProviderUnavailable as exc:
        notice = " ".join(x for x in (f"{exc}. The passages closest to the question are listed side by side, without analysis.", notice) if x)
        out = {"points": [{"point": a.title, "positions": [
            {"text": f"{p.meta['title']}, {p.meta['locator']}", "kind": "source_excerpt", "citations": [{"source_id": lbl, "quote": texts[lbl][:300]}]}
            for lbl, p in by_label.items() if p.meta["authority_id"] == a.id][:4]} for a in authorities], "reconciliation": [], "gaps": []}
    statements = [s for p in out["points"] for s in p["positions"]] + out["reconciliation"]
    validation = check_statements(statements, texts, by_label)
    ex = _record(db, ctx, matter_id=matter_id, workflow="case_comparison", prompt_version=COMPARE_PROMPT_VERSION, query=question,
                 source_ids=[p.source_id for p in passages], output=out, validation=validation, result=result)
    lines = [f"> **DRAFT** - {DISCLAIMER}", "", "# Comparison of judgments", "", f"**Question:** {question}", "", "**Judgments:**", ""]
    treatments = citations.treatments_of(db, [a.id for a in authorities])
    for a in authorities:
        w = citations.warning(treatments.get(a.id, []))
        lines.append(f"- {a.title} ({a.citation or 'citation unknown'})" + (f" **[{citations.describe(w)}]**" if w else ""))
    lines.append("")
    if notice:
        lines += [f"_{notice}_", ""]
    for p in out["points"]:
        lines += [f"## {p['point']}", ""] + [statement_md(s) for s in p["positions"]] + [""]
    if out["reconciliation"]:
        lines += ["## Can they stand together?", ""] + [statement_md(s) for s in out["reconciliation"]] + [""]
    if out["gaps"]:
        lines += ["## Not settled by these judgments", ""] + [f"- {g}" for g in out["gaps"]] + [""]
    draft = Draft(tenant_id=ctx.tenant_id, matter_id=matter_id, kind="case_comparison", title=f"Comparison - {question}"[:300],
                  content="\n".join(lines + sources_md(by_label)), sources=[_source_view(lbl, p) for lbl, p in by_label.items()],
                  ai_execution_id=ex.id, created_by=ctx.user_id)
    db.add(draft)
    db.commit()
    return {"execution_id": ex.id, "draft_id": draft.id, "validation": validation, "degraded": result is None, "notice": notice}
