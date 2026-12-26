"""Evidence: facts stated in the file, what each document says about them, and statements that do not agree.

Everything found here is a suggestion with a quotation that was checked against its page. Nothing is put as a
conclusion about fraud, perjury or misconduct; that is for the advocate and the court.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..chunks import Numbering, units
from ..deps import Ctx
from ..labels import place
from ..models import Document, DocumentPage, Draft, EvidenceLink, Fact, Finding, Matter
from ..retrieval import Passage, search_matter
from ..versions import exclusion_notice, superseded
from . import dates
from .drafting import _REFERENCE, _case_file, _cell
from .provider import LLMResult, ProviderUnavailable
from .validation import norm, quote_in, statement_checks
from .workflows import (DISCLAIMER, SYSTEM_RULES, _attr, _chunks, _combined, _join, _record, _safe, build_pack, check_statements, generate)

Progress = Callable[[int, int], None] | None

# Words that accuse. A finding may quote them, but must not say them in Vidhi's own voice.
_ACCUSES = re.compile(r"\b(?:fraud\w*|perjur\w*|forge\w*|lie[sd]?|lying|liar|dishonest\w*|misconduct|fabricat\w*|cheat(?:ed|ing)\w*|concoct\w*)\b", re.I)


def tone_check(text: str, quotes: list[str]) -> list[str]:
    said = {m.group(0).lower() for q in quotes for m in _ACCUSES.finditer(q)}
    own = [m.group(0) for m in _ACCUSES.finditer(text) if m.group(0).lower() not in said]
    return [f"Reads as an accusation (\u201c{own[0]}\u201d). Reword it as a difference between the documents."] if own else []


def current_documents(db: Session, ctx: Ctx, matter: Matter) -> tuple[list[Document], dict[str, Document]]:
    older = superseded(db, ctx.tenant_id, matter.id)
    docs = db.scalars(select(Document).where(Document.matter_id == matter.id, Document.tenant_id == ctx.tenant_id, Document.status == "ready")
                      .order_by(Document.created_at)).all()
    return [d for d in docs if d.id not in older], older


# --- facts -----------------------------------------------------------------------------------------------------

FACTS_PROMPT_VERSION = "facts/1"
FACTS_SCHEMA = {
    "type": "object",
    "properties": {"facts": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "one fact, in one plain sentence that can be understood alone"},
            "kind": {"type": "string", "enum": ["allegation", "admission", "denial", "fact"]},
            "side": {"type": "string", "enum": ["claimant", "defendant", "other", "unknown"], "description": "who says it"},
            "source_id": {"type": "string"}, "quote": {"type": "string"}},
        "required": ["text", "kind", "side", "source_id", "quote"], "additionalProperties": False}}},
    "required": ["facts"],
    "additionalProperties": False,
}
FACTS_SYSTEM = SYSTEM_RULES + """

Task: list the facts that matter to the dispute and are stated in this part of one document. One fact per entry.
- allegation: a party says it happened. admission: a party accepts something against its interest. denial: a party says it did not happen, or
  disputes it. fact: a neutral record states it, such as an invoice, a bank entry or an order.
- Name who, what, when and how much, as the document does. Copy a verbatim quote of 8 to 300 characters that contains it.
- Leave out legal argument, prayers, addresses, and formal parts. Do not say whether a fact is true."""

_SIDE_OF = {"plaint_or_petition": "claimant", "written_statement_or_reply": "defendant"}
_STATEMENTS = ("plaint_or_petition", "written_statement_or_reply", "affidavit", "notice_or_letter")
_ADMITS = re.compile(r"\b(?:is|are|was|were)\s+(?:not disputed|admitted)\b|\badmits?\b|\bnot denied\b", re.I)
_DENIES = re.compile(r"\bden(?:y|ies|ied|ying)\b|\bdisput(?:es|ed)\b|\bnever\b|\bfalse\b|\bincorrect\b|\bis not\b|\bdid not\b", re.I)
_FORMAL = re.compile(r"\b(?:prayer|court[- ]fee|jurisdiction|maintainable|cause of action|verified at|costs)\b", re.I)


def _rule_facts(doc: Document, pages: list[DocumentPage]) -> list[dict[str, Any]]:
    """Without a model: the first sentence of each numbered paragraph of a pleading, affidavit or letter."""
    if doc.doc_type not in _STATEMENTS:
        return []
    out, numbering = [], Numbering()
    for p in pages:
        for u in units(p.text, p.page_number, numbering):
            if not u.label:
                continue
            body = u.text.split(maxsplit=1)[-1]
            sentence = dates.sentence_around(body, 0, min(len(body), 1), limit=300)
            if len(sentence) < 25 or _FORMAL.search(sentence):
                continue
            kind = "admission" if _ADMITS.search(sentence) else "denial" if _DENIES.search(sentence) else "allegation"
            out.append({"text": sentence, "kind": kind, "side": _SIDE_OF.get(doc.doc_type, "unknown"), "source_id": f"P{p.page_number}", "quote": sentence})
    return out


def extract_facts(db: Session, ctx: Ctx, matter: Matter, progress: Progress = None) -> dict[str, Any]:
    """Read every document, then replace the unreviewed suggestions in one short transaction."""
    docs, older = current_documents(db, ctx, matter)
    work: list[tuple[Document, list[DocumentPage]]] = []
    for d in docs:
        pages = db.scalars(select(DocumentPage).where(DocumentPage.document_id == d.id).order_by(DocumentPage.page_number)).all()
        work += [(d, chunk) for chunk in _chunks([p for p in pages if p.text.strip()])]
    mode, notice, dropped = "ai", None, 0
    results: list[LLMResult] = []
    found: list[tuple[Document, int, str, dict[str, Any]]] = []
    for n, (doc, chunk) in enumerate(work):
        if progress:
            progress(n, len(work))
        by_label = {f"P{p.page_number}": p for p in chunk}
        facts: list[dict[str, Any]] = []
        if mode == "ai":
            xml = "\n".join(f'<source id="{lbl}" file="{_attr(doc.filename)}" page="{p.page_number}">\n{_safe(p.text)}\n</source>' for lbl, p in by_label.items())
            try:
                r = generate(db, ctx, "facts", matter.id, system=FACTS_SYSTEM, user=f"<sources>\n{xml}\n</sources>\n\nList the facts.",
                             schema=FACTS_SCHEMA, effort="medium")
                results.append(r)
                facts = r.data.get("facts", [])
            except ProviderUnavailable as exc:
                mode = "rule"
                notice = f"{exc}. Facts were taken from the numbered paragraphs of pleadings, affidavits and letters instead."
        if mode == "rule":
            facts = _rule_facts(doc, chunk)
        for f in facts:
            page = by_label.get(f.get("source_id", ""))
            if page is None or not quote_in(f.get("quote", ""), page.text):
                dropped += 1
            else:
                found.append((doc, page.page_number, mode, f))
    if progress:
        progress(len(work), len(work))

    db.commit()  # see the latest review decisions
    # Keep what a person has worked on, including a suggested fact that they linked to evidence.
    used = select(EvidenceLink.fact_id).where(EvidenceLink.matter_id == matter.id,
                                              (EvidenceLink.origin == "manual") | (EvidenceLink.review_status != "suggested"))
    db.execute(delete(Fact).where(Fact.matter_id == matter.id, Fact.tenant_id == ctx.tenant_id, Fact.origin != "manual",
                                  Fact.review_status == "suggested", Fact.id.not_in(used)).execution_options(synchronize_session=False))
    there = set(db.scalars(select(Document.id).where(Document.matter_id == matter.id, Document.tenant_id == ctx.tenant_id)))
    seen = {(f.document_id, norm(f.source_quote or "")) for f in db.scalars(select(Fact).where(Fact.matter_id == matter.id, Fact.tenant_id == ctx.tenant_id))}
    created = 0
    for doc, page_number, origin, f in found:
        key = (doc.id, norm(f["quote"]))
        if doc.id not in there or key in seen:
            continue
        seen.add(key)
        db.add(Fact(tenant_id=ctx.tenant_id, matter_id=matter.id, text=str(f["text"])[:2000], kind=f["kind"], side=f["side"], document_id=doc.id,
                    page_number=page_number, source_quote=f["quote"], origin=origin, checks=statement_checks(f["text"], [f["quote"]])))
        created += 1
    stats = {"documents": len(docs), "facts_created": created, "facts_dropped_unverified": dropped, "mode": mode}
    _record(db, ctx, matter_id=matter.id, workflow="facts", prompt_version=FACTS_PROMPT_VERSION, query=None, source_ids=[d.id for d in docs],
            output=stats, validation={"dropped": dropped}, result=_combined(results))
    db.commit()
    return {**stats, "notice": _join(notice, exclusion_notice(older))}


# --- what each document says about each fact -----------------------------------------------------------------------

MAP_PROMPT_VERSION = "evidence_map/1"
FACTS_PER_CALL = 6
PASSAGES_PER_FACT = 6
MAP_SCHEMA = {
    "type": "object",
    "properties": {"links": {"type": "array", "items": {
        "type": "object",
        "properties": {"fact_id": {"type": "string"}, "source_id": {"type": "string"}, "quote": {"type": "string"},
                       "relation": {"type": "string", "enum": ["supports", "contradicts", "mentions"]}, "explanation": {"type": "string"}},
        "required": ["fact_id", "source_id", "quote", "relation", "explanation"], "additionalProperties": False}}},
    "required": ["links"],
    "additionalProperties": False,
}
MAP_SYSTEM = SYSTEM_RULES + """

Task: for each fact in <facts>, say which sources bear on it.
- supports: the source states the fact or a detail that makes it more likely. contradicts: the source states something that cannot stand with it, or
  denies it. mentions: the source is about the same event but does neither.
- Give one link per source and fact, with a verbatim quote and one sentence of explanation. Skip sources that do not bear on a fact.
- Do not weigh the evidence and do not say which side is right. The facts are claims made by the parties, not established truth."""


def _candidates(db: Session, ctx: Ctx, matter: Matter, fact: Fact) -> list[Passage]:
    hits = search_matter(db, ctx.tenant_id, matter.id, fact.text, k=PASSAGES_PER_FACT + 4)
    own = [p for p in hits if (p.meta["document_id"], p.meta["page_number"]) == (fact.document_id, fact.page_number) and quote_in(fact.source_quote or "", p.text)]
    return [p for p in hits if p not in own and p.meta["coverage"] >= 0.2][:PASSAGES_PER_FACT]


def _rule_links(fact: Fact, passages: list[Passage]) -> list[dict[str, Any]]:
    """Without a model a passage can only be said to mention the same things; support is a judgment."""
    out = []
    for p in passages:
        if p.meta["coverage"] < 0.5:
            continue
        words = dates._sig(fact.text)
        parts = [s.strip() for s in re.split(r"(?<=[.;?!])\s+|\n", p.text) if len(s.strip()) >= 12]
        if parts:
            best = max(parts, key=lambda s: len(words & dates._sig(s)))
            out.append({"passage": p, "quote": best[:300], "relation": "mentions", "explanation": "Shares most of its terms with the fact. Read it to decide."})
    return out


def map_evidence(db: Session, ctx: Ctx, matter: Matter, progress: Progress = None) -> dict[str, Any]:
    facts = db.scalars(select(Fact).where(Fact.matter_id == matter.id, Fact.tenant_id == ctx.tenant_id, Fact.review_status != "rejected")
                       .order_by(Fact.created_at)).all()
    ids = [f.id for f in facts]
    mode, notice, dropped = "ai", None, 0
    results: list[LLMResult] = []
    found: list[tuple[str, Passage, str, dict[str, Any]]] = []
    groups = [facts[i:i + FACTS_PER_CALL] for i in range(0, len(facts), FACTS_PER_CALL)]
    for n, group in enumerate(groups):
        if progress:
            progress(n, len(groups))
        wanted = {f.id: _candidates(db, ctx, matter, f) for f in group}
        pack = list({p.source_id: p for ps in wanted.values() for p in ps}.values())
        if not pack:
            continue
        if mode == "ai":
            xml, _, by_label = build_pack(pack)
            names = {f"F{i + 1}": f for i, f in enumerate(group)}
            listed = "\n".join(f'<fact id="{k}" said_by="{f.side}">{_safe(f.text)}</fact>' for k, f in names.items())
            try:
                r = generate(db, ctx, "evidence_map", matter.id, system=MAP_SYSTEM, user=f"{xml}\n\n<facts>\n{listed}\n</facts>", schema=MAP_SCHEMA)
                results.append(r)
                for link in r.data.get("links", []):
                    fact, p = names.get(link["fact_id"]), by_label.get(link["source_id"])
                    if fact is None or p is None or not quote_in(link["quote"], p.text):
                        dropped += 1
                    else:
                        found.append((fact.id, p, "ai", link))
            except ProviderUnavailable as exc:
                mode = "rule"
                notice = f"{exc}. Passages that share terms with each fact are listed as \u201cmentions\u201d. Decide for each whether it supports or contradicts the fact."
        if mode == "rule":
            found += [(f.id, x["passage"], "rule", x) for f in group for x in _rule_links(f, wanted[f.id])]
    if progress:
        progress(len(groups), len(groups))

    db.commit()
    mine = (EvidenceLink.matter_id == matter.id, EvidenceLink.tenant_id == ctx.tenant_id)
    db.execute(delete(EvidenceLink).where(*mine, EvidenceLink.origin != "manual", EvidenceLink.review_status == "suggested"))
    there = set(db.scalars(select(Fact.id).where(Fact.id.in_(ids))))
    docs_there = set(db.scalars(select(Document.id).where(Document.matter_id == matter.id, Document.tenant_id == ctx.tenant_id)))
    seen = {(x.fact_id, x.document_id, x.page_number) for x in db.scalars(select(EvidenceLink).where(*mine))}
    created = 0
    for fact_id, p, origin, link in found:
        key = (fact_id, p.meta["document_id"], p.meta["page_number"])
        if fact_id not in there or key[1] not in docs_there or key in seen:
            continue
        seen.add(key)
        db.add(EvidenceLink(tenant_id=ctx.tenant_id, matter_id=matter.id, fact_id=fact_id, document_id=key[1], page_number=key[2], quote=link["quote"],
                            relation=link["relation"], explanation=str(link["explanation"])[:1000], origin=origin))
        created += 1
    stats = {"facts": len(facts), "links_created": created, "links_dropped_unverified": dropped, "mode": mode}
    _record(db, ctx, matter_id=matter.id, workflow="evidence_map", prompt_version=MAP_PROMPT_VERSION, query=None, source_ids=ids, output=stats,
            validation={"dropped": dropped}, result=_combined(results))
    db.commit()
    return {**stats, "notice": notice}


# --- matrix ------------------------------------------------------------------------------------------------------------


def matrix(db: Session, ctx: Ctx, matter: Matter) -> dict[str, Any]:
    """Facts down the side, documents across. A gap is a fact that no other document is linked to as support."""
    facts = db.scalars(select(Fact).where(Fact.matter_id == matter.id, Fact.tenant_id == ctx.tenant_id, Fact.review_status != "rejected")
                       .order_by(Fact.side, Fact.created_at)).all()
    links: dict[str, list[EvidenceLink]] = {}
    for x in db.scalars(select(EvidenceLink).where(EvidenceLink.matter_id == matter.id, EvidenceLink.tenant_id == ctx.tenant_id,
                                                   EvidenceLink.review_status != "rejected").order_by(EvidenceLink.page_number)):
        links.setdefault(x.fact_id, []).append(x)
    docs, _ = current_documents(db, ctx, matter)
    rows = []
    for f in facts:
        mine = links.get(f.id, [])
        supports = any(x.relation == "supports" for x in mine)
        against = any(x.relation == "contradicts" for x in mine)
        # Weigh nothing: only say what is on file.
        state = "disputed" if against or f.kind == "denial" else "admitted" if f.kind == "admission" else "supported" if supports else "no support found"
        rows.append({"fact": f, "links": mine, "state": state, "gap": not supports and f.kind not in ("admission", "denial")})
    return {"documents": docs, "rows": rows}


def matrix_draft(db: Session, ctx: Ctx, matter: Matter) -> Draft:
    """The matrix as a document: approved facts and links only."""
    m = matrix(db, ctx, matter)
    names = {d.id: d.filename for d in db.scalars(select(Document).where(Document.matter_id == matter.id, Document.tenant_id == ctx.tenant_id))}
    lines = [f"> **DRAFT** - {DISCLAIMER}", "", "# Evidence matrix", "", f"**Matter:** {matter.title}", "",
             "| No. | Fact | Stated by | Supporting | Contradicting | Position |", "|---|---|---|---|---|---|"]
    sources: list[dict[str, Any]] = []
    waiting = 0

    def cite(document_id: str, page_number: int, quote: str) -> str:
        label = f"E{len(sources) + 1}"
        sources.append({"label": label, "kind": "document", "document_id": document_id, "filename": names.get(document_id), "page_number": page_number,
                        "text": quote, "score": 0})
        return f"{names.get(document_id, 'document')}, {place(names.get(document_id), page_number)} [{label}]"

    n = 0
    for r in m["rows"]:
        f = r["fact"]
        if f.review_status != "approved":
            waiting += 1
            continue
        n += 1
        approved = [x for x in r["links"] if x.review_status == "approved"]
        waiting += len(r["links"]) - len(approved)
        own = cite(f.document_id, f.page_number, f.source_quote or "") if f.document_id else "Lawyer entry"
        col = {rel: "; ".join(cite(x.document_id, x.page_number, x.quote) for x in approved if x.relation == rel) for rel in ("supports", "contradicts")}
        state = ("Disputed" if col["contradicts"] or f.kind == "denial" else "Admitted" if f.kind == "admission" else
                 "Supported" if col["supports"] else "**No supporting document approved**")
        lines.append(f"| {n} | {_cell(f.text)} | {_cell(own)} | {_cell(col['supports']) or '-'} | {_cell(col['contradicts']) or '-'} | {state} |")
    lines.append("")
    if not n:
        lines.append("_No approved facts yet. Review them in the Evidence tab first._")
    if waiting:
        lines.append(f"_{waiting} suggestion(s) awaiting review were left out._")
    draft = Draft(tenant_id=ctx.tenant_id, matter_id=matter.id, kind="evidence_matrix", title=f"Evidence matrix - {matter.title}"[:300],
                  content="\n".join(lines), sources=sources, created_by=ctx.user_id)
    db.add(draft)
    db.commit()
    return draft


# --- statements that do not agree ----------------------------------------------------------------------------------------

COMPARE_PROMPT_VERSION = "statement_comparison/1"
_FINDING = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "kind": {"type": "string", "enum": ["conflict"]}, "citations": {
        "type": "array", "items": {"type": "object", "properties": {"source_id": {"type": "string"}, "quote": {"type": "string"}},
                                   "required": ["source_id", "quote"], "additionalProperties": False}}},
    "required": ["text", "kind", "citations"], "additionalProperties": False,
}
STATEMENTS_SCHEMA = {
    "type": "object",
    "properties": {"inconsistencies": {"type": "array", "items": _FINDING}, "missing": {"type": "array", "items": _FINDING}},
    "required": ["inconsistencies", "missing"],
    "additionalProperties": False,
}
STATEMENTS_SYSTEM = SYSTEM_RULES + """

Task: compare what these documents say about the same matters, such as a pleading with a notice, a reply, a witness statement or a record.
- inconsistencies: two passages that do not agree on a date, an amount, a quantity, a person, a place, a sequence, or on whether something happened;
  or a point raised in a later document that an earlier one would be expected to contain. Cite both passages. For a point left out earlier, cite the
  later passage and the earlier document's closest passage.
- missing: a document or witness that these papers refer to or rely on, which is not among them. Cite where it is referred to.
Word each as a possible difference to check: "The notice says ... ; the plaint says ...". Never call anyone untruthful and never use words such as
fraud, false, forged or perjury in your own voice. Differences of wording that do not change the meaning are not inconsistencies."""


def compare_statements(db: Session, ctx: Ctx, matter: Matter, document_ids: list[str], topic: str | None = None) -> dict[str, Any]:
    chosen = set(document_ids)
    passages, omitted, _ = _case_file(db, ctx, matter, only=chosen)
    xml, texts, by_label = build_pack(passages)
    result: LLMResult | None = None
    notice = f"Too long to read in one comparison, so left out: {', '.join(omitted)}." if omitted else None
    raw: list[tuple[str, dict[str, Any]]] = []
    if passages:
        about = f"\n\nThe advocate is interested in: <focus>{_safe(topic)}</focus>" if topic else ""
        try:
            result = generate(db, ctx, "statement_comparison", matter.id, system=STATEMENTS_SYSTEM, user=f"{xml}\n\nCompare these documents.{about}",
                              schema=STATEMENTS_SCHEMA)
            raw = [("inconsistency", x) for x in result.data["inconsistencies"]] + [("missing", x) for x in result.data["missing"]]
        except ProviderUnavailable as exc:
            raw = _rule_findings(by_label)
            notice = _join(notice, f"{exc}. Only differing dates for similar events, and annexures or invoices to look for, were checked.")
    statements = [x for _, x in raw]
    validation = check_statements(statements, texts, by_label)

    mine = (Finding.matter_id == matter.id, Finding.tenant_id == ctx.tenant_id)
    seen = {tuple(sorted(norm(c["quote"]) for c in f.citations)) for f in db.scalars(select(Finding).where(*mine))}
    created: list[Finding] = []
    dropped = 0
    for kind, x in raw:
        good = [c for c in x["citations"] if c.get("verified")]
        if not good or (kind == "inconsistency" and len({(c["document_id"], c["page_number"], c["quote"]) for c in good}) < 2):
            dropped += 1  # an inconsistency needs both sides on the page
            continue
        key = tuple(sorted(norm(c["quote"]) for c in good))
        if key in seen:
            continue
        seen.add(key)
        checks = tone_check(x["text"], [c["quote"] for c in good]) + [c for c in x.get("checks", []) if "not in the quoted text" in c]
        f = Finding(tenant_id=ctx.tenant_id, matter_id=matter.id, kind=kind, text=x["text"][:2000], checks=checks, origin="ai" if result else "rule",
                    citations=[{k: c.get(k) for k in ("document_id", "filename", "page_number", "quote")} for c in good])
        db.add(f)
        created.append(f)
    _record(db, ctx, matter_id=matter.id, workflow="statement_comparison", prompt_version=COMPARE_PROMPT_VERSION, query=topic,
            source_ids=sorted(chosen), output={"created": len(created), "dropped": dropped}, validation=validation, result=result)
    db.commit()
    return {"created": len(created), "dropped_unverified": dropped, "mode": "ai" if result else "rule", "notice": notice}


def _rule_findings(by_label: dict[str, Passage]) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for lbl, p in by_label.items():
        for e in dates.rule_events(p.text):
            events.append({"event_date": e["date_iso"] or None, "description": e["description"], "label": lbl, "date_text": e["date_text"], "where": lbl})
    out: list[tuple[str, dict[str, Any]]] = []
    for a, b in dates.conflicting_pairs(events):
        x, y = events[a], events[b]
        if x["label"] == y["label"] and x["description"] == y["description"]:
            continue
        where = [f"{by_label[e['label']].meta['filename']} ({place(by_label[e['label']].meta['filename'], by_label[e['label']].meta['page_number'])})" for e in (x, y)]
        out.append(("inconsistency", {"kind": "conflict", "text": f"{where[0]} gives {x['date_text']}; {where[1]} gives {y['date_text']} for what may be the same event.",
                                      "citations": [{"source_id": e["label"], "quote": e["description"][:300]} for e in (x, y)]}))
    seen: set[str] = set()
    for lbl, p in by_label.items():
        for m in _REFERENCE.finditer(p.text):
            ref = " ".join(m.group(1).split())
            if ref.lower() not in seen:
                seen.add(ref.lower())
                out.append(("missing", {"kind": "conflict", "text": f"{ref} is referred to. Check that it is on file.",
                                        "citations": [{"source_id": lbl, "quote": dates.sentence_around(p.text, m.start(), m.end(), limit=300)}]}))
    return out[:60]
