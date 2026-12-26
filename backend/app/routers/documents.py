from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..config import get_settings
from ..db import get_db
from ..deps import Ctx, get_ctx, load_matter, refuse_if_held
from ..downloads import content_disposition, withheld_reason
from ..ingestion.extract import FileRejected, validate_file
from ..ingestion.pipeline import enqueue
from ..models import Document, DocumentPage
from ..retention import delete_files
from ..schemas import DocumentOut, DocumentPatch, PageOut
from ..storage import get_store, sha256_hex, tenant_key

router = APIRouter(prefix="/matters/{matter_id}/documents", tags=["documents"])


def _load_doc(db: Session, ctx: Ctx, matter_id: str, document_id: str, write: bool = False) -> Document:
    m = load_matter(db, ctx, matter_id, write=write)
    d = db.scalar(select(Document).where(Document.id == document_id, Document.matter_id == m.id, Document.tenant_id == ctx.tenant_id))
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return d


@router.post("", response_model=DocumentOut, status_code=201)
def upload(matter_id: str, response: Response, file: UploadFile = File(...),
                 ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    s = get_settings()
    data = file.file.read(s.max_upload_mb * 1024 * 1024 + 1)
    filename = (file.filename or "upload").replace("\\", "/").rsplit("/", 1)[-1][:400]
    try:
        ext, content_type = validate_file(filename, data, s.max_upload_mb * 1024 * 1024)
    except FileRejected as exc:
        audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.upload", resource_type="matter",
                     resource_id=m.id, outcome="rejected", detail={"reason": str(exc)})
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    digest = sha256_hex(data)
    existing = db.scalar(select(Document).where(Document.matter_id == m.id, Document.sha256 == digest))
    if existing is not None:
        response.status_code = status.HTTP_200_OK  # idempotent: same bytes already in this matter
        return existing
    key = tenant_key(ctx.tenant_id, digest, ext)
    get_store().put(key, data)
    same_name = db.scalar(select(func.max(Document.version)).where(Document.matter_id == m.id, Document.filename == filename))
    doc = Document(tenant_id=ctx.tenant_id, matter_id=m.id, filename=filename, content_type=content_type, size_bytes=len(data),
                   sha256=digest, storage_key=key, uploaded_by=ctx.user_id, version=(same_name or 0) + 1)
    db.add(doc)
    db.flush()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.upload", resource_type="document",
                 resource_id=doc.id, detail={"matter_id": m.id, "sha256": digest, "size": len(data)})
    enqueue(doc.id)
    return doc


@router.get("", response_model=list[DocumentOut])
def list_documents(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    return db.scalars(select(Document).where(Document.matter_id == m.id, Document.tenant_id == ctx.tenant_id)
                      .order_by(Document.created_at.desc())).all()


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(matter_id: str, document_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return _load_doc(db, ctx, matter_id, document_id)


@router.patch("/{document_id}", response_model=DocumentOut)
def update_document(matter_id: str, document_id: str, body: DocumentPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = _load_doc(db, ctx, matter_id, document_id, write=True)
    if body.doc_type is not None:
        d.doc_type, d.doc_type_confirmed = body.doc_type, True
    if body.extracted_metadata is not None:
        d.extracted_metadata = {**body.extracted_metadata, "reviewed_by": ctx.user_id}
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.metadata.update", resource_type="document", resource_id=d.id)
    return d


@router.get("/{document_id}/pages", response_model=list[PageOut])
def get_pages(matter_id: str, document_id: str, page: int | None = Query(default=None, ge=1),
              ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = _load_doc(db, ctx, matter_id, document_id)
    stmt = select(DocumentPage).where(DocumentPage.document_id == d.id, DocumentPage.tenant_id == ctx.tenant_id)
    if page:
        stmt = stmt.where(DocumentPage.page_number == page)
    pages = db.scalars(stmt.order_by(DocumentPage.page_number)).all()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.view", resource_type="document", resource_id=d.id)
    return pages


@router.get("/{document_id}/original")
def download_original(matter_id: str, document_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = _load_doc(db, ctx, matter_id, document_id)
    withheld = withheld_reason(d)
    if withheld == "quarantined":
        audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.download", resource_type="document",
                     resource_id=d.id, outcome="denied", detail={"reason": "quarantined"})
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This file was quarantined by the malware scanner and cannot be downloaded")
    if withheld == "not_scanned":
        raise HTTPException(status.HTTP_409_CONFLICT, "This file has not been scanned for malware yet")
    data = get_store().get(d.storage_key)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.download", resource_type="document", resource_id=d.id)
    return Response(content=data, media_type=d.content_type,
                    headers={"Content-Disposition": content_disposition(d.filename, inline=True), "X-Content-SHA256": d.sha256})


@router.post("/{document_id}/retry", response_model=DocumentOut)
def retry(matter_id: str, document_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = _load_doc(db, ctx, matter_id, document_id, write=True)
    if d.status not in ("failed", "queued"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Document is {d.status}")
    d.status, d.attempts, d.next_attempt_at = "queued", 0, None
    db.commit()
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.retry", resource_type="document", resource_id=d.id)
    enqueue(d.id)
    return d


@router.delete("/{document_id}", status_code=204)
def delete_document(matter_id: str, document_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    d = _load_doc(db, ctx, matter_id, document_id, write=True)
    refuse_if_held(load_matter(db, ctx, matter_id))
    key = d.storage_key
    db.delete(d)
    db.commit()
    delete_files(db, {key})
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.delete", resource_type="document", resource_id=document_id)
