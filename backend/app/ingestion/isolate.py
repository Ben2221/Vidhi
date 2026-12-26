"""Run the parser with limits, in its own process unless VIDHI_PARSER_ISOLATION=false."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from ..config import get_settings
from . import extract as parser

_PACKAGE_ROOT = str(Path(__file__).resolve().parents[2])
# Only what Python and Tesseract need to start. Database, storage and AI credentials are not passed on.
_ENV = {"PATH", "HOME", "LANG", "TMPDIR", "TEMP", "TMP", "TESSDATA_PREFIX", "LD_LIBRARY_PATH", "SYSTEMROOT", "WINDIR",
        "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PYTHONDONTWRITEBYTECODE"}


def _child_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV or k.upper().startswith("LC_")}
    env["PYTHONPATH"] = os.pathsep.join(p for p in (_PACKAGE_ROOT, env.get("PYTHONPATH")) if p)
    return env


def extract(ext: str, data: bytes) -> list[parser.ExtractedPage]:
    s = get_settings()
    if not s.parser_isolation:
        return parser.extract(ext, data, max_pages=s.max_document_pages, ocr_languages=s.ocr_languages)
    cmd = [sys.executable, "-m", "app.ingestion.child", ext, str(s.max_document_pages), s.ocr_languages, str(s.parser_memory_mb)]
    try:
        proc = subprocess.run(cmd, input=data, capture_output=True, timeout=s.parser_timeout_seconds,  # noqa: S603 - fixed command
                              env=_child_env())
    except subprocess.TimeoutExpired as exc:
        raise parser.FileRejected("The file took too long to read. Split it into smaller files.") from exc
    try:
        out = json.loads(proc.stdout)
    except ValueError as exc:
        # Killed (out of memory) or crashed. Retried, because another process may have caused it.
        raise RuntimeError(f"The parser stopped unexpectedly (exit code {proc.returncode})") from exc
    if "rejected" in out:
        raise parser.FileRejected(out["rejected"])
    if "error" in out:
        raise RuntimeError(out["error"])
    return [parser.ExtractedPage(**p) for p in out["pages"]]
