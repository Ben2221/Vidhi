"""Recognise Indian case citations and look them up in the corpus.

A citation that is not in the corpus is "not found here", never "does not exist": the corpus is limited.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AuthorityName, AuthorityTreatment, LegalAuthority

_Y = r"(?:19|20)\d{2}"
_DOT = r"\.?\s*"
_COURT = (r"S\.?\s?C|Del(?:hi)?|Bom(?:bay)?|Cal(?:cutta)?|Mad(?:ras)?|All(?:ahabad)?|Kar(?:nataka|nt)?|Ker(?:ala)?|Guj(?:arat)?|P\s?&\s?H|P&H|"
          r"Raj(?:asthan)?|MP|AP|Pat(?:na)?|Ori(?:ssa)?|Gau(?:hati)?|HP|J&K|Jhar(?:khand)?|Chh(?:attisgarh)?|Utt(?:arakhand)?|TS|Tri(?:pura)?|"
          r"Mani(?:pur)?|Megh(?:alaya)?|Sik(?:kim)?|PC|FC|NOC")

# (kind, pattern, how to write it). Order matters: longer forms first.
_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("neutral", re.compile(rf"\b({_Y})\s*INSC\s*(\d{{1,5}})\b", re.I), "{0} INSC {1}"),
    ("neutral", re.compile(rf"\b({_Y})\s*[:/]\s*([A-Z]{{2,6}}(?:-[A-Z]{{2,5}})?)\s*[:/]\s*0*(\d{{1,7}})(?:-[A-Z]{{2,3}})?\b"), "{0}:{1}:{2}"),
    ("scc_online", re.compile(rf"\b({_Y})\s+S{_DOT}C{_DOT}C{_DOT}\s*On\s?Line\s+([A-Z][A-Za-z&]{{1,8}})\s+(\d{{1,6}})\b", re.I), "{0} SCC OnLine {1} {2}"),
    ("scc", re.compile(rf"[(\[]({_Y})[)\]]\s*(Supp\.?\s*)?(?:\(?(\d{{1,2}})\)?)\s*S{_DOT}C{_DOT}C{_DOT}\s*(\((?:Cri|Civ|L&S|LS|Tax)\.?\))?\s*(\d{{1,5}})\b", re.I), "scc"),
    ("air", re.compile(rf"\bA{_DOT}I{_DOT}R{_DOT}\s*(?:\(?({_Y})\)?)\s*({_COURT})\.?\s*(\d{{1,5}})\b", re.I), "AIR {0} {1} {2}"),
    ("scr", re.compile(rf"[(\[]({_Y})[)\]]\s*(Supp\.?\s*)?(?:\(?(\d{{1,2}})\)?)?\s*S{_DOT}C{_DOT}R{_DOT}\s*(\d{{1,5}})\b", re.I), "scr"),
    ("scale", re.compile(rf"[(\[]?({_Y})[)\]]?\s*[(\[]?(\d{{1,2}})[)\]]?\s*SCALE\s*(\d{{1,5}})\b", re.I), "({0}) {1} SCALE {2}"),
    ("jt", re.compile(rf"\bJT\s*({_Y})\s*\((\d{{1,2}})\)\s*(SC)\s*(\d{{1,5}})\b", re.I), "JT {0} ({1}) {2} {3}"),
    ("crilj", re.compile(rf"\b({_Y})\s*Cri\.?\s*L\.?\s*J\.?\s*(\d{{1,5}})\b", re.I), "{0} CriLJ {1}"),
]


@dataclass(frozen=True)
class Found:
    text: str  # as written
    normal: str  # one spelling, for comparison
    kind: str
    start: int
    end: int


def _write(form: str, groups: tuple[str | None, ...]) -> str:
    if form == "scc":
        year, supp, volume, series, page = groups
        return f"({year}) {'Supp ' if supp else ''}{volume} SCC {(series or '').replace('.', '').title() + ' ' if series else ''}{page}"
    if form == "scr":
        year, supp, volume, page = groups
        return f"[{year}] {'Supp ' if supp else ''}{volume + ' ' if volume else ''}SCR {page}"
    return form.format(*(g.replace(".", "").replace(" ", "") if g else "" for g in groups))


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9&]", "", text.lower())


def find(text: str) -> list[Found]:
    out: list[Found] = []
    for kind, pattern, form in _PATTERNS:
        for m in pattern.finditer(text):
            if any(f.start < m.end() and m.start() < f.end for f in out):
                continue
            out.append(Found(" ".join(m.group(0).split()), _write(form, m.groups()), kind, m.start(), m.end()))
    return sorted(out, key=lambda f: f.start)


def keys_of(text: str | None) -> dict[str, str]:
    """{key: citation} for a citation field, which may list several parallel citations."""
    if not text:
        return {}
    found = {_key(f.normal): f.normal for f in find(text)}
    # Anything else (an Act number, a reporter not listed above) can still be matched exactly.
    for part in re.split(r"[;=]", text):
        if part.strip() and not find(part) and len(_key(part)) >= 5:
            found[_key(part)] = part.strip()
    return {k[:120]: v[:300] for k, v in found.items()}


def key(citation: str) -> str:
    found = find(citation)
    return _key(found[0].normal if found else citation)[:120]


def resolve(db: Session, keys: list[str]) -> dict[str, LegalAuthority]:
    """Current corpus version for each key that is in the corpus."""
    if not keys:
        return {}
    rows = db.execute(select(AuthorityName.key, LegalAuthority).join(LegalAuthority, LegalAuthority.id == AuthorityName.authority_id)
                      .where(AuthorityName.key.in_(keys), LegalAuthority.status == "ready")
                      .order_by(LegalAuthority.is_current, LegalAuthority.version)).all()
    return {k: a for k, a in rows}  # noqa: C416 - later rows (current versions) win


# --- how later judgments treat earlier ones ---------------------------------------------------------------

# Most serious first. The word is only a lead: a person has to read the passage.
TREATMENTS: list[tuple[str, re.Pattern[str]]] = [
    ("overruled", re.compile(r"\boverrul(?:e|es|ed|ing)\b|\bno longer good law\b|\bnot (?:a )?good law\b", re.I)),
    ("reversed", re.compile(r"\b(?:revers(?:e|es|ed|ing)|set(?:s|ting)? aside)\b", re.I)),
    ("doubted", re.compile(r"\bdoubt(?:s|ed|ing)?\b|\bper incuriam\b|\breferred to a larger bench\b", re.I)),
    ("distinguished", re.compile(r"\bdistinguish(?:es|ed|ing|able)?\b", re.I)),
    ("affirmed", re.compile(r"\b(?:affirm|uph(?:e)?ld|uphold)\w*\b", re.I)),
    ("followed", re.compile(r"\b(?:follow(?:s|ed|ing)?|relied (?:up)?on|reliance|reiterat\w+|approv(?:e|es|ed|ing))\b", re.I)),
]
NEGATIVE = ("overruled", "reversed", "doubted")
_SENTENCE = re.compile(r"(?<=[.;?!])\s+(?=[A-Z(\[\"“])")


def suggest_treatments(text: str) -> list[tuple[Found, str, str]]:
    """(citation, treatment, sentence) where a sentence cites a case and uses a word such as "distinguished"."""
    out = []
    pos = 0
    for sentence in _SENTENCE.split(text):
        start = text.index(sentence, pos)
        pos = start + len(sentence)
        cited = find(sentence)
        if not cited:
            continue
        treatment = next((name for name, pattern in TREATMENTS if pattern.search(sentence)), None)
        if treatment:
            out += [(c, treatment, sentence.strip()[:1500]) for c in cited]
    return out


def treatments_of(db: Session, authority_ids: list[str]) -> dict[str, list[dict]]:
    """How other judgments in the corpus treat each authority, most serious first. Rejected suggestions are left out."""
    if not authority_ids:
        return {}
    rows = db.execute(
        select(AuthorityName.authority_id, AuthorityTreatment, LegalAuthority)
        .join(AuthorityTreatment, AuthorityTreatment.cited_key == AuthorityName.key)
        .join(LegalAuthority, LegalAuthority.id == AuthorityTreatment.authority_id)
        .where(AuthorityName.authority_id.in_(authority_ids), AuthorityTreatment.status != "rejected",
               LegalAuthority.id != AuthorityName.authority_id, LegalAuthority.is_current, LegalAuthority.status == "ready")).all()
    rank = {name: i for i, (name, _) in enumerate(TREATMENTS)}
    out: dict[str, list[dict]] = {}
    seen = set()
    for target, t, by in rows:
        if (target, t.id) in seen:  # cited by two parallel citations
            continue
        seen.add((target, t.id))
        out.setdefault(target, []).append({
            "id": t.id, "treatment": t.treatment, "status": t.status, "quote": t.quote, "locator": t.locator,
            "by_id": by.id, "by_title": by.title, "by_citation": by.citation, "by_court": by.court_or_issuer, "by_date": by.decision_date})
    for items in out.values():
        items.sort(key=lambda x: (x["status"] != "verified", rank.get(x["treatment"], 99), x["by_date"] or ""))
    return out


def warning(treatments: list[dict]) -> dict | None:
    """The most serious adverse treatment, and whether a person has checked it."""
    bad = [t for t in treatments if t["treatment"] in NEGATIVE]
    return bad[0] if bad else None


def describe(w: dict) -> str:
    """One line for a treatment warning, honest about whether a person has checked it."""
    by = f"{w['by_title']}" + (f" ({w['by_citation']})" if w["by_citation"] else "")
    if w["status"] == "verified":
        return f"{w['treatment'].capitalize()} by {by}"
    return f"May have been {w['treatment']} by {by}: not yet checked, read {w['locator']}"


def check_text(db: Session, text: str) -> list[dict]:
    """Each citation in a text once, with the authority it names in the corpus, if any, and any adverse treatment."""
    first: dict[str, Found] = {}
    for f in find(text):
        first.setdefault(key(f.normal), f)
    known = resolve(db, list(first))
    treatments = treatments_of(db, [a.id for a in known.values()])
    out = []
    for k, f in first.items():
        a = known.get(k)
        w = warning(treatments.get(a.id, [])) if a else None
        out.append({"written": f.text, "citation": f.normal, "found": a is not None,
                    "authority": {"id": a.id, "title": a.title, "citation": a.citation, "court_or_issuer": a.court_or_issuer,
                                  "decision_date": a.decision_date} if a else None,
                    "warning": {**w, "text": describe(w)} if w else None})
    return out
