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

from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select, update

from .. import audit, metrics
from ..config import get_settings
from ..db import session_factory
from ..models import AuthorityPassage, Document, DocumentPage, LegalAuthority, utcnow
from ..storage import get_store
from .classify import classify
from .extract import PARSER_VERSION, FileRejected
from .isolate import extract
from .scan import ScannerUnavailable, get_scanner

log = logging.getLogger("vidhi.ingestion")

_executor: ThreadPoolExecutor | None = None
_lock = threading.Lock()


def _ext(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower()


def _due(now: datetime):
    return or_(Document.next_attempt_at.is_(None), Document.next_attempt_at <= now)


def _claim(db, document_id: str, now: datetime | None = None) -> bool:
    """Atomically move queued -> processing so concurrent workers never process one document twice."""
    now = now or utcnow()
    res = db.execute(
        update(Document)
        .where(Document.id == document_id, Document.status == "queued", _due(now))
        .values(status="processing", attempts=Document.attempts + 1, error=None, claimed_at=now, next_attempt_at=None)
    )
    db.commit()
    return res.rowcount == 1


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=get_settings().ingestion_retry_base_seconds * 2 ** max(0, attempts - 1))


def _scan(db, doc: Document, data: bytes, now: datetime) -> bool:
    """Return True if the document may be parsed. Quarantines infected files."""
    if doc.scan_status in ("clean", "skipped"):
        return True
    scanner = get_scanner()
    if scanner is None:
        doc.scan_status, doc.scanned_at = "skipped", now
        return True
    verdict = scanner.scan(data)  # ScannerUnavailable propagates: the caller requeues without parsing
    doc.scanned_at = now
    if verdict.clean:
        doc.scan_status = "clean"
        return True
    doc.scan_status, doc.scan_detail = "infected", verdict.signature
    doc.status, doc.error = "quarantined", f"Malware detected ({verdict.signature}). The file was not opened."
    db.execute(delete(DocumentPage).where(DocumentPage.document_id == doc.id))
    metrics.malware_detections.inc()
    audit.record(db, tenant_id=doc.tenant_id, actor_id=None, action="document.quarantine", resource_type="document",
                 resource_id=doc.id, detail={"matter_id": doc.matter_id, "signature": verdict.signature})
    log.warning("quarantined document %s: %s", doc.id, verdict.signature)
    return False


def process_document(document_id: str, now: datetime | None = None) -> None:
    now = now or utcnow()
    db = session_factory()()
    try:
        if not _claim(db, document_id, now):
            return  # already processed, being processed elsewhere, waiting for backoff, or failed permanently
        doc = db.get(Document, document_id)
        assert doc is not None
        try:
            data = get_store().get(doc.storage_key)
            ok = _scan(db, doc, data, now)
            db.commit()  # keep the verdict even if parsing fails below, so retries do not rescan
            if not ok:
                return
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
        except ScannerUnavailable as exc:
            # Not the document's fault: wait for the scanner without using up an attempt.
            db.rollback()
            doc = db.get(Document, document_id)
            doc.status, doc.attempts = "queued", max(0, doc.attempts - 1)
            doc.error = f"Waiting for the malware scanner ({exc})"[:2000]
            doc.next_attempt_at = now + timedelta(seconds=get_settings().ingestion_retry_base_seconds)
            metrics.scanner_errors.inc()
            db.commit()
            log.error("malware scanner unavailable for document %s: %s", document_id, exc)
        except FileRejected as exc:
            # The file itself is the problem, so trying again cannot help.
            db.rollback()
            doc = db.get(Document, document_id)
            doc.status, doc.error = "failed", str(exc)[:2000]
            db.commit()
            log.warning("document %s rejected by the parser: %s", document_id, exc)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            doc = db.get(Document, document_id)
            assert doc is not None
            doc.status = "failed"
            doc.error = f"{type(exc).__name__}: {exc}"[:2000]
            db.commit()
            log.exception("ingestion failed for document %s (attempt %s)", document_id, doc.attempts)
            if doc.attempts < get_settings().ingestion_max_attempts:
                # Back to the queue after a growing pause; the worker (or an admin retry) picks it up again.
                doc.status = "queued"
                doc.next_attempt_at = now + backoff(doc.attempts)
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
    """Inline (development) mode: wait out the backoff in this thread. Production uses the worker."""
    import time

    for _ in range(get_settings().ingestion_max_attempts + 5):
        process_document(document_id)
        db = session_factory()()
        try:
            doc = db.get(Document, document_id)
            if doc is None or doc.status != "queued":
                return
            wait = doc.next_attempt_at
        finally:
            db.close()
        if wait is not None:
            wait = wait if wait.tzinfo else wait.replace(tzinfo=utcnow().tzinfo)
            time.sleep(min(600.0, max(0.0, (wait - utcnow()).total_seconds())))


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


def drain_queue(limit: int = 50, now: datetime | None = None) -> int:
    """Process queued documents that are due. Used by the worker and by tests."""
    now = now or utcnow()
    recover_stale(now)
    db = session_factory()()
    try:
        ids = db.scalars(select(Document.id).where(Document.status == "queued", _due(now))
                         .order_by(Document.created_at).limit(limit)).all()
    finally:
        db.close()
    for i in ids:
        process_document(i, now)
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
