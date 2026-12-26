"""Lexical retrieval (BM25) over matter pages and authority passages.

Authorization happens *before* this module is called: callers pass an already-authorized
matter id, and every query here filters on tenant_id + matter_id. This is the MVP retriever;
PostgreSQL FTS / pgvector hybrid retrieval can replace `_bm25` without changing callers.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from .models import AuthorityPassage, Document, DocumentPage, LegalAuthority
from .scripts_text import INDIAN, SENTENCE_END, ascii_digits, canonical
from .versions import superseded

_TOKEN = re.compile(rf"[a-z0-9{INDIAN}]+(?:[./][a-z0-9]+)*")
_SENTENCE = re.compile(rf"(?<=[{re.escape(SENTENCE_END)}])\s+")
STOPWORDS = set(
    "a an the of and or to in on at for by with from as is are was were be been being that this these those it its "
    "which who whom what when where why how did does do has have had not no any all such shall may can will would "
    "said there their them they he she his her him i we you our your than then into upon under about".split()
)
PASSAGE_CHARS = 900
# Share of the question's idf-weighted terms a passage must contain to count as evidence when
# no model is available to judge relevance (offline / degraded mode).
MIN_COVERAGE = 0.3  # tuned on evals/sample_benchmark.json; re-tune on the lawyer-reviewed benchmark


# Words that frame a question rather than describe its subject.
QUESTION_WORDS = set(
    "much many whether also any please tell give list explain describe mention mentioned state stated date dates "
    "time happened happen exactly".split()
)
_IRREGULAR = {"paid": "pay", "made": "make", "sent": "send", "gave": "give", "given": "give", "issued": "issue",
              "sold": "sell", "bought": "buy", "held": "hold", "filed": "file", "signed": "sign"}


def stem(t: str) -> str:
    """Tiny suffix stemmer: enough to match delivered/delivery/deliver, payments/payment."""
    if t in _IRREGULAR:
        return _IRREGULAR[t]
    if not t.isalpha() or len(t) <= 4:
        return t
    for suf in ("ments", "ment", "ings", "ing", "ies", "ied", "ed", "es", "ly", "s", "e", "y"):
        if t.endswith(suf) and len(t) - len(suf) >= 4:
            return t[: -len(suf)] + ("y" if suf in ("ies", "ied") else "")
    return t


def tokenize(text: str, query: bool = False) -> list[str]:
    drop = STOPWORDS | QUESTION_WORDS if query else STOPWORDS
    return [stem(t) for t in _TOKEN.findall(ascii_digits(canonical(text)).lower()) if t not in drop and len(t) > 1]


@dataclass
class Passage:
    source_id: str  # stable id given to the model: e.g. "D:<doc>:<page>:<n>" or "A:<passage id>"
    text: str
    score: float = 0.0
    meta: dict = field(default_factory=dict)


def split_page(text: str) -> list[str]:
    """Split page text into ~PASSAGE_CHARS chunks on paragraph/sentence boundaries."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(p) > PASSAGE_CHARS:
            sentences = _SENTENCE.split(p)
        else:
            sentences = [p]
        for s in sentences:
            if buf and len(buf) + len(s) > PASSAGE_CHARS:
                chunks.append(buf)
                buf = ""
            buf = f"{buf}\n{s}".strip() if buf else s
    if buf:
        chunks.append(buf)
    return chunks


def _bm25(query: str, passages: list[Passage], k: int, k1: float = 1.5, b: float = 0.75) -> list[Passage]:
    q_terms = tokenize(query, query=True)
    if not q_terms or not passages:
        return []
    docs = [tokenize(p.text) for p in passages]
    n = len(docs)
    avgdl = sum(len(d) for d in docs) / n or 1.0
    df: Counter[str] = Counter()
    for d in docs:
        df.update(set(d))
    q_counts = Counter(q_terms)
    phrase = canonical(query).strip().lower()
    # idf over the candidate set; a term absent everywhere gets the maximum weight.
    idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in q_counts}
    idf_total = sum(idf.values()) or 1.0
    scored: list[Passage] = []
    for p, d in zip(passages, docs):
        tf = Counter(d)
        p.meta["coverage"] = round(sum(idf[t] for t in q_counts if t in tf) / idf_total, 3)
        s = 0.0
        for term, qc in q_counts.items():
            if term not in tf:
                continue
            s += qc * idf[term] * (tf[term] * (k1 + 1)) / (tf[term] + k1 * (1 - b + b * len(d) / avgdl))
        if len(phrase) > 6 and phrase in canonical(p.text).lower():
            s *= 1.5  # exact phrase / citation match boost
        if s > 0:
            p.score = round(s, 4)
            scored.append(p)
    scored.sort(key=lambda p: p.score, reverse=True)
    return scored[:k]


def matter_passages(db: Session, tenant_id: str, matter_id: str, document_ids: list[str] | None = None,
                    include_older_versions: bool = False) -> list[Passage]:
    """Passages of a matter's processed documents. Replaced versions are left out unless asked for by id."""
    old = superseded(db, tenant_id, matter_id)
    stmt = (
        select(DocumentPage, Document.filename, Document.version)
        .join(Document, Document.id == DocumentPage.document_id)
        .where(
            DocumentPage.tenant_id == tenant_id,
            DocumentPage.matter_id == matter_id,
            Document.tenant_id == tenant_id,
            Document.status == "ready",
        )
    )
    if document_ids:
        stmt = stmt.where(DocumentPage.document_id.in_(document_ids))
    elif old and not include_older_versions:
        stmt = stmt.where(DocumentPage.document_id.not_in(list(old)))
    out: list[Passage] = []
    for page, filename, version in db.execute(stmt).all():
        for i, chunk in enumerate(split_page(page.text)):
            out.append(
                Passage(
                    source_id=f"D:{page.document_id}:{page.page_number}:{i}",
                    text=chunk,
                    meta={
                        "kind": "document",
                        "document_id": page.document_id,
                        "filename": filename,
                        "page_number": page.page_number,
                        "low_confidence": page.low_confidence,
                        "version": version,
                        "superseded": page.document_id in old,
                    },
                )
            )
    return out


def search_matter(
    db: Session, tenant_id: str, matter_id: str, query: str, k: int = 8, document_ids: list[str] | None = None,
    include_older_versions: bool = False,
) -> list[Passage]:
    return _bm25(query, matter_passages(db, tenant_id, matter_id, document_ids, include_older_versions), k)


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
) -> list[Passage]:
    """`as_of` (ISO date) returns the version of each Act, rule or notification in force on that day.

    The date range applies to the decision date of judgments and the effective date of everything else.
    """
    is_judgment = LegalAuthority.authority_type == "judgment"
    relevant_date = case((is_judgment, LegalAuthority.decision_date), else_=LegalAuthority.effective_date)
    stmt = select(AuthorityPassage, LegalAuthority).join(LegalAuthority, LegalAuthority.id == AuthorityPassage.authority_id)\
        .where(LegalAuthority.status == "ready")
    if as_of:
        stmt = stmt.where(LegalAuthority.is_current.is_(True) | ~is_judgment)
        if hidden := _not_in_force(db, as_of):
            stmt = stmt.where(LegalAuthority.id.not_in(hidden))
    elif current_only:
        stmt = stmt.where(LegalAuthority.is_current.is_(True))
    if authority_type:
        stmt = stmt.where(LegalAuthority.authority_type == authority_type)
    if court:
        stmt = stmt.where(LegalAuthority.court_or_issuer.ilike(f"%{court}%"))
    if date_from:
        stmt = stmt.where(relevant_date >= date_from)
    if date_to:
        stmt = stmt.where(relevant_date <= date_to)
    passages = [
        Passage(
            source_id=f"A:{ap.id}",
            text=ap.text,
            meta={
                "kind": "authority",
                "authority_id": la.id,
                "title": la.title,
                "citation": la.citation,
                "court_or_issuer": la.court_or_issuer,
                "authority_type": la.authority_type,
                "decision_date": la.decision_date,
                "effective_date": la.effective_date,
                "source_url": la.source_url,
                "version": la.version,
                "superseded": not la.is_current,
                "locator": ap.locator,
                "page_number": ap.page_number,
            },
        )
        for ap, la in db.execute(stmt).all()
    ]
    # Exact-citation lookups: boost passages whose authority citation matches the query.
    hits = _bm25(query, passages, k * 3)
    ql = query.lower().strip()
    for p in hits:
        cit = (p.meta.get("citation") or "").lower()
        if cit and (cit in ql or ql in cit):
            p.score *= 2
    hits.sort(key=lambda p: p.score, reverse=True)
    return hits[:k]
