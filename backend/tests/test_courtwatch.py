"""Phase 6: orders, directions, the court data source and notifications. All cases and courts are invented."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app import courtwatch
from app.ai.directions import due, rule_directions
from app.ai.provider import set_provider
from app.clock import IST, today

from .test_accounts import _member, _share
from .test_ai_workflows import ScriptedProvider

ORDER = ["IN THE SAMPLE COURT\nCoram: Hon'ble Judge\nOrder dated 5 March 2026\n"
         "1. Heard counsel for the parties.\n2. The defendant shall file the written statement within four weeks from today.\n"
         "3. Rejoinder, if any, be filed within two weeks thereafter.\n4. The defendant is directed to deposit Rs. 50,000 on or before 30 April 2026.\n"
         "5. List for arguments on 14 January 2030."]


@pytest.mark.parametrize("sentence,day,expected", [
    ("shall file a reply within four weeks from today", "2026-03-05", "2026-04-02"),
    ("shall file a reply within 10 (ten) days from the date of this order", "2026-03-05", "2026-03-15"),
    ("shall pay within a period of one month", "2026-01-31", "2026-02-28"),
    ("shall pay within two weeks from receipt of a copy of this order", "2026-03-05", None),
    ("be filed within two weeks thereafter", "2026-03-05", None),
    ("shall pay on or before 30 April 2026", None, "2026-04-30"),
    ("shall file a reply within four weeks from today", None, None),
    ("shall produce the ledger of 1 April 2020", "2026-03-05", None)])
def test_dates_of_directions(sentence, day, expected):
    assert due(sentence, day)[0] == expected


def test_assumed_start_is_stated():
    assert "date of the order was assumed" in due("shall pay within one month", "2026-01-31")[1]
    assert "Enter the date yourself" in due("shall pay within two weeks from receipt of a copy", "2026-03-05")[1]


def test_rule_finds_directions_only():
    found = rule_directions(ORDER[0])
    assert len(found) == 3 and not any("Heard" in s or "List for" in s for s in found)


@pytest.fixture
def case(register, pdf, ingest):
    api = register()
    m = api.post("/api/matters", json={"title": "A v. B", "court": "Sample Court", "case_number": "CS 12/2026"}).json()["id"]
    base = f"/api/matters/{m}"
    d = api.post(f"{base}/documents", files={"file": ("order.pdf", pdf(ORDER))}).json()["id"]
    ingest()
    return api, base, d


def test_order_from_document_with_directions(case):
    api, base, doc = case
    hearing = api.post(f"{base}/tasks", json={"kind": "hearing", "title": "Admission", "due_date": "2026-03-05"}).json()["id"]
    o = api.post(f"{base}/orders/find").json()[0]
    assert (o["order_date"], o["date_confirmed"], o["document_id"], o["hearing_id"], o["origin"]) == ("2026-03-05", False, doc, hearing, "document")
    assert api.post(f"{base}/orders/find").json() == []
    r = api.post(f"{base}/orders/{o['id']}/directions").json()
    assert (r["created"], r["mode"]) == (3, "rule")
    tasks = {t["due_date"]: t for t in api.get(f"{base}/tasks").json() if t["origin"] == "direction"}
    assert set(tasks) == {"2026-04-02", "2026-04-30", None}
    assert all(t["review_status"] == "suggested" and t["order_id"] == o["id"] and t["source_quote"] and t["basis"] for t in tasks.values())
    api.patch(f"{base}/tasks/{tasks['2026-04-02']['id']}", json={"review_status": "approved"})
    assert api.post(f"{base}/orders/{o['id']}/directions").json()["created"] == 0
    assert api.patch(f"{base}/orders/{o['id']}", json={"order_date": "2026-03-06"}).json()["date_confirmed"] is True
    scanned = api.post(f"{base}/hearings/scan").json()
    assert [t["order_id"] for t in scanned] == [o["id"]]
    assert api.delete(f"{base}/orders/{o['id']}").status_code == 204
    left = [t for t in api.get(f"{base}/tasks").json() if t["origin"] == "direction"]
    assert [(t["due_date"], t["order_id"]) for t in left] == [("2026-04-02", None)]


def test_model_directions_are_checked_and_dates_computed_by_code(case):
    api, base, doc = case
    o = api.post(f"{base}/orders", json={"title": "Order", "order_date": "2026-03-05", "document_id": doc}).json()
    set_provider(ScriptedProvider(lambda user: {"directions": [
        {"text": "The defendant must file the written statement by 1 January 2031.", "source_id": "S1", "quote": "The defendant shall file the written statement within four weeks from today"},
        {"text": "The plaintiff must pay costs.", "source_id": "S1", "quote": "the plaintiff shall pay costs of Rs. 1,000"}]}))
    r = api.post(f"{base}/orders/{o['id']}/directions").json()
    assert (r["created"], r["dropped_unverified"], r["mode"]) == (1, 1, "ai")
    t = next(t for t in api.get(f"{base}/tasks").json() if t["origin"] == "direction")
    assert t["due_date"] == "2026-04-02" and "Date not in the quoted text: 01.01.2031" in t["basis"]


class Source:
    name = "Invented Source"
    by_cnr = False

    def __init__(self):
        self.listing, self.error = None, None

    def find(self, court, case_number, cnr):
        assert (court, case_number) == ("Sample Court", "CS 12/2026")
        if self.error:
            raise courtwatch.SourceProblem(self.error)
        return self.listing


@pytest.fixture
def source():
    s = Source()
    courtwatch.set_source(s)
    yield s
    courtwatch.set_source(None)


def _day(n):
    return (today() + timedelta(days=n)).isoformat()


def test_source_changes_are_suggested_and_notified(case, source):
    api, base, _ = case
    now = datetime.now(timezone.utc)
    assert api.post(f"{base}/court-watch/check").status_code == 409  # not switched on
    assert api.put(f"{base}/court-watch", json={"enabled": True}).json()["source"] == "Invented Source"
    api.post(f"{base}/tasks", json={"kind": "hearing", "title": "Arguments", "due_date": _day(20)})

    source.listing = courtwatch.Listing(now, _day(20), "Arguments", "Pending")
    w = api.post(f"{base}/court-watch/check").json()
    assert w["found"] and w["last_error"] is None and w["listing"]["next_date"] == _day(20)
    t = api.get(f"{base}/tasks").json()[0]
    assert (t["source_name"], t["origin"], t["review_status"]) == ("Invented Source", "manual", "approved")
    assert api.get("/api/notifications").json() == []

    source.listing = courtwatch.Listing(now, _day(30), "Evidence", "Pending", [{"date": "2026-12-01", "title": "Interim order"}])
    for _ in range(2):  # the second check finds nothing new
        api.post(f"{base}/court-watch/check")
    new = next(t for t in api.get(f"{base}/tasks").json() if t["origin"] == "court_source")
    assert (new["due_date"], new["review_status"]) == (_day(30), "suggested") and "Invented Source, data of" in new["basis"]
    notes = api.get("/api/notifications").json()
    assert sorted(n["kind"] for n in notes) == ["date_changed", "new_date", "new_order"]
    assert any(_day(20) in n["text"] and "Check which is right" in n["text"] for n in notes)
    assert [(o["title"], o["origin"], o["source_name"]) for o in api.get(f"{base}/orders").json()] == [("Interim order", "court_source", "Invented Source")]
    assert api.post(f"{base}/orders/{api.get(f'{base}/orders').json()[0]['id']}/directions").status_code == 409

    # A rejected suggestion does not come back; a failure is shown, and announced once.
    api.patch(f"{base}/tasks/{new['id']}", json={"review_status": "rejected"})
    api.post("/api/notifications/read")
    source.error = "Invented Source could not be read."
    for _ in range(2):
        w = api.post(f"{base}/court-watch/check").json()
    assert w["last_error"] == source.error and datetime.fromisoformat(w["last_ok_at"]) < datetime.fromisoformat(w["last_tried_at"])
    assert [n["kind"] for n in api.get("/api/notifications", params={"unread": True}).json()] == ["source_failed"]
    source.error = None
    assert api.post(f"{base}/court-watch/check").json()["last_error"] is None
    assert not [t for t in api.get(f"{base}/tasks").json() if t["origin"] == "court_source"]
    source.listing = None
    assert api.post(f"{base}/court-watch/check").json()["found"] is False


def test_worker_checks_when_due_and_only_once(case, source):
    api, base, _ = case
    source.listing = courtwatch.Listing(datetime.now(timezone.utc), _day(5), None, None)
    assert courtwatch.check_due() == 0
    api.put(f"{base}/court-watch", json={"enabled": True})
    assert courtwatch.check_due() == 1 and courtwatch.check_due() == 0
    assert len(api.get("/api/notifications").json()) == 1


def test_who_sees_what(case, client, register, source):
    api, base, _ = case
    mid = base.rsplit("/", 1)[1]
    staff, other = _member(client, api, "staff"), register("b@chambers-b.in", "Chambers B")
    _share(api, mid, "staff@chambers-a.in", "edit")
    assert staff.put(f"{base}/court-watch", json={"enabled": True}).status_code == 403
    api.put(f"{base}/court-watch", json={"enabled": True})
    source.listing = courtwatch.Listing(datetime.now(timezone.utc), _day(5), None, None)
    api.post(f"{base}/court-watch/check")
    assert len(staff.get("/api/notifications").json()) == 1 and other.get("/api/notifications").json() == []
    api.delete(f"{base}/access/{staff.get('/api/auth/me').json()['id']}")
    assert staff.get("/api/notifications").json() == []  # access has ended
    for method, path in (("get", "/orders"), ("post", "/orders/find"), ("get", "/court-watch"), ("post", "/court-watch/check")):
        assert getattr(other, method)(base + path).status_code == 404
    mine = other.post("/api/matters", json={"title": "Theirs"}).json()["id"]
    doc = api.get(f"{base}/documents").json()[0]["id"]
    assert other.post(f"/api/matters/{mine}/orders", json={"title": "x", "document_id": doc}).status_code == 404


def test_file_source(tmp_path):
    path = tmp_path / "cases.json"
    source = courtwatch.FileSource("Provider", path, 36)
    with pytest.raises(courtwatch.SourceProblem, match="could not be read"):
        source.find("Sample Court", "CS 12/2026")

    def write(at, **case):
        path.write_text(json.dumps({"generated_at": at.isoformat(), "cases": [{"court": "SAMPLE COURT", "case_number": "C.S. 12 / 2026", **case}]}), encoding="utf-8")

    write(datetime.now(IST), next_date="2030-02-31")
    assert source.find("Sample Court", "CS 12/2026").next_date is None  # not a real date
    assert source.find("Sample Court", "CS 13/2026") is None
    write(datetime.now(IST) - timedelta(hours=40), next_date="2030-01-14")
    with pytest.raises(courtwatch.SourceProblem, match="too old"):
        source.find("Sample Court", "CS 12/2026")


def test_source_needs_a_terms_review(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("VIDHI_COURT_SOURCE", "file")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="TERMS_REVIEWED_ON"):
            get_settings()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
