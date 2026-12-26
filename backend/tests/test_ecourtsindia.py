"""The eCourtsIndia source. No test calls the service: answers are invented in the form its documentation gives."""

from __future__ import annotations

import socket
import ssl
import http.server
import threading
from datetime import datetime, timedelta, timezone

import pytest

from app import courtwatch, ecourtsindia
from app.clock import today
from app.config import get_settings
from app.courtwatch import SourceProblem
from app.ecourtsindia import EcourtsIndiaSource

CNR = "ZZZZ010001232026"


def _z(at):
    return at.isoformat().replace("+00:00", "Z")


class Service:
    def __init__(self, **case):
        self.calls, self.status, self.refresh = [], {}, "COMPLETED"
        self.modified = datetime.now(timezone.utc) - timedelta(days=90)
        self.case = {"cnr": CNR, "caseStatus": "PENDING", "purpose": "Arguments", "nextHearingDate": (today() + timedelta(days=9)).isoformat(),
                     "interimOrders": [{"orderDate": "2026-12-01", "description": "COPY OF ORDER", "orderUrl": f"order-{i}.pdf"} for i in (1, 2)],
                     "judgmentOrders": [], **case}

    def __call__(self, method, path, key, body=None):
        self.calls.append((method, path, body))
        assert key == "secret-key"
        for part, status in self.status.items():
            if part in path:
                return status, {"error": {"code": "X", "message": "secret detail"}}
        if path.endswith("/refresh"):
            return 202, {"data": {"cnr": CNR, "status": "QUEUED"}}
        if path.endswith("status"):
            done = _z(datetime.now(timezone.utc)) if self.refresh == "COMPLETED" else None
            return 200, {"data": {"results": [{"cnr": CNR, "status": self.refresh, "completedAt": done}]}}
        return 200, {"data": {"courtCaseData": self.case, "entityInfo": {"cnr": CNR, "dateModified": _z(self.modified)},
                              "descriptions": {"enumLookup": {"caseStatus": {"PENDING": "Pending"}}}}, "meta": {"request_id": "r"}}


def _source(service):
    return EcourtsIndiaSource("secret-key", send=service, pause=0)


def test_reads_a_case_and_sends_only_the_cnr():
    service = Service()
    got = _source(service).find("Sample Court", "CS 12/2026", CNR)
    assert (got.next_date, got.purpose, got.status, got.warning) == (service.case["nextHearingDate"], "Arguments", "Pending", None)
    assert got.orders == [{"date": "2026-12-01", "title": "COPY OF ORDER"}] * 2
    assert datetime.now(timezone.utc) - got.as_of < timedelta(minutes=1)  # the time of the fresh copy
    assert service.calls == [("POST", f"/case/{CNR}/refresh", None), ("POST", "/case/bulk-refresh-status", {"cnrs": [CNR]}), ("GET", f"/case/{CNR}", None)]


def test_old_copy_is_reported_as_old():
    service = Service()
    service.refresh = "PENDING"
    got = _source(service).find(None, None, CNR)
    assert got.as_of == service.modified and "is old" in got.warning
    assert len(service.calls) == 7  # it stops waiting


def test_decided_case_has_no_next_date():
    assert _source(Service(nextHearingDate="2018-07-07", decisionDate="2018-07-07")).find(None, None, CNR).next_date is None


@pytest.mark.parametrize("status,message", [({"refresh": 401}, "did not accept the API key"), ({"refresh": 402}, "credit"), ({"refresh": 403}, "not active"),
                                            ({f"/case/{CNR}": 429}, "error \\(429\\)"), ({f"/case/{CNR}": 500}, "error \\(500\\)")])
def test_problems_are_named_without_details_of_the_service(status, message):
    service = Service()
    service.status = status
    with pytest.raises(SourceProblem, match=message) as e:
        _source(service).find(None, None, CNR)
    assert "secret" not in str(e.value)


def test_unknown_and_unusable_answers():
    service = Service()
    service.status = {f"/case/{CNR}": 404}
    assert _source(service).find(None, None, CNR) is None
    for wrong in ({"cnr": "ZZZZ010009992026"}, {"interimOrders": "none"}):
        with pytest.raises(SourceProblem, match="could not be understood"):
            _source(Service(**wrong)).find(None, None, CNR)

    def unreachable(*args):
        raise TimeoutError

    with pytest.raises(SourceProblem, match="could not be reached"):
        _source(unreachable).find(None, None, CNR)


def test_key_is_not_sent_on_to_another_address(monkeypatch):
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers["Authorization"]))
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(ecourtsindia, "BASE", f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(SourceProblem, match="302"):
            EcourtsIndiaSource("k").check_key()
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [("/causelist/available-dates?state=DL", "Bearer k")]


def test_in_a_matter(register):
    api, service = register(), Service()
    many = [{"orderDate": f"2026-11-{d:02}", "description": "COPY OF ORDER"} for d in range(1, 6)]
    courtwatch.set_source(_source(service))
    try:
        assert api.post("/api/matters", json={"title": "A v. B", "cnr": "12345"}).status_code == 422
        m = api.post("/api/matters", json={"title": "A v. B"}).json()["id"]
        w = api.put(f"/api/matters/{m}/court-watch", json={"enabled": True}).json()
        assert (w["ready"], w["by_cnr"]) == (False, True)
        assert "Enter the CNR" in api.post(f"/api/matters/{m}/court-watch/check").json()["last_error"]
        assert service.calls == []
        assert api.patch(f"/api/matters/{m}", json={"cnr": "zzzz01-000123-2026 "}).json()["cnr"] == CNR
        assert [x["id"] for x in api.get("/api/matters", params={"q": "zzzz01"}).json()] == [m]

        for _ in range(2):  # both orders of the same day are kept, once
            w = api.post(f"/api/matters/{m}/court-watch/check").json()
        assert w["ready"] and w["found"] and w["last_error"] is None
        assert len(api.get(f"/api/matters/{m}/orders").json()) == 2
        t = api.get(f"/api/matters/{m}/tasks").json()[0]
        assert (t["due_date"], t["review_status"], t["source_name"]) == (service.case["nextHearingDate"], "suggested", "eCourtsIndia (private service)")

        api.post("/api/notifications/read")
        service.case["interimOrders"] = many
        service.refresh = "PENDING"
        for _ in range(2):
            w = api.post(f"/api/matters/{m}/court-watch/check").json()
        assert w["found"] and "is old" in w["last_error"]
        assert sorted(n["kind"] for n in api.get("/api/notifications", params={"unread": True}).json()) == ["new_order", "source_failed"]  # not one for each

        api.patch(f"/api/matters/{m}", json={"cnr": "ZZZZ010009992026"})
        w = api.get(f"/api/matters/{m}/court-watch").json()
        assert w["enabled"] and w["found"] is None and w["listing"] == {} and w["last_error"] is None
        assert api.patch(f"/api/matters/{m}", json={"cnr": ""}).json()["cnr"] is None
    finally:
        courtwatch.set_source(None)


def test_settings(monkeypatch, capsys):
    def load(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        return get_settings()

    try:
        with pytest.raises(RuntimeError, match="ECOURTSINDIA_API_KEY"):
            load(VIDHI_COURT_SOURCE="ecourtsindia", VIDHI_COURT_SOURCE_TERMS_REVIEWED_ON="2026-12-26")
        s = load(VIDHI_ECOURTSINDIA_API_KEY=" secret-key ")
        assert (s.ecourtsindia_api_key, s.court_source_interval_hours) == ("secret-key", 24) and "secret-key" not in repr(s)
        assert isinstance(courtwatch.get_source(), EcourtsIndiaSource)
        monkeypatch.setattr("sys.argv", ["x"])
        monkeypatch.setattr(EcourtsIndiaSource, "check_key", lambda self: None)
        assert ecourtsindia.main() == 0 and "Key accepted" in capsys.readouterr().out
        assert load(VIDHI_COURT_SOURCE="off").court_source_interval_hours == 6
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_a_dead_ipv6_address_does_not_delay_a_call(monkeypatch):
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]
    tcp = (socket.SOCK_STREAM, 6, "")
    monkeypatch.setattr(ecourtsindia.socket, "getaddrinfo", lambda *a, **k: [
        (socket.AF_INET6, *tcp, ("100::1", port, 0, 0)), (socket.AF_INET, *tcp, ("127.0.0.1", port))])
    with server, ecourtsindia._connect(("example.invalid", port), 30) as sock:
        assert sock.family == socket.AF_INET and sock.gettimeout() == 30


def test_the_service_must_show_a_valid_certificate():
    context = ecourtsindia._Connection("example.invalid")._context
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
