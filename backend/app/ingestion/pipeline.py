"""Document processing pipeline.

upload -> immutable raw storage -> validation -> text extraction/OCR -> classification ->
metadata -> page mapping -> canonical DB rows (the lexical index is derived from these).

`process_document` is idempotent: re-running it replaces the derived page rows for the
document and never touches the original bytes. Failures are recorded and retryable.
"""

from __future__ import annotations

import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import delete, select, update

from ..config import get_settings
from ..db import session_factory
from ..models import AuthorityPassage, Document, DocumentPage, LegalAuthority, utcnow
from ..storage import get_store
from .classify import classify
from .extract import PARSER_VERSION, extract

log = logging.getLogger("vidhi.ingestion")

_executor: ThreadPoolExecutor | None = None
_lock = threading.Lock()


def _ext(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower()


def _claim(db, document_id: str) -> bool:
    """Atomically move queued -> processing so concurrent workers never process one document twice."""
    res = db.execute(
        update(Document)
        .where(Document.id == document_id, Document.status == "queued")
        .values(status="processing", attempts=Document.attempts + 1, error=None, claimed_at=utcnow())
    )
    db.commit()
    return res.rowcount == 1


def process_document(document_id: str) -> None:
    db = session_factory()()
    try:
        if not _claim(db, document_id):
            return  # already processed, being processed elsewhere, or failed permanently
        doc = db.get(Document, document_id)
        assert doc is not None
        try:
            data = get_store().get(doc.storage_key)
            pages = extract(_ext(doc.filename), data)
            db.execute(delete(DocumentPage).where(DocumentPage.document_id == doc.id))
            for p in pages:
                db.add(
                    DocumentPage(
                        tenant_id=doc.tenant_id,
                        matter_id=doc.matter_id,
                        document_id=doc.id,
                        page_number=p.page_number,
                        text=p.text,
                        extraction_method=p.method,
                        confidence=p.confidence,
                        low_confidence=p.low_confidence,
                    )
                )
            full_text = "\n\n".join(p.text for p in pages)
            doc_type, meta = classify(full_text)
            if not doc.doc_type_confirmed:
                doc.doc_type = doc_type
            doc.extracted_metadata = meta
            doc.page_count = len(pages)
            doc.low_confidence_pages = sum(1 for p in pages if p.low_confidence)
            doc.parser_version = PARSER_VERSION
            doc.status = "ready"
            doc.processed_at = utcnow()
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            doc = db.get(Document, document_id)
            assert doc is not None
            doc.status = "failed"
            doc.error = f"{type(exc).__name__}: {exc}"[:2000]
            db.commit()
            log.exception("ingestion failed for document %s (attempt %s)", document_id, doc.attempts)
            if doc.attempts < get_settings().ingestion_max_attempts:
                # Back to the queue; the worker (or an admin retry) picks it up again.
                doc.status = "queued"
                db.commit()
    finally:
        db.close()


def enqueue(document_id: str) -> None:
    """In-process async processing so the upload request returns immediately."""
    if not get_settings().inline_worker:
        return  # an external `python -m app.worker` process will pick it up
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="vidhi-ingest")
    _executor.submit(_run_with_retries, document_id)


def _run_with_retries(document_id: str) -> None:
    for _ in range(get_settings().ingestion_max_attempts):
        process_document(document_id)
        db = session_factory()()
        try:
            doc = db.get(Document, document_id)
            if doc is None or doc.status in ("ready", "failed"):
                return
        finally:
            db.close()


def recover_stale(now=None) -> int:
    """Requeue (or fail, if out of attempts) documents abandoned mid-processing by a crashed worker."""
    from datetime import timedelta

    s = get_settings()
    cutoff = (now or utcnow()) - timedelta(minutes=s.ingestion_stale_minutes)
    db = session_factory()()
    try:
        stale = db.scalars(
            select(Document).where(Document.status == "processing", Document.claimed_at < cutoff)
        ).all()
        for doc in stale:
            # Conditional update: if the worker finished in the meantime, leave it alone.
            outcome = "queued" if doc.attempts < s.ingestion_max_attempts else "failed"
            db.execute(
                update(Document)
                .where(Document.id == doc.id, Document.status == "processing", Document.claimed_at == doc.claimed_at)
                .values(status=outcome, error="Processing was interrupted (worker stopped); " +
                        ("queued for retry" if outcome == "queued" else "no attempts left - retry manually"))
            )
            log.warning("recovered stale document %s -> %s", doc.id, outcome)
        db.commit()
        return len(stale)
    finally:
        db.close()


def drain_queue(limit: int = 50) -> int:
    """Process queued documents synchronously. Used by the worker and by tests."""
    recover_stale()
    db = session_factory()()
    try:
        ids = db.scalars(select(Document.id).where(Document.status == "queued").limit(limit)).all()
    finally:
        db.close()
    for i in ids:
        process_document(i)
    return len(ids)


# --- Public-law corpus -----------------------------------------------------------------

_PARA_SPLIT = re.compile(r"\n\s*\n")
_PARA_NUM = re.compile(r"^\s*(\d{1,4})[.)]\s+")


def build_authority_passages(authority: LegalAuthority, data: bytes) -> list[AuthorityPassage]:
    pages = extract(_ext(authority.storage_key), data)
    out: list[AuthorityPassage] = []
    for p in pages:
        paras = [x.strip() for x in _PARA_SPLIT.split(p.text) if x.strip()] or ([p.text] if p.text else [])
        # Merge very short fragments so passages are retrievable units.
        merged: list[str] = []
        for para in paras:
            if merged and len(merged[-1]) < 300:
                merged[-1] = merged[-1] + "\n" + para
            else:
                merged.append(para)
        for idx, para in enumerate(merged, start=1):
            m = _PARA_NUM.match(para)
            locator = f"p.{p.page_number} ¶{m.group(1)}" if m else f"p.{p.page_number} §{idx}"
            out.append(AuthorityPassage(authority_id=authority.id, page_number=p.page_number, locator=locator, text=para))
    return out
