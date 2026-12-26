"""Malware scanning of uploaded files before any parser touches them.

ClamAV is reached over clamd's TCP INSTREAM protocol, so no client library is needed. If the
scanner is configured but unreachable, scanning fails closed: the document waits in the queue
rather than being parsed unscanned.
"""

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass

from ..config import get_settings

CHUNK = 64 * 1024


class ScannerUnavailable(Exception):
    """The scanner could not give a verdict (down, timed out, file over its size limit)."""


@dataclass
class Verdict:
    clean: bool
    signature: str | None = None


class ClamdScanner:
    name = "clamav"

    def __init__(self, host: str, port: int, timeout: float):
        self.host, self.port, self.timeout = host, port, timeout

    def scan(self, data: bytes) -> Verdict:
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as s:
                s.sendall(b"zINSTREAM\0")
                for i in range(0, len(data), CHUNK):
                    chunk = data[i : i + CHUNK]
                    s.sendall(struct.pack("!L", len(chunk)) + chunk)
                s.sendall(struct.pack("!L", 0))
                reply = b""
                while not reply.endswith(b"\0"):
                    part = s.recv(4096)
                    if not part:
                        break
                    reply += part
        except OSError as e:
            raise ScannerUnavailable(f"clamd unreachable: {type(e).__name__}") from e
        text = reply.rstrip(b"\0").decode("utf-8", "replace").strip()
        if text.endswith("OK"):
            return Verdict(True)
        if text.endswith("FOUND"):
            sig = text.removeprefix("stream:").strip().removesuffix("FOUND").strip()
            return Verdict(False, sig[:200] or "unknown")
        # e.g. "INSTREAM size limit exceeded. ERROR": no verdict, so do not treat the file as clean.
        raise ScannerUnavailable(f"clamd gave no verdict: {text[:200]}")


def warn_if_unscanned(log) -> None:
    s = get_settings()
    if s.env == "prod" and s.malware_scanner in ("", "none"):
        log.warning("VIDHI_MALWARE_SCANNER is 'none' in production: uploads are parsed without a malware scan")


def get_scanner() -> ClamdScanner | None:
    s = get_settings()
    if s.malware_scanner == "clamav":
        return ClamdScanner(s.clamav_host, s.clamav_port, s.clamav_timeout_seconds)
    if s.malware_scanner not in ("", "none"):
        raise RuntimeError(f"Unknown VIDHI_MALWARE_SCANNER {s.malware_scanner!r}")
    return None
