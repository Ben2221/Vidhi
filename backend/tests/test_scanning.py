"""Malware scanning before parsing, quarantine, fail-closed scanner outages, and retry backoff."""

from __future__ import annotations

import socket
import struct
import threading
from datetime import timedelta

import pytest

from app import config, metrics
from app.ingestion import pipeline
from app.ingestion.scan import ClamdScanner, ScannerUnavailable
from app.models import utcnow


class FakeClamd:
    """Speaks clamd's INSTREAM protocol. Flags anything containing EICAR; can be told to error."""

    def __init__(self, reply_override: bytes | None = None):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        self.received: list[bytes] = []
        self.reply_override = reply_override
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                cmd = b""
                while not cmd.endswith(b"\0"):
                    cmd += conn.recv(1)
                assert cmd == b"zINSTREAM\0"
                data = b""
                while True:
                    (n,) = struct.unpack("!L", self._read(conn, 4))
                    if n == 0:
                        break
                    data += self._read(conn, n)
                self.received.append(data)
                if self.reply_override:
                    conn.sendall(self.reply_override)
                elif b"EICAR" in data:
                    conn.sendall(b"stream: Eicar-Test-Signature FOUND\0")
                else:
                    conn.sendall(b"stream: OK\0")

    @staticmethod
    def _read(conn, n):
        buf = b""
        while len(buf) < n:
            part = conn.recv(n - len(buf))
            if not part:
                raise ConnectionError
            buf += part
        return buf

    def close(self):
        self._stop = True
        self.sock.close()


def _use_clamav(monkeypatch, port: int):
    monkeypatch.setenv("VIDHI_MALWARE_SCANNER", "clamav")
    monkeypatch.setenv("VIDHI_CLAMAV_HOST", "127.0.0.1")
    monkeypatch.setenv("VIDHI_CLAMAV_PORT", str(port))
    monkeypatch.setenv("VIDHI_CLAMAV_TIMEOUT_SECONDS", "2")
    config.get_settings.cache_clear()


@pytest.fixture
def clamd(monkeypatch):
    server = FakeClamd()
    _use_clamav(monkeypatch, server.port)
    yield server
    server.close()


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _upload(api, pdf_bytes, name="plaint.pdf"):
    m = api.post("/api/matters", json={"title": "Scan matter"}).json()
    d = api.post(f"/api/matters/{m['id']}/documents", files={"file": (name, pdf_bytes, "application/pdf")}).json()
    return m, d


def test_clamd_client_streams_in_chunks(clamd):
    big = b"x" * (200 * 1024)
    assert ClamdScanner("127.0.0.1", clamd.port, 2).scan(big).clean
    assert clamd.received[-1] == big
    v = ClamdScanner("127.0.0.1", clamd.port, 2).scan(b"...EICAR...")
    assert not v.clean and v.signature == "Eicar-Test-Signature"


def test_clean_file_is_scanned_then_parsed(register, pdf, clamd):
    api = register()
    m, d = _upload(api, pdf(["The plaint was filed on 01.02.2024."]))
    pipeline.drain_queue()
    doc = api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()
    assert doc["status"] == "ready" and doc["scan_status"] == "clean"
    assert len(clamd.received) == 1
    assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}/original").status_code == 200


def test_infected_file_is_quarantined_and_never_opened(register, pdf, clamd, monkeypatch):
    opened = []
    monkeypatch.setattr(pipeline, "extract", lambda *a: opened.append(a) or [])
    api = register()
    m, d = _upload(api, pdf(["Looks like a plaint."]) + b"\n%EICAR-TEST-STRING\n")
    pipeline.drain_queue()
    doc = api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()
    assert doc["status"] == "quarantined" and doc["scan_status"] == "infected"
    assert doc["scan_detail"] == "Eicar-Test-Signature" and "Malware detected" in doc["error"]
    assert opened == []  # the parser never saw the file
    assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}/pages").json() == []
    assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}/original").status_code == 403
    assert api.post(f"/api/matters/{m['id']}/documents/{d['id']}/retry").status_code == 409
    assert metrics.malware_detections._v[()] == 1
    stats = api.get("/api/admin/stats").json()
    assert stats["documents_quarantined"] == 1 and stats["documents_failed"] == 0
    events = api.get("/api/admin/audit?action=document.quarantine").json()
    assert events and events[0]["resource_id"] == d["id"]


def test_scanner_outage_fails_closed_without_using_attempts(register, pdf, monkeypatch):
    _use_clamav(monkeypatch, _free_port())  # nothing listening
    api = register()
    m, d = _upload(api, pdf(["The plaint was filed on 01.02.2024."]))
    now = utcnow()
    pipeline.drain_queue(now=now)
    doc = api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()
    assert doc["status"] == "queued" and doc["attempts"] == 0 and doc["scan_status"] == "pending"
    assert "Waiting for the malware scanner" in doc["error"]
    assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}/pages").json() == []
    assert api.get(f"/api/matters/{m['id']}/documents/{d['id']}/original").status_code == 409
    assert metrics.scanner_errors._v[()] == 1

    server = FakeClamd()
    try:
        _use_clamav(monkeypatch, server.port)
        assert pipeline.drain_queue(now=now + timedelta(seconds=5)) == 0  # still waiting out the pause
        assert pipeline.drain_queue(now=now + timedelta(seconds=31)) == 1
        doc = api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()
        assert doc["status"] == "ready" and doc["scan_status"] == "clean" and doc["attempts"] == 1
    finally:
        server.close()


def test_no_verdict_is_not_clean(monkeypatch):
    server = FakeClamd(reply_override=b"INSTREAM size limit exceeded. ERROR\0")
    try:
        with pytest.raises(ScannerUnavailable):
            ClamdScanner("127.0.0.1", server.port, 2).scan(b"data")
    finally:
        server.close()


def test_failed_ingestion_backs_off_then_gives_up(register, pdf, monkeypatch):
    def boom(*_):
        raise ValueError("parser crashed")

    monkeypatch.setattr(pipeline, "extract", boom)
    api = register()
    m, d = _upload(api, pdf(["text"]))
    t0 = utcnow()
    pipeline.drain_queue(now=t0)
    doc = api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()
    assert doc["status"] == "queued" and doc["attempts"] == 1 and doc["scan_status"] == "skipped"
    assert pipeline.drain_queue(now=t0 + timedelta(seconds=10)) == 0  # 30 s pause after attempt 1
    assert pipeline.drain_queue(now=t0 + timedelta(seconds=31)) == 1
    assert pipeline.drain_queue(now=t0 + timedelta(seconds=31 + 50)) == 0  # 60 s pause after attempt 2
    assert pipeline.drain_queue(now=t0 + timedelta(seconds=31 + 61)) == 1
    doc = api.get(f"/api/matters/{m['id']}/documents/{d['id']}").json()
    assert doc["status"] == "failed" and doc["attempts"] == 3 and doc["next_attempt_at"] is None
    # A manual retry clears the pause and starts again.
    r = api.post(f"/api/matters/{m['id']}/documents/{d['id']}/retry").json()
    assert r["status"] == "queued" and r["attempts"] == 0 and r["next_attempt_at"] is None


def test_backoff_doubles():
    assert [pipeline.backoff(n).total_seconds() for n in (1, 2, 3, 4)] == [30, 60, 120, 240]
