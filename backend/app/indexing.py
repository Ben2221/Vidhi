"""Build the search index: passages with their search terms, and what they cite.

Everything here is derived. When the way it is built changes, raise INDEX_VERSION: the worker rebuilds
older entries in the background (`refresh`), and until then search reads those documents page by page.
"""

from __future__ import annotations

import logging

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import citations
from .chunks import Numbering, page_passages, statute_passages
from .chunks import judgment_passages as _judgment_passages
from .db import system_session
from .models import (AuthorityCitation, AuthorityName, AuthorityPassage, AuthorityTreatment, Document, DocumentPage,
                     DocumentPassage, LegalAuthority, Provision)
from .retrieval import index_terms

log = logging.getLogger("vidhi.index")

INDEX_VERSION = 1


def index_document(db: Session, doc: Document, pages: list[tuple[int, str]]) -> None:
    db.execute(delete(DocumentPassage).where(DocumentPassage.document_id == doc.id))
    numbering = Numbering()
    for page, text in pages:
        for seq, (locator, passage) in enumerate(page_passages(text, page, numbering)):
            db.add(DocumentPassage(tenant_id=doc.tenant_id, matter_id=doc.matter_id, document_id=doc.id, page_number=page, seq=seq,
                                   locator=locator, text=passage, terms=" ".join(index_terms(passage))))
    doc.index_version = INDEX_VERSION


def index_names(db: Session, a: LegalAuthority) -> None:
    db.execute(delete(AuthorityName).where(AuthorityName.authority_id == a.id))
    db.add_all(AuthorityName(authority_id=a.id, key=k, citation=c) for k, c in citations.keys_of(a.citation).items())


def index_authority(db: Session, a: LegalAuthority, pages: list[tuple[int, str]]) -> int:
    """Replace the passages, provisions, citations and unreviewed treatment links of an authority."""
    # Keep what people recorded: provision dates and reviewed treatments survive re-indexing.
    recorded = {p.number: (p.effective_from, p.effective_to, p.amendment_note, p.amendment_source)
                for p in db.scalars(select(Provision).where(Provision.authority_id == a.id))}
    reviewed = {(t.cited_key, t.treatment, t.quote) for t in db.scalars(select(AuthorityTreatment).where(
        AuthorityTreatment.authority_id == a.id, AuthorityTreatment.status != "suggested"))}
    db.execute(delete(AuthorityTreatment).where(AuthorityTreatment.authority_id == a.id, AuthorityTreatment.status == "suggested"))
    for model in (AuthorityPassage, AuthorityCitation, Provision):
        db.execute(delete(model).where(model.authority_id == a.id))
    db.flush()

    rows: list[tuple[str, int, str, int | None]]
    found = []
    if a.authority_type == "judgment":
        rows = [(loc, page, text, None) for loc, page, text in _judgment_passages(pages)]
    else:
        found, rows = statute_passages(pages)
    provisions = []
    for seq, p in enumerate(found):
        eff_from, eff_to, note, source = recorded.get(p.number, (None, None, None, None))
        provisions.append(Provision(authority_id=a.id, number=p.number, heading=p.heading, page_number=p.page, seq=seq, effective_from=eff_from,
                                    effective_to=eff_to, amendment_note=note, amendment_source=source))
    db.add_all(provisions)
    db.flush()

    own = set(citations.keys_of(a.citation))
    cited: dict[str, AuthorityCitation] = {}
    treated = set(reviewed)
    for seq, (locator, page, text, which) in enumerate(rows):
        terms = index_terms(text)
        db.add(AuthorityPassage(authority_id=a.id, page_number=page, locator=locator[:60], text=text, seq=seq, terms=" ".join(terms),
                                term_count=len(terms), provision_id=provisions[which].id if which is not None else None))
        for c in citations.find(text):
            key = citations.key(c.normal)
            if key not in own and key not in cited:
                cited[key] = AuthorityCitation(authority_id=a.id, cited_key=key, citation=c.normal, locator=locator[:60])
        if a.authority_type == "judgment":
            for c, treatment, quote in citations.suggest_treatments(text):
                key = citations.key(c.normal)
                if key not in own and (key, treatment, quote) not in treated:
                    treated.add((key, treatment, quote))
                    db.add(AuthorityTreatment(authority_id=a.id, cited_key=key, citation=c.normal, treatment=treatment, quote=quote,
                                              locator=locator[:60]))
    db.add_all(cited.values())
    index_names(db, a)
    a.index_version = INDEX_VERSION
    return len(rows)


def refresh(limit: int = 20) -> int:
    """Rebuild entries made by an older version of this code. Returns how many were rebuilt."""
    from .ingestion.authorities import read_pages
    from .ingestion.extract import FileRejected

    db = system_session()
    done = 0
    try:
        for doc_id in db.scalars(select(Document.id).where(Document.status == "ready", Document.index_version < INDEX_VERSION).limit(limit)).all():
            doc = db.get(Document, doc_id, with_for_update=True)
            if doc is None or doc.index_version >= INDEX_VERSION:
                continue
            pages = db.execute(select(DocumentPage.page_number, DocumentPage.text).where(DocumentPage.document_id == doc.id)
                               .order_by(DocumentPage.page_number)).all()
            index_document(db, doc, [(n, t) for n, t in pages])
            db.commit()
            done += 1
    finally:
        db.close()
    db = system_session()
    try:
        for aid in db.scalars(select(LegalAuthority.id).where(LegalAuthority.status == "ready", LegalAuthority.index_version < INDEX_VERSION)
                              .limit(limit)).all():
            a = db.get(LegalAuthority, aid)
            try:
                index_authority(db, a, read_pages(a))
                db.commit()
                done += 1
            except FileRejected as exc:
                db.rollback()
                a.status, a.error = "failed", f"Could not be read again: {exc}"[:1000]
                db.commit()
    finally:
        db.close()
    return done
