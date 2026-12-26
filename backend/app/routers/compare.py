"""Compare two documents in a matter."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..compare import compare, report_markdown
from ..db import get_db
from ..deps import Ctx, get_ctx, load_matter
from ..models import Document, DocumentPage, Draft

router = APIRouter(tags=["compare"])


class CompareIn(BaseModel):
    old_document_id: str
    new_document_id: str
    save_draft: bool = False


def _doc(db: Session, matter_id: str, tenant_id: str, doc_id: str) -> Document:
    d = db.scalar(select(Document).where(Document.id == doc_id, Document.matter_id == matter_id,
                                         Document.tenant_id == tenant_id))
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    if d.status != "ready":
        raise HTTPException(status.HTTP_409_CONFLICT, f"{d.filename} has not finished processing")
    return d


def _pages(db: Session, d: Document) -> list[tuple[int, str]]:
    rows = db.scalars(select(DocumentPage).where(DocumentPage.document_id == d.id).order_by(DocumentPage.page_number))
    return [(p.page_number, p.text) for p in rows]


def _label(d: Document) -> str:
    return f"{d.filename} (version {d.version}, uploaded {d.created_at:%d.%m.%Y})"


@router.post("/matters/{matter_id}/compare")
def compare_documents(matter_id: str, body: CompareIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=body.save_draft)
    if body.old_document_id == body.new_document_id:
        raise HTTPException(422, "Choose two different documents")
    old = _doc(db, m.id, ctx.tenant_id, body.old_document_id)
    new = _doc(db, m.id, ctx.tenant_id, body.new_document_id)
    try:
        cmp = compare(_pages(db, old), _pages(db, new))
    except ValueError as e:
        raise HTTPException(422, str(e))
    ocr = old.low_confidence_pages + new.low_confidence_pages
    ocr_note = (f"{ocr} page(s) were read by OCR with low confidence; some differences may be reading errors, "
                "not real changes.") if ocr else None
    result = {
        "old": {"id": old.id, "filename": old.filename, "version": old.version, "label": _label(old)},
        "new": {"id": new.id, "filename": new.filename, "version": new.version, "label": _label(new)},
        "summary": cmp.summary(), "ocr_note": ocr_note,
        "changes": [c.as_dict() for c in cmp.changes],
    }
    if body.save_draft:
        sources = []
        for d, side in ((old, "old"), (new, "new")):
            pages = sorted({getattr(c, side).page for c in cmp.changes if getattr(c, side)})[:200]
            sources += [{"label": f"{'A' if side == 'old' else 'B'}{i + 1}", "kind": "document", "document_id": d.id,
                         "filename": d.filename, "page_number": p, "text": "", "score": 0} for i, p in enumerate(pages)]
        draft = Draft(tenant_id=ctx.tenant_id, matter_id=m.id, kind="comparison",
                      title=f"Comparison - {old.filename} v{old.version} / {new.filename} v{new.version}"[:300],
                      content=report_markdown(_label(old), _label(new), cmp, ocr_note, (old.filename, new.filename)), sources=sources,
                      created_by=ctx.user_id)
        db.add(draft)
        db.flush()
        result["draft_id"] = draft.id
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="document.compare", resource_type="matter",
                 resource_id=m.id, detail={"old": old.id, "new": new.id, "saved": body.save_draft, **cmp.summary()})
    return result
