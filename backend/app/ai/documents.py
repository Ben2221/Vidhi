"""Documents written from a template, the approved facts and the authorities an advocate chose.

The template fixes the structure. Code fills in what is known, the model writes only the marked parts, every fact or
statement of law must quote a source, and whatever is missing stays visible as "[TO FILL: ...]".
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import today
from ..deps import Ctx
from ..labels import place
from ..models import Document, Draft, EvidenceLink, Fact, LegalAuthority, Matter, MatterEvent, Tenant, User
from ..retrieval import Passage, search_authorities
from ..templates import BLOCKS, FIELD, Template, side_of
from .judgments import _passages as authority_passages
from .provider import LLMResult, ProviderUnavailable
from .validation import statement_checks
from .workflows import (DISCLAIMER, SYSTEM_RULES, _attr, _join, _record, _source_view, _statement_schema, build_pack, check_statements, generate,
                        sources_md, statement_md)

PROMPT_VERSION = "document/1"
MAX_FACTS = 250
PASSAGES_PER_AUTHORITY = 4
SIDES = {"claimant": "the claimant's side", "defendant": "the defendant's side", "other": "someone else", "unknown": "a side not recorded"}

SYSTEM = SYSTEM_RULES + """

Task: write the numbered parts of a legal document for the advocate, one entry in "parts" for every id in <parts>.
- The sources are facts the advocate has approved, the advocate's own instructions, and legal authorities the advocate chose. Use nothing else.
- An approved fact records what a side says. Attribute it to that side unless the document speaks for that side.
- kind "fact": something that happened. kind "law": a legal rule; it must cite an authority. kind "submission": argument or a request.
  kind "formal": connecting or formal wording that asserts nothing.
- Each paragraph is one or two sentences, written as it should stand in the document, without a number and without source labels.
- Never supply a name, date, amount, address, provision or citation that is not in the sources. List it under "missing" for that part instead,
  as a short description of the detail that is needed.
- Do not accuse anyone of a crime or of dishonesty unless a source says so and you attribute it.
- If nothing in the sources belongs in a part, return no paragraphs for it and say what is missing."""

SCHEMA = {
    "type": "object",
    "properties": {"parts": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "paragraphs": {"type": "array", "items": _statement_schema(["fact", "law", "submission", "formal"])},
            "missing": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["id", "paragraphs", "missing"],
        "additionalProperties": False,
    }}},
    "required": ["parts"],
    "additionalProperties": False,
}


def to_fill(what: str) -> str:
    return f"[TO FILL: {' '.join(what.replace(']', ')').replace('[', '(').split())}]"


def _facts(db: Session, ctx: Ctx, matter: Matter) -> tuple[list[Passage], int]:
    """Approved facts, with approved evidence for and against each, then approved chronology events."""
    files = dict(db.execute(select(Document.id, Document.filename).where(Document.matter_id == matter.id, Document.tenant_id == ctx.tenant_id)).all())
    links: dict[str, list[EvidenceLink]] = {}
    for x in db.scalars(select(EvidenceLink).where(EvidenceLink.matter_id == matter.id, EvidenceLink.tenant_id == ctx.tenant_id,
                                                   EvidenceLink.review_status == "approved")):
        links.setdefault(x.fact_id, []).append(x)

    def passage(row: Fact | MatterEvent, lines: list[str]) -> Passage:
        if row.source_quote:
            lines.append(f'Source words: "{row.source_quote}"')
        meta = ({"kind": "document", "document_id": row.document_id, "filename": files.get(row.document_id), "page_number": row.page_number}
                if row.document_id else {"kind": "statement", "title": "Entered by the advocate"})
        return Passage(source_id=f"F:{row.id}", text="\n".join(lines), meta=meta)

    out = []
    for f in db.scalars(select(Fact).where(Fact.matter_id == matter.id, Fact.tenant_id == ctx.tenant_id, Fact.review_status == "approved")
                        .order_by(Fact.created_at)):
        lines = [f.text, f"({f.kind.capitalize()} by {SIDES[f.side]})"]
        lines += [f'{x.relation.capitalize()} it: {files.get(x.document_id)}, {place(files.get(x.document_id), x.page_number)}: "{x.quote}"' for x in links.get(f.id, [])]
        out.append(passage(f, lines))
    events = db.scalars(select(MatterEvent).where(MatterEvent.matter_id == matter.id, MatterEvent.tenant_id == ctx.tenant_id,
                                                  MatterEvent.review_status == "approved")).all()
    for e in sorted(events, key=lambda e: e.event_date or "9999"):
        out.append(passage(e, [f"{e.date_text}: {e.description}", *([f"({e.conflict_note})"] if e.conflict_note else [])]))
    return out[:MAX_FACTS], max(0, len(out) - MAX_FACTS)


def _authorities(db: Session, authorities: list[LegalAuthority], query: str) -> list[Passage]:
    out = []
    for a in authorities:
        out += search_authorities(db, query, k=PASSAGES_PER_AUTHORITY, authority_ids=[a.id], current_only=False) or authority_passages(db, a)[0][:PASSAGES_PER_AUTHORITY]
    return out


def _known(db: Session, ctx: Ctx, matter: Matter) -> dict[str, str]:
    names: dict[str, list[str]] = {"claimant": [], "defendant": [], "other": []}
    for p in matter.parties:
        if p.get("name"):
            names[side_of(p.get("role"))].append(p["name"])
    user, firm = db.get(User, ctx.user_id), db.get(Tenant, ctx.tenant_id)
    return {"court": matter.court or "", "case_number": matter.case_number or "", "matter": matter.title, "claimants": ", ".join(names["claimant"]),
            "defendants": ", ".join(names["defendant"]), "advocate": user.name if user else "", "firm": firm.name if firm else "",
            "today": today().strftime("%d.%m.%Y")}


FIELD_NAMES = {"court": "Name of the court", "case_number": "Case number", "claimants": "Name of the first party", "defendants": "Name of the second party",
               "advocate": "Name of the advocate", "firm": "Name of the chambers"}


def _one_line(text: str) -> str:
    return " ".join(text.split())


def write_document(db: Session, ctx: Ctx, matter: Matter, template: Template, *, acting_for: str = "", details: dict[str, str] | None = None,
                   instructions: str | None = None, authorities: list[LegalAuthority] | None = None) -> dict[str, Any]:
    details = {k: v for k, v in (details or {}).items() if v and v.strip()}
    facts, left_out = _facts(db, ctx, matter)
    query = _one_line(" ".join([template.name, instructions or "", *(p.text for p in facts)]))[:4000]
    own = [Passage(source_id="I:instructions", text=instructions, meta={"kind": "statement", "title": "The advocate's instructions"})] if instructions else []
    passages = facts + own + _authorities(db, authorities or [], query)
    sources_xml, texts, by_label = build_pack(passages)

    heading, parts = "", []
    for line in template.body.splitlines():
        if line.startswith("#"):
            heading = line.lstrip("# ")
        m = FIELD.fullmatch(line.strip())
        if m and m.group(1) in ("facts", "write"):
            parts.append({"id": f"P{len(parts) + 1}", "field": m.group(1), "heading": heading, "guide": m.group(2)})

    result: LLMResult | None = None
    notice = None
    written: dict[str, dict[str, Any]] = {}
    if not passages:
        notice = "There are no approved facts yet, so only the structure was prepared. Approve facts in the Evidence tab or events in the Chronology tab."
    elif parts:
        wanted = "\n".join(f'{p["id"]} | {_attr(FIELD.sub("", p["heading"]))} | {_attr(p["guide"])}' for p in parts)
        user = (f"Document: {_attr(template.name)}\nMatter: {_attr(matter.title)} | Court: {_attr(matter.court or 'unknown')}\n"
                f"The document speaks for: {SIDES.get(acting_for, 'not stated')}\n\n{sources_xml}\n\n<parts>\n{wanted}\n</parts>")
        try:
            result = generate(db, ctx, "document", matter.id, system=SYSTEM, user=user, schema=SCHEMA)
            ids = {p["id"] for p in parts}
            written = {p["id"]: p for p in result.data["parts"] if p["id"] in ids}
        except ProviderUnavailable as exc:
            notice = f"{exc}. Approved facts are listed as they stand, and the parts that need writing are marked."
    if not result:
        plain = [{"text": p.text.splitlines()[0], "kind": "fact", "citations": [{"source_id": lbl, "quote": p.text.splitlines()[0]}]}
                 for lbl, p in by_label.items() if p.source_id.startswith("F:")]
        written = {p["id"]: {"paragraphs": plain, "missing": []} for p in parts if p["field"] == "facts" and plain}
    if left_out:
        notice = _join(notice, f"{left_out} approved entries did not fit and were left out.")

    statements = [s for p in written.values() for s in p["paragraphs"]]
    validation = check_statements(statements, texts, by_label)
    for s in statements:
        s["text"] = _one_line(s["text"])
        if s["kind"] in ("submission", "formal"):  # argument needs no source, but a date or an amount in it does
            s["checks"] += statement_checks(s["text"], [texts[c["source_id"]] for c in s["citations"] if c.get("verified")], polarity=False)

    known = _known(db, ctx, matter)
    ex = _record(db, ctx, matter_id=matter.id, workflow="document", prompt_version=PROMPT_VERSION, query=template.name,
                 source_ids=[p.source_id for p in passages], output={"parts": written}, validation=validation, result=result)

    number, queue = 0, iter(parts)

    def block(m) -> list[str]:
        nonlocal number
        if m.group(1) == "dates":
            return _dates(db, ctx, matter)
        part = written.get(next(queue)["id"], {"paragraphs": [], "missing": []})
        out = []
        for s in part["paragraphs"]:
            number += 1
            out += [f"{number}. {statement_md(s)[2:]}", ""]
        out += [line for x in part["missing"] for line in (to_fill(x), "")]
        return out or [to_fill(m.group(2)), ""]

    def value(m) -> str:
        name, label = m.group(1), m.group(2)
        found = details.get(label) if name == "ask" else known[name]
        return _one_line(found) if found else to_fill(label or FIELD_NAMES.get(name, name))

    lines = [f"> **DRAFT** - {DISCLAIMER}", ""]
    for line in template.body.splitlines():
        m = FIELD.fullmatch(line.strip())
        if m and m.group(1) in BLOCKS:
            lines += block(m)
        else:
            lines.append(FIELD.sub(value, line))
    cited = {c["source_id"] for s in statements for c in s["citations"]}
    used = {lbl: p for lbl, p in by_label.items() if lbl in cited}
    if used:
        lines += ["", *sources_md(used)]
    draft = Draft(tenant_id=ctx.tenant_id, matter_id=matter.id, kind=template.kind, title=f"{template.name} - {matter.title}"[:300], content="\n".join(lines),
                  sources=[_source_view(lbl, p) for lbl, p in used.items()], ai_execution_id=ex.id, created_by=ctx.user_id)
    db.add(draft)
    db.commit()
    return {"execution_id": ex.id, "draft_id": draft.id, "validation": validation, "provider": ex.provider, "degraded": result is None,
            "notice": notice, "disclaimer": DISCLAIMER}


def _dates(db: Session, ctx: Ctx, matter: Matter) -> list[str]:
    from .drafting import _cell

    events = db.scalars(select(MatterEvent).where(MatterEvent.matter_id == matter.id, MatterEvent.tenant_id == ctx.tenant_id,
                                                  MatterEvent.review_status == "approved")).all()
    if not events:
        return [to_fill("Dates: approve events in the Chronology tab"), ""]
    rows = [f"| {_cell(e.event_date or e.date_text)} | {_cell(e.description)} |" for e in sorted(events, key=lambda e: e.event_date or "9999")]
    return ["| Date | Event |", "|---|---|", *rows, ""]
