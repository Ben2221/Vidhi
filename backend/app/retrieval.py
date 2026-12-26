"""Keyword retrieval (BM25) over matter documents and legal authorities.

Authorization happens *before* this module is called: callers pass an already-authorized
matter id, and every query here filters on tenant_id + matter_id.

Passages are stored with their stemmed terms (indexing.py), so a search never re-reads the text it does not
return. For the shared corpus on PostgreSQL an inverted index picks the candidates; on SQLite all are scored.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import Text, any_, case, cast, func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from . import synonyms
from .ai.dates import find_dates
from .models import AuthorityName, AuthorityPassage, Document, DocumentPage, DocumentPassage, LegalAuthority, Provision
from .scripts_text import INDIAN, ascii_digits, canonical
from .versions import superseded

_TOKEN = re.compile(rf"[a-z0-9{INDIAN}]+(?:[./][a-z0-9]+)*")
STOPWORDS = set(
    "a an the of and or to in on at for by with from as is are was were be been being that this these those it its "
    "which who whom what when where why how did does do has have had not no any all such shall may can will would "
    "said there their them they he she his her him i we you our your than then into upon under about".split()
)
# Share of the question's idf-weighted terms a passage must contain to count as evidence when
# no model is available to judge relevance (offline / degraded mode).
MIN_COVERAGE = 0.3  # tuned on evals/sample_benchmark.json; re-tune on the lawyer-reviewed benchmark


# Words that frame a question rather than describe its subject.
QUESTION_WORDS = set(
    "much many whether also any please tell give list explain describe mention mentioned state stated date dates "
    "time happened happen exactly".split()
)
_IRREGULAR = {"payment": "pay", "payments": "pay", "paid": "pay", "made": "make", "sent": "send", "gave": "give", "given": "give", "issued": "issue",
              "sold": "sell", "bought": "buy", "held": "hold", "filed": "file", "signed": "sign"}


def stem(t: str) -> str:
    """Tiny suffix stemmer: enough to match delivered/delivery/deliver, payments/payment."""
    if t in _IRREGULAR:
        return _IRREGULAR[t]
    if not t.isalpha() or len(t) <= 4:
        return t
    for suf in ("ments", "ment", "ings", "ing", "ies", "ied", "ed", "es", "ly", "s", "e", "y"):
        if t.endswith(suf) and len(t) - len(suf) >= 4 and not (suf == "ly" and t.endswith("ply")):
            base = t[: -len(suf)]
            if suf in ("ed", "ing", "ings") and base[-1] == base[-2] and base[-1] not in "lsz":
                return base[:-1]  # remitted, stopping
            return base
    return t


def tokenize(text: str, query: bool = False) -> list[str]:
    drop = STOPWORDS | QUESTION_WORDS if query else STOPWORDS
    return [stem(t) for t in _TOKEN.findall(ascii_digits(canonical(text)).lower()) if t not in drop and len(t) > 1]


def date_terms(text: str) -> list[str]:
    """Search terms for full dates, so that "16 August 2022" finds 16.08.2022 and "August" finds it too."""
    out = []
    for d in {h.iso for h in find_dates(text) if h.iso}:
        out += [f"date{d}", stem(date.fromisoformat(d).strftime("%B").lower())]
    return out


def index_terms(text: str) -> list[str]:
    """Terms stored for a passage. Very long unbroken strings from bad scans would overflow the database index."""
    return [t[:60] for t in tokenize(text) + date_terms(text)]


@dataclass
class Passage:
    source_id: str  # stable id given to the model: e.g. "D:<doc>:<page>:<n>" or "A:<passage id>"
    text: str
    score: float = 0.0
    meta: dict = field(default_factory=dict)


# --- ranking -----------------------------------------------------------------------------------------

K1, B = 1.5, 0.75
SYNONYM_WEIGHT = 0.6
SHORTLIST = 60  # passages whose full text is read to look for exact phrases


@dataclass
class Row:
    """What ranking needs to know about a passage before its text is read."""

    key: Any
    terms: list[str]


@dataclass
class Stats:
    count: int
    average_length: float
    df: dict[str, int]


def query_groups(query: str) -> list[dict[str, float]]:
    """One group per word of the question: the word itself, and other words lawyers use for it at a lower weight."""
    groups, seen = [], set()
    for term in tokenize(query, query=True) + [t for t in date_terms(query) if t.startswith("date")]:
        if term in seen:
            continue
        seen.add(term)
        groups.append({term: 1.0} | {s: SYNONYM_WEIGHT for s in synonyms.of(term) if s != term})
    return groups


def stats_of(rows: list[Row], groups: list[dict[str, float]]) -> Stats:
    wanted = {t for g in groups for t in g}
    df: Counter[str] = Counter()
    for r in rows:
        df.update(wanted.intersection(r.terms))
    return Stats(len(rows), sum(len(r.terms) for r in rows) / (len(rows) or 1) or 1.0, df)


def rank(groups: list[dict[str, float]], rows: list[Row], stats: Stats) -> list[tuple[float, float, Row]]:
    """(score, coverage, row), best first. Coverage is the share of the question, by rarity, that the passage contains."""
    def idf(n: int) -> float:
        return math.log(1 + (stats.count - min(n, stats.count) + 0.5) / (n + 0.5))

    # A word absent everywhere keeps the greatest weight, so "not found" stays recognisable.
    weight = [max((idf(stats.df.get(t, 0)) for t in g if stats.df.get(t)), default=idf(0)) for g in groups]
    total = sum(weight) or 1.0
    out = []
    for r in rows:
        tf = Counter(r.terms)
        score = covered = 0.0
        for g, w in zip(groups, weight):
            best = 0.0
            for term, factor in g.items():
                if n := tf.get(term):
                    norm = n + K1 * (1 - B + B * len(r.terms) / stats.average_length)
                    best = max(best, factor * idf(stats.df.get(term, 0)) * n * (K1 + 1) / norm)
            if best:
                score += best
                covered += w
        if score > 0:
            out.append((score, round(covered / total, 3), r))
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def _phrase_boost(query: str, passages: list[Passage]) -> None:
    phrase = canonical(query).strip().lower()
    for p in passages:
        if len(phrase) > 6 and phrase in canonical(p.text).lower():
            p.score *= 1.5
        p.score = round(p.score, 4)


def _bm25(query: str, passages: list[Passage], k: int) -> list[Passage]:
    """Rank passages held in memory."""
    groups = query_groups(query)
    rows = [Row(p, index_terms(p.text)) for p in passages]
    out = []
    for score, coverage, r in rank(groups, rows, stats_of(rows, groups)):
        r.key.score, r.key.meta["coverage"] = score, coverage
        out.append(r.key)
    _phrase_boost(query, out)
    return sorted(out, key=lambda p: p.score, reverse=True)[:k]


# --- a matter's documents -------------------------------------------------------------------------------


def search_matter(
    db: Session, tenant_id: str, matter_id: str, query: str, k: int = 8, document_ids: list[str] | None = None,
    include_older_versions: bool = False,
) -> list[Passage]:
    """Passages of a matter's processed documents. Replaced versions are left out unless asked for by id."""
    groups = query_groups(query)
    if not groups:
        return []
    old = superseded(db, tenant_id, matter_id)
    stmt = select(Document).where(Document.tenant_id == tenant_id, Document.matter_id == matter_id, Document.status == "ready")
    if document_ids:
        stmt = stmt.where(Document.id.in_(document_ids))
    elif old and not include_older_versions:
        stmt = stmt.where(Document.id.not_in(list(old)))
    docs = {d.id: d for d in db.scalars(stmt)}
    indexed = [d.id for d in docs.values() if d.index_version]
    rows = [Row(r.id, r.terms.split()) for r in db.execute(
        select(DocumentPassage.id, DocumentPassage.terms)
        .where(DocumentPassage.tenant_id == tenant_id, DocumentPassage.matter_id == matter_id, DocumentPassage.document_id.in_(indexed)))]
    # Documents read before the index existed: pass over their pages until the worker has indexed them.
    waiting = set(docs) - set(indexed)
    loose: dict[int, tuple[str, int, int, str | None, str]] = {}
    if waiting:
        from .chunks import Numbering, page_passages

        for page in db.scalars(select(DocumentPage).where(DocumentPage.tenant_id == tenant_id, DocumentPage.matter_id == matter_id,
                                                          DocumentPage.document_id.in_(waiting)).order_by(DocumentPage.document_id, DocumentPage.page_number)):
            for i, (locator, text) in enumerate(page_passages(page.text, page.page_number, Numbering())):
                loose[len(loose)] = (page.document_id, page.page_number, i, locator, text)
                rows.append(Row(len(loose) - 1, index_terms(text)))
    top = rank(groups, rows, stats_of(rows, groups))[:max(SHORTLIST, k)]
    stored = {p.id: p for p in db.scalars(select(DocumentPassage).where(DocumentPassage.id.in_([r.key for _, _, r in top if isinstance(r.key, str)])))}
    unsure = {(d, n) for d, n in db.execute(select(DocumentPage.document_id, DocumentPage.page_number).where(
        DocumentPage.document_id.in_(list(docs)), DocumentPage.low_confidence))}
    out = []
    for score, coverage, r in top:
        if isinstance(r.key, str):
            p = stored[r.key]
            doc_id, page_number, seq, locator, text = p.document_id, p.page_number, p.seq, p.locator, p.text
        else:
            doc_id, page_number, seq, locator, text = loose[r.key]
        out.append(Passage(source_id=f"D:{doc_id}:{page_number}:{seq}", text=text, score=score, meta={
            "kind": "document", "document_id": doc_id, "filename": docs[doc_id].filename, "page_number": page_number, "locator": locator,
            "low_confidence": (doc_id, page_number) in unsure, "version": docs[doc_id].version, "superseded": doc_id in old,
            "coverage": coverage}))
    _phrase_boost(query, out)
    return sorted(out, key=lambda p: p.score, reverse=True)[:k]


# --- legal authorities --------------------------------------------------------------------------------------


def _not_in_force(db: Session, as_of: str) -> set[str]:
    """Acts, rules and notifications that a later version had replaced by `as_of`, or that had not started.

    Dates that are not recorded never hide a version: the caller sees both and the missing date.
    """
    rows = db.execute(select(LegalAuthority.id, LegalAuthority.supersedes_id, LegalAuthority.effective_date)
                      .where(LegalAuthority.authority_type != "judgment", LegalAuthority.status == "ready")).all()
    previous = {r.id: r.supersedes_id for r in rows}
    out: set[str] = set()
    for r in rows:
        if not r.effective_date:
            continue
        if r.effective_date > as_of:
            out.add(r.id)
            continue
        older, seen = previous.get(r.id), {r.id}
        while older and older not in seen:
            out.add(older)
            seen.add(older)
            older = previous.get(older)
    return out


CANDIDATES = 400
COMMON = 0.2  # a word in more than this share of the corpus does not select candidates by itself
_SECTION_REF = re.compile(r"(?:\b(?:section|sec|s|u/s)\.?\s*|\u00a7\s*)(\d{1,4}[A-Z]{0,3})\b", re.I)
_RULE_REF = re.compile(r"\bO(?:rder)?\.?\s*([IVXLC]+[A-Z]?|\d{1,2})[\s,]*R(?:ule)?\.?\s*(\d{1,3}[A-Z]?)\b", re.I)


def _roman(n: str) -> str:
    if not n.isdigit():
        return n.upper()
    value, out = int(n), ""
    for size, sign in ((50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while value >= size:
            out, value = out + sign, value - size
    return out


def provision_refs(query: str) -> set[str]:
    """Provision numbers named in a question: "s. 138" and "Order 7 Rule 11"."""
    return {m.group(1).upper() for m in _SECTION_REF.finditer(query)} | {
        f"Order {_roman(m.group(1))} Rule {m.group(2).upper()}" for m in _RULE_REF.finditer(query)}


def term_array():
    """The indexed expression. The migration creates the index on exactly this."""
    return func.string_to_array(AuthorityPassage.terms, literal(" ", literal_execute=True), type_=ARRAY(Text))


def _authority_rows(db: Session, groups: list[dict[str, float]], where: list) -> tuple[list[Row], Stats]:
    base = select(AuthorityPassage.id, AuthorityPassage.terms).join(LegalAuthority, LegalAuthority.id == AuthorityPassage.authority_id)\
        .outerjoin(Provision, Provision.id == AuthorityPassage.provision_id).where(*where)
    if db.get_bind().dialect.name != "postgresql":
        rows = [Row(i, t.split()) for i, t in db.execute(base)]
        return rows, stats_of(rows, groups)
    terms = sorted({t for g in groups for t in g})
    count, average = db.execute(select(func.count(), func.coalesce(func.avg(AuthorityPassage.term_count), 1.0))).one()
    df = {t: db.scalar(select(func.count()).select_from(AuthorityPassage).where(term_array().contains(cast([t], ARRAY(Text))))) for t in terms}
    stats = Stats(count, float(average) or 1.0, df)
    present = [t for t in terms if df[t]]
    if not present:
        return [], stats
    selective = [t for t in present if df[t] <= COMMON * count] or present
    weight = sum((case((literal(t) == any_(term_array()), math.log(1 + (count - df[t] + 0.5) / (df[t] + 0.5))), else_=0.0) for t in present),
                 start=literal(0.0))
    rows = db.execute(base.where(term_array().overlap(cast(selective, ARRAY(Text)))).order_by(weight.desc(), AuthorityPassage.term_count)
                      .limit(CANDIDATES))
    return [Row(i, t.split()) for i, t in rows], stats


def search_authorities(
    db: Session,
    query: str,
    k: int = 10,
    authority_type: str | None = None,
    court: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    current_only: bool = True,
    as_of: str | None = None,
    authority_ids: list[str] | None = None,
) -> list[Passage]:
    """`as_of` (ISO date) returns the version of each Act, rule or notification in force on that day.

    The date range applies to the decision date of judgments and the effective date of everything else.
    """
    from . import citations

    groups = query_groups(query)
    if not groups:
        return []
    is_judgment = LegalAuthority.authority_type == "judgment"
    relevant_date = case((is_judgment, LegalAuthority.decision_date), else_=LegalAuthority.effective_date)
    where = [LegalAuthority.status == "ready"]
    if as_of:
        where.append(LegalAuthority.is_current.is_(True) | ~is_judgment)
        if hidden := _not_in_force(db, as_of):
            where.append(LegalAuthority.id.not_in(hidden))
        # Dates recorded for a single provision. One without dates is never hidden.
        where += [func.coalesce(Provision.effective_from, "") <= as_of, func.coalesce(Provision.effective_to, "9999") >= as_of]
    elif current_only:
        where.append(LegalAuthority.is_current.is_(True))
    if authority_ids:
        where.append(LegalAuthority.id.in_(authority_ids))
    if authority_type:
        where.append(LegalAuthority.authority_type == authority_type)
    if court:
        where.append(LegalAuthority.court_or_issuer.ilike(f"%{court}%"))
    if date_from:
        where.append(relevant_date >= date_from)
    if date_to:
        where.append(relevant_date <= date_to)

    # What the question names outright is always considered: a case by its citation, a section by its number.
    named = {citations.key(f.normal) for f in citations.find(query)} | {citations.key(query)}
    named_authorities = set(db.scalars(select(AuthorityName.authority_id).where(AuthorityName.key.in_(named))))
    refs = provision_refs(query)
    rows, stats = _authority_rows(db, groups, where)
    if named_authorities or refs:
        extra = select(AuthorityPassage.id, AuthorityPassage.terms).join(LegalAuthority, LegalAuthority.id == AuthorityPassage.authority_id)\
            .outerjoin(Provision, Provision.id == AuthorityPassage.provision_id)\
            .where(*where, LegalAuthority.id.in_(named_authorities) | Provision.number.in_(refs)).limit(CANDIDATES)
        have = {r.key for r in rows}
        rows += [Row(i, t.split()) for i, t in db.execute(extra) if i not in have]
    ranked = rank(groups, rows, stats)
    scores = {r.key: (score, coverage) for score, coverage, r in ranked[:max(SHORTLIST, 3 * k)]}
    if named_authorities or refs:
        scores |= {r.key: (score, coverage) for score, coverage, r in ranked if r.key not in scores and r.key not in have}
    # A case asked for by a citation that its own text does not print: show how it begins.
    for aid in named_authorities:
        if not any(k in scores for k in db.scalars(select(AuthorityPassage.id).where(AuthorityPassage.authority_id == aid))):
            first = max((s for s, _ in scores.values()), default=0.0) + 1
            scores |= {i: (first, 0.0) for i in db.scalars(select(AuthorityPassage.id).join(LegalAuthority, LegalAuthority.id == AuthorityPassage.authority_id)
                                                          .outerjoin(Provision, Provision.id == AuthorityPassage.provision_id)
                                                          .where(*where, AuthorityPassage.authority_id == aid).order_by(AuthorityPassage.seq).limit(3))}
    found = db.execute(select(AuthorityPassage, LegalAuthority, Provision).join(LegalAuthority, LegalAuthority.id == AuthorityPassage.authority_id)
                       .outerjoin(Provision, Provision.id == AuthorityPassage.provision_id).where(AuthorityPassage.id.in_(list(scores)))).all()
    out = []
    for ap, la, pr in found:
        score, coverage = scores[ap.id]
        if la.id in named_authorities:
            score *= 2
        if pr is not None and pr.number in refs:
            score *= 2
        out.append(Passage(source_id=f"A:{ap.id}", text=ap.text, score=score, meta={
            "kind": "authority", "authority_id": la.id, "title": la.title, "citation": la.citation, "court_or_issuer": la.court_or_issuer,
            "authority_type": la.authority_type, "decision_date": la.decision_date, "effective_date": la.effective_date,
            "source_url": la.source_url, "version": la.version, "superseded": not la.is_current, "locator": ap.locator,
            "page_number": ap.page_number, "coverage": coverage,
            **({"provision": pr.number, "provision_heading": pr.heading, "in_force_from": pr.effective_from, "in_force_to": pr.effective_to} if pr else {}),
        }))
    _phrase_boost(query, out)
    out.sort(key=lambda p: (-p.score, p.source_id))
    out = out[:k]
    treatments = citations.treatments_of(db, list({p.meta["authority_id"] for p in out}))
    for p in out:
        if w := citations.warning(treatments.get(p.meta["authority_id"], [])):
            p.meta["treatment_warning"] = {**w, "text": citations.describe(w)}
    return out
