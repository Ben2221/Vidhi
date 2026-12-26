"""Which documents in a matter have been replaced by a newer upload of the same file.

A document is an older version when a later upload has the same filename and mostly the same words.
The word check matters: chambers upload many different files called "scan.pdf" or "order.pdf", and
those must never hide each other. When in doubt both are kept as separate documents.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Document, DocumentPage

SAME_DOCUMENT = 0.5  # share of distinct words in common
MIN_WORDS = 5


def _words(db: Session, document_id: str) -> set[str]:
    from .retrieval import tokenize

    texts = db.scalars(select(DocumentPage.text).where(DocumentPage.document_id == document_id))
    return {w for t in texts for w in tokenize(t)}


def superseded(db: Session, tenant_id: str, matter_id: str) -> dict[str, Document]:
    """{document id: document} for every processed document that a newer processed version replaces."""
    groups: dict[str, list[Document]] = defaultdict(list)
    for d in db.scalars(select(Document).where(Document.tenant_id == tenant_id, Document.matter_id == matter_id,
                                               Document.status == "ready")):
        groups[d.filename].append(d)
    out: dict[str, Document] = {}
    for docs in groups.values():
        if len(docs) < 2:
            continue
        docs.sort(key=lambda d: d.version)
        words = {d.id: _words(db, d.id) for d in docs}
        for i, old in enumerate(docs[:-1]):
            a = words[old.id]
            for new in docs[i + 1 :]:
                b = words[new.id]
                if len(a) >= MIN_WORDS and len(b) >= MIN_WORDS and len(a & b) / len(a | b) >= SAME_DOCUMENT:
                    out[old.id] = old
                    break
    return out


def label(d: Document) -> str:
    return f"{d.filename} (version {d.version})"


def exclusion_notice(old: dict[str, Document]) -> str | None:
    if not old:
        return None
    return "Older versions were not used: " + ", ".join(sorted(label(d) for d in old.values())) + "."
