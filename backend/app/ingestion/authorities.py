"""Scan and parse an authority uploaded to the shared legal corpus. Runs in the worker, never in a request."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit, metrics
from ..deps import Ctx
from ..models import AuthorityPassage, LegalAuthority, utcnow
from ..storage import get_store
from .extract import PARSER_VERSION, FileRejected
from .isolate import extract
from .scan import ScannerUnavailable, get_scanner

_PARA_SPLIT = re.compile(r"\n\s*\n")
_PARA_NUM = re.compile(r"^\s*(\d{1,4})[.)]\s+")


def build_authority_passages(authority: LegalAuthority, data: bytes) -> list[AuthorityPassage]:
    pages = extract("." + authority.storage_key.rsplit(".", 1)[-1].lower(), data)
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


def ingest_authority(db: Session, ctx: Ctx, authority_id: str) -> dict[str, Any]:
    from ..jobs import TryLater

    a = db.get(LegalAuthority, authority_id)
    if a is None or a.status == "ready":
        return {"status": a.status if a else "deleted"}
    data = get_store().get(a.storage_key)
    scanner = get_scanner()
    if scanner is None:
        a.scan_status = "skipped"
    else:
        try:
            verdict = scanner.scan(data)
        except ScannerUnavailable as exc:
            raise TryLater(f"Waiting for the malware scanner ({exc})") from exc
        a.scan_status = "clean" if verdict.clean else "infected"
        if not verdict.clean:
            a.status, a.error = "quarantined", f"Malware detected ({verdict.signature}). The file was not opened."
            metrics.malware_detections.inc()
            audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="corpus.authority.quarantine",
                         resource_type="legal_authority", resource_id=a.id, detail={"signature": verdict.signature})
            return {"status": a.status}
    try:
        passages = build_authority_passages(a, data)
        if not passages:
            raise FileRejected("No text could be read from this file")
    except Exception as exc:  # noqa: BLE001 - keep the original, show the failure
        db.rollback()
        a.status = "failed"
        a.error = str(exc)[:1000] if isinstance(exc, FileRejected) else f"Could not extract text ({type(exc).__name__})"
        db.commit()
        return {"status": a.status}
    db.execute(delete(AuthorityPassage).where(AuthorityPassage.authority_id == a.id))
    db.add_all(passages)
    a.status, a.error, a.parser_version, a.processed_at = "ready", None, PARSER_VERSION, utcnow()
    # Only a version that can be read replaces the previous one, which stays available for earlier dates.
    a.is_current = db.scalar(select(LegalAuthority.id).where(LegalAuthority.supersedes_id == a.id,
                                                             LegalAuthority.status == "ready")) is None
    if a.supersedes_id and (previous := db.get(LegalAuthority, a.supersedes_id)):
        previous.is_current = False
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="corpus.authority.ready",
                 resource_type="legal_authority", resource_id=a.id, detail={"passages": len(passages)})
    return {"status": a.status, "passages": len(passages)}
