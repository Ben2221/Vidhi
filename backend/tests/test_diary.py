"""Court diary: deadline arithmetic, next dates from orders, hearing outcomes, the board and the calendar feed."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.diary import add_months, compute, scan_hearings, to_ics

ORDER = [
    "IN THE HIGH COURT OF DELHI AT NEW DELHI\nCS (COMM) 123/2023\nORDER\n10.01.2024\n"
    "Present: Counsel for the plaintiff. The plaint dated 01.03.2023 is on record.\n"
    "Reply to the application be filed within four weeks. List for final arguments on 15.03.2030.",
    "Earlier order: adjourned to 02.02.2020.",
]


# --- arithmetic -------------------------------------------------------------------------


def test_month_arithmetic_clamps_to_month_end():
    assert add_months(date(2023, 11, 30), 3) == date(2024, 2, 29)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2024, 12, 15), 2) == date(2025, 2, 15)


def test_limitation_appeal_excludes_start_day_and_copy_time():
    c = compute("appeal_high_court", date(2024, 1, 1))
    assert c.due_date == date(2024, 3, 31)
    c = compute("appeal_high_court", date(2024, 1, 1), excluded_days=10)
    assert c.due_date == date(2024, 4, 10)
    assert any("s. 12(2)" in line for line in c.lines)


def test_excluded_days_ignored_outside_limitation_act():
    c = compute("written_statement", date(2024, 1, 1), excluded_days=10)
    assert c.due_date == date(2024, 1, 31)
    assert c.outer_date == date(2024, 3, 31)  # 90 days from service
    assert any("not prescribed by the Limitation Act" in w for w in c.warnings)


def test_commercial_written_statement_outer_limit_is_120_days():
    c = compute("written_statement_commercial", date(2024, 1, 1))
    assert (c.outer_date - date(2024, 1, 1)).days == 120


def test_arbitration_and_cheque_periods():
    c = compute("arbitration_s34", date(2023, 11, 30))
    assert c.due_date == date(2024, 2, 29) and c.outer_date == date(2024, 3, 30)
    c = compute("cheque_complaint", date(2024, 1, 1))
    assert c.due_date == date(2024, 2, 17)


def test_weekend_and_holidays():
    c = compute("appeal_other_court", date(2024, 1, 7))  # due Tue 6 Feb
    assert c.reopens_on is None and not any("Saturday" in w or "is closed" in w for w in c.warnings)
    c = compute("appeal_other_court", date(2024, 1, 4))  # due Sat 3 Feb: open unless listed
    assert c.reopens_on is None and any("Saturday" in w for w in c.warnings)
    c = compute("appeal_other_court", date(2024, 1, 5))  # due Sun 4 Feb: s. 4 moves filing to Monday
    assert c.due_date == date(2024, 2, 4) and c.reopens_on == date(2024, 2, 5)
    assert any("No court holidays are on file" in w for w in c.warnings)

    holidays = {date(2024, 2, 5): "Holiday A", date(2024, 2, 6): "Holiday B"}
    closed = lambda d: holidays.get(d) or ("Sunday" if d.weekday() == 6 else None)  # noqa: E731
    c = compute("appeal_other_court", date(2024, 1, 5), closed=closed, holidays_known=True)
    assert c.reopens_on == date(2024, 2, 7)
    assert "Holiday" not in " ".join(c.warnings) and not any("No court holidays" in w for w in c.warnings)

    # Section 4 does not help periods outside the Limitation Act.
    c = compute("written_statement", date(2024, 1, 5), closed=closed, holidays_known=True)  # due Sun 4 Feb
    assert c.reopens_on is None and any("does not extend" in w for w in c.warnings)


def test_unknown_rule_rejected():
    with pytest.raises(KeyError):
        compute("no_such_rule", date(2024, 1, 1))


# --- scanning orders --------------------------------------------------------------------


def test_scan_finds_only_dates_fixed_for_hearing():
    hits = scan_hearings(ORDER[0])
    assert [(h.date_iso, h.purpose) for h in hits] == [("2030-03-15", "final arguments")]
    assert "List for final arguments" in hits[0].quote
    many = scan_hearings("Renotify on 3rd April, 2030. Next date of hearing: 12/05/2030. "
                         "Stand over to May 20, 2030. The agreement was enlisted on 03.03.2023.")
    assert [h.date_iso for h in many] == ["2030-04-03", "2030-05-12", "2030-05-20"]


def test_ics_is_well_formed():
    out = to_ics([{"uid": "abc", "date": "2030-03-15", "summary": "Hearing: final, arguments; x",
                   "description": "line1\nline2 " + "y" * 200}])
    assert out.startswith("BEGIN:VCALENDAR\r\n") and out.endswith("END:VCALENDAR\r\n")
    assert "DTSTART;VALUE=DATE:20300315" in out and "DTEND;VALUE=DATE:20300316" in out
    assert "SUMMARY:Hearing: final\\, arguments\\; x" in out and "line1\\nline2" in out
    assert all(len(line.encode()) <= 75 for line in out.split("\r\n"))


# --- API --------------------------------------------------------------------------------


def _matter(api, pdf, ingest, pages=ORDER, title="Acme v. Zenith"):
    m = api.post("/api/matters", json={"title": title, "case_number": "CS (COMM) 123/2023", "court": "Delhi High Court"}).json()
    api.post(f"/api/matters/{m['id']}/documents", files={"file": ("order.pdf", pdf(pages), "application/pdf")})
    ingest()
    return m


def test_scan_suggests_hearing_with_source_then_approval(register, pdf, ingest):
    api = register()
    m = _matter(api, pdf, ingest)
    found = api.post(f"/api/matters/{m['id']}/hearings/scan?on=2024-06-01").json()
    assert len(found) == 1  # the 2020 date is in the past and skipped
    h = found[0]
    assert h["due_date"] == "2030-03-15" and h["review_status"] == "suggested" and h["origin"] == "order_scan"
    assert h["page_number"] == 1 and h["document_id"] and "final arguments" in h["source_quote"]
    assert h["title"] == "Final arguments"
    # Scanning again does not duplicate.
    assert api.post(f"/api/matters/{m['id']}/hearings/scan?on=2024-06-01").json() == []
    past = api.post(f"/api/matters/{m['id']}/hearings/scan?on=2024-06-01&include_past=true").json()
    assert [p["due_date"] for p in past] == ["2020-02-02"]

    # Suggested items sit in "to review" and stay out of the calendar until approved.
    b = api.get("/api/board?on=2030-03-10").json()
    assert {x["id"] for x in b["to_review"]} == {h["id"], past[0]["id"]} and not b["upcoming"]
    assert "2030" not in api.get("/api/calendar.ics?days=730").text.split("BEGIN:VEVENT")[0]
    r = api.patch(f"/api/matters/{m['id']}/tasks/{past[0]['id']}", json={"review_status": "rejected"})
    assert r.status_code == 200
    assert all(t["id"] != past[0]["id"] for t in api.get(f"/api/matters/{m['id']}/tasks").json())
    api.patch(f"/api/matters/{m['id']}/tasks/{h['id']}", json={"review_status": "approved"})
    b = api.get("/api/board?on=2030-03-10").json()
    assert [x["id"] for x in b["upcoming"]] == [h["id"]] and not b["to_review"]
    assert b["upcoming"][0]["matter_title"] == "Acme v. Zenith"


def test_outcome_closes_hearing_adds_chronology_and_next_date(register, pdf, ingest):
    api = register()
    m = _matter(api, pdf, ingest)
    h = api.post(f"/api/matters/{m['id']}/tasks", json={"kind": "hearing", "title": "Admission", "due_date": "2024-03-15"}).json()
    task = api.post(f"/api/matters/{m['id']}/tasks", json={"title": "File reply", "due_date": "2024-03-01"}).json()

    b = api.get("/api/board?on=2024-03-20").json()
    assert [x["id"] for x in b["awaiting_outcome"]] == [h["id"]]
    assert [x["id"] for x in b["overdue"]] == [task["id"]]

    assert api.post(f"/api/matters/{m['id']}/tasks/{task['id']}/outcome", json={"outcome": "x"}).status_code == 422
    bad = api.post(f"/api/matters/{m['id']}/tasks/{h['id']}/outcome", json={"outcome": "x", "next_date": "2024-03-01"})
    assert bad.status_code == 422
    out = api.post(f"/api/matters/{m['id']}/tasks/{h['id']}/outcome",
                   json={"outcome": "Notice issued. Reply in four weeks.", "next_date": "2024-04-22", "next_purpose": "Completion of pleadings"}).json()
    assert out[0]["status"] == "done" and out[0]["completed_at"] and out[0]["outcome"].startswith("Notice issued")
    assert out[1]["due_date"] == "2024-04-22" and out[1]["title"] == "Completion of pleadings" and out[1]["review_status"] == "approved"

    events = api.get(f"/api/matters/{m['id']}/events").json()
    ev = next(e for e in events if e["event_date"] == "2024-03-15" and e["origin"] == "manual")
    assert ev["review_status"] == "approved" and "Notice issued" in ev["description"] and "2024-04-22" in ev["description"]

    b = api.get("/api/board?on=2024-03-20&days=60").json()
    assert not b["awaiting_outcome"] and [x["id"] for x in b["upcoming"]] == [out[1]["id"]]


def test_deadline_preview_and_create(register, pdf, ingest):
    api = register()
    m = _matter(api, pdf, ingest)
    rules = api.get("/api/limitation-rules").json()
    assert "appeal_high_court" in {r["key"] for r in rules["rules"]} and rules["disclaimer"]

    prev = api.post(f"/api/matters/{m['id']}/deadlines", json={"rule": "appeal_high_court", "trigger_date": "2024-01-01"}).json()
    assert prev["due_date"] == "2024-03-31" and "task" not in prev
    assert api.get(f"/api/matters/{m['id']}/tasks").json() == []

    made = api.post(f"/api/matters/{m['id']}/deadlines",
                    json={"rule": "appeal_high_court", "trigger_date": "2024-01-01", "excluded_days": 5, "create": True}).json()
    t = made["task"]
    assert t["kind"] == "deadline" and t["due_date"] == "2024-04-05" and t["origin"] == "calculator"
    assert "Art. 116(a)" in t["basis"] and "Check the period" in t["basis"]

    assert api.post(f"/api/matters/{m['id']}/deadlines", json={"rule": "nope", "trigger_date": "2024-01-01"}).status_code == 422
    assert api.post(f"/api/matters/{m['id']}/deadlines", json={"rule": "review", "trigger_date": "01/01/2024"}).status_code == 422
    assert api.post(f"/api/matters/{m['id']}/tasks", json={"title": "x", "due_date": "31-12-2024"}).status_code == 422


def test_board_and_calendar_respect_matter_access(register, pdf, ingest, client):
    owner = register()
    mine = _matter(owner, pdf, ingest, title="Shared matter")
    private = owner.post("/api/matters", json={"title": "Private matter"}).json()
    owner.post(f"/api/matters/{mine['id']}/tasks", json={"kind": "hearing", "title": "Arguments", "due_date": "2030-01-10"})
    owner.post(f"/api/matters/{private['id']}/tasks", json={"kind": "hearing", "title": "Secret", "due_date": "2030-01-10"})

    owner.post("/api/team/members", json={"email": "junior@chambers-a.in", "name": "Junior", "role": "advocate", "password": "junior-pass-123"})
    from tests.conftest import Api
    tok = client.post("/api/auth/login", json={"email": "junior@chambers-a.in", "password": "junior-pass-123"}).json()["access_token"]
    junior = Api(client, tok)
    assert junior.get("/api/board?on=2030-01-05").json()["upcoming"] == []
    owner.post(f"/api/matters/{mine['id']}/access", json={"email": "junior@chambers-a.in", "permission": "view"})
    titles = [x["title"] for x in junior.get("/api/board?on=2030-01-05").json()["upcoming"]]
    assert titles == ["Arguments"]

    soon = (date.today() + timedelta(days=10)).isoformat()
    owner.post(f"/api/matters/{mine['id']}/tasks", json={"kind": "deadline", "title": "File appeal", "due_date": soon})
    owner.post(f"/api/matters/{private['id']}/tasks", json={"kind": "task", "title": "Private work", "due_date": soon})
    ics = junior.get("/api/calendar.ics?days=30")
    assert ics.headers["content-type"].startswith("text/calendar")
    assert "Deadline: File appeal | Shared matter" in ics.text and "CS (COMM) 123/2023" in ics.text
    assert "Arguments" not in ics.text  # outside the 30-day window
    assert "Private work" not in ics.text and "Private work" in owner.get("/api/calendar.ics?days=30").text
    # Viewers cannot diary anything.
    assert junior.post(f"/api/matters/{mine['id']}/hearings/scan").status_code == 403

    other = register("owner@chambers-b.in", "Chambers B")
    assert other.get("/api/board?on=2030-01-05").json()["upcoming"] == []


def test_board_due_today_group(register):
    api = register()
    m = api.post("/api/matters", json={"title": "Today matter"}).json()
    t = api.post(f"/api/matters/{m['id']}/tasks", json={"kind": "hearing", "title": "Arguments", "due_date": "2030-01-10"}).json()
    b = api.get("/api/board?on=2030-01-10").json()
    assert b["today"] == "2030-01-10" and [x["id"] for x in b["due_today"]] == [t["id"]]


def test_court_holidays_drive_calculator_and_board(register, client):
    owner = register()
    m = owner.post("/api/matters", json={"title": "Holiday matter", "court": "Delhi High Court"}).json()
    other = owner.post("/api/matters", json={"title": "Other court", "court": "Bombay High Court"}).json()

    r = owner.post("/api/court-holidays/import", json={"csv": "date,description,court\n"
                                                              "05.02.2024,Founders Day,Delhi High Court\n"
                                                              "2024-02-06,Bar holiday\n"
                                                              "2024-02-06,Bar holiday\n"
                                                              "31.02.2024,Bad date\n"
                                                              "2024-03-01,\n"})
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 2 and r.json()["skipped_duplicates"] == 1 and len(r.json()["errors"]) == 2
    assert [h["holiday_date"] for h in owner.get("/api/court-holidays?year=2024").json()] == ["2024-02-05", "2024-02-06"]

    res = owner.post(f"/api/matters/{m['id']}/deadlines", json={"rule": "appeal_other_court", "trigger_date": "2024-01-05"}).json()
    assert res["due_date"] == "2024-02-04" and res["reopens_on"] == "2024-02-07"
    res2 = owner.post(f"/api/matters/{other['id']}/deadlines", json={"rule": "appeal_other_court", "trigger_date": "2024-01-05"}).json()
    assert res2["reopens_on"] == "2024-02-05"  # Founders Day is a Delhi High Court holiday only

    owner.post(f"/api/matters/{m['id']}/tasks", json={"kind": "hearing", "title": "Arguments", "due_date": "2024-02-05"})
    up = owner.get("/api/board?on=2024-02-01").json()["upcoming"]
    assert up[0]["closed_note"] == "Founders Day"

    owner.post("/api/team/members", json={"email": "staff@chambers-a.in", "name": "Staff", "role": "staff", "password": "staff-password-1"})
    from tests.conftest import Api
    staff = Api(client, client.post("/api/auth/login", json={"email": "staff@chambers-a.in", "password": "staff-password-1"}).json()["access_token"])
    assert staff.post("/api/court-holidays", json={"holiday_date": "2024-04-01", "description": "x"}).status_code == 403
    assert len(staff.get("/api/court-holidays").json()) == 2
    hid = owner.get("/api/court-holidays").json()[0]["id"]
    assert owner.post("/api/court-holidays", json={"holiday_date": "2024-02-05", "description": "dup", "court": "Delhi High Court"}).status_code == 409
    owner.delete(f"/api/court-holidays/{hid}")
    assert len(owner.get("/api/court-holidays").json()) == 1
    assert register("owner@chambers-b.in", "Chambers B").get("/api/court-holidays").json() == []


def test_calendar_subscription_feed(register, client):
    owner = register()
    m = owner.post("/api/matters", json={"title": "Sharma v. Secret Client", "case_number": "CS 9/2026"}).json()
    soon = (date.today() + timedelta(days=5)).isoformat()
    owner.post(f"/api/matters/{m['id']}/tasks", json={"kind": "hearing", "title": "Cross-examination of Mr Sharma",
                                                       "due_date": soon, "notes": "private note"})
    assert owner.get("/api/calendar/feed").json()["active"] is False

    url = owner.post("/api/calendar/feed", json={}).json()["url"]
    path = url[url.index("/api/"):]
    r = client.get(path)  # no Authorization header: calendar apps cannot send one
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar")
    assert "Hearing: CS 9/2026" in r.text
    assert "Sharma" not in r.text and "private note" not in r.text  # minimal by default

    full = owner.post("/api/calendar/feed", json={"detail": "full"}).json()["url"]
    assert client.get(path).status_code == 404  # issuing a new link revokes the old one
    fpath = full[full.index("/api/"):]
    assert "Cross-examination of Mr Sharma" in client.get(fpath).text

    assert client.get("/api/calendar/feed/not-a-real-token.ics").status_code == 404
    owner.post("/api/auth/password", json={"current_password": "correct-horse-1", "new_password": "new-horse-battery-2"})
    assert client.get(fpath).status_code == 404  # password change revokes feeds
