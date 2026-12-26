"""Rules shared by every endpoint that hands out files."""

from __future__ import annotations

import re
from urllib.parse import quote

from .config import get_settings
from .models import Document

_UNSAFE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')


def safe_filename(name: str, fallback: str = "download", limit: int = 120) -> str:
    """Drop characters no file system accepts; keep every script (Hindi, Tamil, ...) intact.

    The limit applies to the part before the extension, so "….pdf" stays a PDF.
    """
    # Lone surrogates cannot be encoded as UTF-8.
    name = _UNSAFE.sub("_", name.encode("utf-8", "ignore").decode("utf-8")).strip(" .")
    stem, dot, ext = name.rpartition(".")
    if dot and stem and len(ext) <= 5:
        return f"{stem[:limit].rstrip()}.{ext}"
    return name[:limit].strip() or fallback


def content_disposition(filename: str, *, inline: bool = False) -> str:
    """RFC 6266 header. Headers are Latin-1 only, so other scripts travel in `filename*` (RFC 5987)."""
    name = safe_filename(filename)
    ascii_name = re.sub(r"[^\x20-\x7e]", "_", name)
    kind = "inline" if inline else "attachment"
    header = f'{kind}; filename="{ascii_name}"'
    return header if ascii_name == name else f"{header}; filename*=UTF-8''{quote(name, safe='')}"


def withheld_reason(doc: Document) -> str | None:
    """Why the original may not leave the system ("quarantined" or "not_scanned"), or None if it may."""
    if doc.scan_status == "infected":
        return "quarantined"
    if doc.scan_status == "pending" and get_settings().malware_scanner not in ("", "none"):
        return "not_scanned"
    return None
