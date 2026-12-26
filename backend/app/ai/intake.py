"""Reads what a new client said and lists people, dates, facts, questions and gaps for a lawyer to review.

It records what was said. It gives no view on the merits, the prospects or the law.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..deps import Ctx
from ..models import Intake, new_id
from ..retrieval import Passage
from . import dates
from .evidence import tone_check
from .provider import LLMResult, ProviderUnavailable
from .validation import norm, quote_in, statement_checks
from .workflows import SYSTEM_RULES, _join, _record, build_pack, generate

PROMPT_VERSION = "intake/1"
KINDS = {"person": "People", "event": "Events", "fact": "Other facts", "issue": "Questions for the advocate to consider", "missing": "Still missing"}

SYSTEM = SYSTEM_RULES + """

Task: a member of a law chambers wrote down what a new client said. List what an advocate needs in order to take the matter further.
- summary: two to four neutral sentences on what the client says happened. Write "the client says"; do not present it as established.
- people: everyone named, with their part in the dispute.
- events: everything with a date or a time, one entry each. date_text is the date exactly as written.
- facts: other statements that matter, one each.
- people, events and facts need a quote copied verbatim from the source.
- issues: open questions of fact or law the advocate may want to consider, worded as questions. Do not answer them. Name no provision and no case.
- missing: details, documents or proof that the statement refers to or leaves out.
- Never say whether the client is right, whether a claim will succeed, or what the client should do."""

_QUOTED = {"text": {"type": "string"}, "quote": {"type": "string"}}


def _list(properties: dict) -> dict:
    return {"type": "array", "items": {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}}


SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "people": _list(_QUOTED),
        "events": _list({**_QUOTED, "date_text": {"type": "string"}}),
        "facts": _list(_QUOTED),
        "issues": {"type": "array", "items": {"type": "string"}},
        "missing": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "people", "events", "facts", "issues", "missing"],
    "additionalProperties": False,
}


def item(kind: str, text: str, origin: str, quote: str | None = None, date_text: str | None = None, status: str = "suggested") -> dict[str, Any]:
    text = " ".join(text.split())
    hits = dates.find_dates(date_text) if date_text else []
    return {"id": new_id(), "kind": kind, "text": text, "quote": quote, "date_text": date_text, "event_date": hits[0].iso if hits else None,
            "origin": origin, "status": status, "checks": (statement_checks(text, [quote]) if quote else []) + tone_check(text, [quote or ""])}


def gaps(form: dict[str, Any]) -> list[str]:
    """What the form itself leaves open."""
    text = form.get("description") or ""
    out = []
    if not form.get("email") and not form.get("phone"):
        out.append("A telephone number or e-mail address for the client")
    if not form.get("address"):
        out.append("The client's address")
    if not form.get("other_parties"):
        out.append("The name of the other side, needed for the conflict check")
    if text and not dates.find_dates(text):
        out.append("Dates of the main events. Limitation depends on them")
    if not form.get("documents_mentioned"):
        out.append("Which documents the client has")
    if not form.get("client_wants"):
        out.append("What the client wants to achieve")
    return out


def extract(db: Session, ctx: Ctx, row: Intake) -> dict[str, Any]:
    """Replace open suggestions. Whatever a person has approved, rejected or written stays, and is not suggested again."""
    form = dict(row.form)
    text = "\n\n".join(t for t in (form.get("description"), form.get("documents_mentioned"), form.get("client_wants")) if t)
    found: list[dict[str, Any]] = []
    result: LLMResult | None = None
    notice, summary, dropped = None, None, 0
    if text:
        xml, texts, _ = build_pack([Passage(source_id="I:statement", text=text, meta={"kind": "statement", "title": "What the client said"})])
        try:
            result = generate(db, ctx, "intake", None, system=SYSTEM, user=f"{xml}\n\nRead this statement.", schema=SCHEMA)
            summary = " ".join(result.data["summary"].split())
            for key, kind in (("people", "person"), ("events", "event"), ("facts", "fact")):
                for x in result.data[key]:
                    if quote_in(x["quote"], texts["S1"]):
                        found.append(item(kind, x["text"], "ai", x["quote"], x.get("date_text")))
                    else:
                        dropped += 1
            found += [item(kind, t, "ai") for kind in ("issue", "missing") for t in result.data["issues" if kind == "issue" else "missing"]]
        except ProviderUnavailable as exc:
            notice = f"{exc}. Only dates and gaps in the form were found. Read the statement for people, facts and questions."
            found += [item("event", e["description"], "rule", e["description"], e["date_text"]) for e in dates.rule_events(text)]
    found += [item("missing", t, "rule") for t in gaps(form)]

    db.refresh(row, with_for_update=True)  # someone may have reviewed items while the model worked
    kept = [x for x in row.items if x["status"] != "suggested" or x["origin"] == "manual"]
    seen = {(x["kind"], norm(x["text"])) for x in kept} | {(x["kind"], norm(x["quote"])) for x in kept if x["quote"]}
    new = []
    for x in found:
        keys = {(x["kind"], norm(x["text"]))} | ({(x["kind"], norm(x["quote"]))} if x["quote"] else set())
        if not keys & seen:
            new.append(x)
            seen |= {(x["kind"], norm(x["text"]))}
    row.items = kept + new
    if summary:
        row.summary = summary
    ex = _record(db, ctx, matter_id=None, workflow="intake", prompt_version=PROMPT_VERSION, query=None, source_ids=[f"intake:{row.id}"],
                 output=result.data if result else {}, validation={"dropped_unverified": dropped}, result=result)
    row.ai_execution_id = ex.id
    db.commit()
    return {"items_added": len(new), "dropped_unverified": dropped, "mode": "ai" if result else "rule", "notice": _join(notice)}


def report(row: Intake) -> str:
    """The structured report, from the form and the approved items."""
    form = row.form
    lines = ["> **DRAFT** - Record of what the client said. It is not legal advice, and nothing in it has been verified.", "", "# INTAKE REPORT", "",
             f"**Client:** {form['client_name']}" + (f" ({form['client_role']})" if form.get("client_role") else "")]
    contact = ", ".join(form[k] for k in ("phone", "email", "address") if form.get(k))
    others = "; ".join(p["name"] + (f" ({p['role']})" if p.get("role") else "") for p in form.get("other_parties", []))
    lines += [f"\n**Contact:** {contact or 'not given'}", f"\n**Other parties:** {others or 'not given'}", ""]
    if row.summary:
        lines += ["## Summary", "", row.summary, ""]
    for kind, heading in KINDS.items():
        rows = sorted((x for x in row.items if x["kind"] == kind and x["status"] == "approved"), key=lambda x: x["event_date"] or "9999")
        if rows:
            lines += [f"## {heading}", "", *(f"- {x['date_text'] + ': ' if x['date_text'] and x['date_text'] not in x['text'] else ''}{x['text']}" for x in rows), ""]
    for key, heading in (("documents_mentioned", "Documents mentioned"), ("client_wants", "What the client wants"), ("description", "What the client said")):
        if form.get(key):
            lines += [f"## {heading}", "", form[key], ""]
    if row.conflict:
        n = len(row.conflict.get("matches", []))
        lines += ["## Conflict check", "", f"{n} similar name(s) found when the enquiry was approved." if n else "No similar name was found in the firm's records when the enquiry was approved."]
        if row.conflict.get("note"):
            lines += ["", f"Advocate's note: {row.conflict['note']}"]
    waiting = sum(x["status"] == "suggested" for x in row.items)
    if waiting:
        lines += ["", f"_{waiting} suggestion(s) awaiting review were left out._"]
    return "\n".join(lines)
