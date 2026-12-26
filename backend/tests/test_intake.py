"""Phase 5: clients, parties, enquiries, conflict check, conversion, notes and activity."""

from __future__ import annotations

import pytest

from app.ai.provider import set_provider
from app.conflicts import likeness

from .test_accounts import _member, _share
from .test_ai_workflows import ScriptedProvider

SAID = "Sutlej Knits took 400 bags of yarn on 16 August 2022 and has not paid Rs. 4,00,000. Their manager Mohan Lal admitted it on the phone."
FORM = {"client_name": "Himgiri Yarns Pvt. Ltd.", "client_kind": "organisation", "client_role": "Plaintiff", "phone": "+91 98140 00001",
        "other_parties": [{"name": "Sutlej Knits", "role": "Defendant"}], "description": SAID, "practice_area": "Commercial"}


@pytest.mark.parametrize("a,b,expected", [
    ("M/s. Himgiri Yarns Pvt. Ltd.", "HIMGIRI YARNS PRIVATE LIMITED", "same"), ("Shri Mohan Lal", "Lal Mohan", "same"), ("Himgiri", "Himgiri Yarns", "similar"),
    ("A. Kumar", "Asha Kumar", "similar"), ("Sutlej Knits", "Satluj Knits", None), ("Suresh Gupta", "Suresh Guptha", "similar"),
    ("Asha Rao", "Asha Mehta", None), ("The Company", "Sutlej Company", None)])
def test_names(a, b, expected):
    assert likeness(a, b) == expected == likeness(b, a)


def _intake(api, **form):
    r = api.post("/api/intakes", json={"form": {**FORM, **form}})
    assert r.status_code == 201, r.text
    return r.json()


def test_enquiry_becomes_a_matter(register):
    api = register()
    row = _intake(api)
    url = f"/api/intakes/{row['id']}"
    r = api.post(f"{url}/read").json()
    assert r["mode"] == "rule" and "Only dates and gaps" in r["notice"]
    row = api.get(url).json()
    event = next(x for x in row["items"] if x["kind"] == "event")
    assert event["event_date"] == "2022-08-16" and event["status"] == "suggested"
    assert {"What the client wants to achieve", "The client's address"} <= {x["text"] for x in row["items"] if x["kind"] == "missing"}
    assert "16 August 2022" not in row["report"].split("## What the client said")[0]  # suggestions stay out of the report

    for x in row["items"]:
        api.patch(f"{url}/items/{x['id']}", json={"status": "approved" if x["kind"] == "event" or "wants" in x["text"] else "rejected"})
    api.post(f"{url}/items", json={"kind": "fact", "text": "The manager admitted the debt by telephone."})
    api.post(f"{url}/items", json={"kind": "issue", "text": "Is the claim within time?"})
    assert api.post(f"{url}/convert").status_code == 409
    assert api.post(f"{url}/approve", json={}).json()["status"] == "approved"
    done = api.post(f"{url}/convert").json()
    assert done["status"] == "converted" and api.post(f"{url}/convert").status_code == 409

    m = api.get(f"/api/matters/{done['matter_id']}").json()
    assert m["title"] == "Himgiri Yarns Pvt. Ltd. v. Sutlej Knits" and [(p["name"], bool(p["client_id"])) for p in m["parties"]] == [
        ("Himgiri Yarns Pvt. Ltd.", True), ("Sutlej Knits", False)]
    base = f"/api/matters/{m['id']}"
    assert [(e["event_date"], e["review_status"]) for e in api.get(f"{base}/events").json()] == [("2022-08-16", "approved")]
    assert [(f["text"], f["side"]) for f in api.get(f"{base}/facts").json()] == [("The manager admitted the debt by telephone.", "claimant")]
    assert [t["title"] for t in api.get(f"{base}/tasks").json()] == ["Obtain: What the client wants to achieve"]
    assert [n["text"] for n in api.get(f"{base}/notes").json()] == ["To consider: Is the claim within time?"]
    report = api.get("/api/drafts", params={"matter_id": m["id"]}).json()[0]
    assert report["kind"] == "intake_report" and SAID in report["content"] and report["status"] == "draft"
    client = api.get("/api/clients").json()[0]
    assert [x["id"] for x in api.get(f"/api/clients/{client['id']}").json()["matters"]] == [m["id"]]
    assert [x["id"] for x in api.get("/api/matters", params={"client_id": client["id"]}).json()] == [m["id"]]
    assert [x["id"] for x in api.get("/api/matters", params={"q": "sutlej"}).json()] == [m["id"]]
    assert api.delete(f"/api/clients/{client['id']}").status_code == 409


def test_model_items_need_a_quotation_and_reviews_survive(register):
    api = register()
    url = f"/api/intakes/{_intake(api)['id']}"

    def model(user):
        return {"summary": "The client says it was not paid.", "issues": ["Is the claim within time?"], "missing": ["The goods receipt"],
                "people": [{"text": "Mohan Lal, manager of Sutlej Knits", "quote": "Their manager Mohan Lal"}, {"text": "A director", "quote": "the director of the company said"}],
                "events": [{"text": "Yarn was delivered.", "quote": "took 400 bags of yarn on 16 August 2022", "date_text": "16 August 2022"}],
                "facts": [{"text": "Sutlej Knits committed fraud and owes Rs. 9,00,000.", "quote": "has not paid Rs. 4,00,000"}]}

    set_provider(ScriptedProvider(model))
    r = api.post(f"{url}/read").json()
    assert (r["mode"], r["dropped_unverified"]) == ("ai", 1)
    items = {x["kind"]: x for x in api.get(url).json()["items"] if x["origin"] == "ai"}
    assert items["event"]["event_date"] == "2022-08-16"
    assert any("Figure" in c for c in items["fact"]["checks"]) and any("accusation" in c for c in items["fact"]["checks"])
    api.patch(f"{url}/items/{items['person']['id']}", json={"status": "rejected"})
    before = len(api.get(url).json()["items"])
    api.post(f"{url}/read")
    after = api.get(url).json()["items"]
    assert len(after) == before and sum(x["kind"] == "person" for x in after) == 1


def test_conflict_check_covers_matters_the_user_cannot_open(register, client):
    owner = register()
    c = owner.post("/api/clients", json={"name": "Sutlej Knits", "email": "accounts@sutlej.in"}).json()
    owner.post("/api/matters", json={"title": "Sutlej v. Bank", "parties": [{"name": "Sutlej Knits", "role": "Plaintiff", "client_id": c["id"]}, {"name": "Himgiri Yarns", "role": "Defendant"}]})
    advocate = _member(client, owner, "advocate")
    assert advocate.get("/api/clients").json() == [] and advocate.get(f"/api/clients/{c['id']}").status_code == 404
    url = f"/api/intakes/{_intake(advocate)['id']}"
    found = advocate.get(f"{url}/conflicts").json()["matches"]
    assert [x["adverse"] for x in found] == [True, True, True]
    assert all(x["found"] is None and x["matter_id"] is None for x in found) and "Bank" not in str(found)
    r = advocate.post(f"{url}/approve", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict" and "Bank" not in r.text
    row = advocate.post(f"{url}/approve", json={"conflict_note": "Earlier matter closed; both gave written consent."}).json()
    assert row["status"] == "approved" and "written consent" in row["report"] and "Bank" not in str(row)
    # A changed name needs a new check.
    row = advocate.put(url, json={"form": {**FORM, "client_name": "Someone Else"}}).json()
    assert row["status"] == "open" and row["conflict"] == {}
    assert owner.get(f"{url}/conflicts").json()["matches"][0]["matter_title"] == "Sutlej v. Bank" or owner.get(f"{url}/conflicts").json()["matches"][0]["found"] == "Sutlej Knits"


def test_enquiries_are_private_and_staff_cannot_approve(register, client):
    owner, other = register(), register("b@chambers-b.in", "Chambers B")
    staff, second = _member(client, owner, "staff"), _member(client, owner, "advocate", "v@chambers-a.in")
    row = _intake(staff)
    url = f"/api/intakes/{row['id']}"
    for who in (second, other):
        assert who.get(url).status_code == 404 and who.post(f"{url}/read").status_code == 404 and row["id"] not in str(who.get("/api/intakes").json())
    assert other.post("/api/intakes", json={"form": FORM, "assigned_to": owner.get("/api/auth/me").json()["id"]}).status_code == 404
    staff.post(f"{url}/read")
    x = staff.get(url).json()["items"][0]
    assert staff.patch(f"{url}/items/{x['id']}", json={"status": "approved"}).status_code == 403
    assert staff.post(f"{url}/approve", json={}).status_code == 403
    me = second.get("/api/auth/me").json()["id"]
    assert staff.put(url, json={"form": FORM, "assigned_to": me}).status_code == 200
    assert second.post(f"{url}/approve", json={}).status_code == 200
    m = staff.post(f"{url}/convert").json()["matter_id"]
    assert second.get(f"/api/matters/{m}").json()["lead_id"] == me and staff.get(f"/api/matters/{m}").status_code == 200
    assert other.get(f"/api/matters/{m}").status_code == 404


def test_parties_notes_assignment_and_activity(register, client):
    owner, other = register(), register("b@chambers-b.in", "Chambers B")
    advocate = _member(client, owner, "advocate")
    me = advocate.get("/api/auth/me").json()["id"]
    theirs = other.post("/api/clients", json={"name": "Theirs"}).json()["id"]
    m = owner.post("/api/matters", json={"title": "M", "parties": [{"name": "A"}]}).json()
    base = f"/api/matters/{m['id']}"
    assert owner.patch(base, json={"parties": [{"name": "A", "client_id": theirs}]}).status_code == 404
    assert [p["name"] for p in owner.patch(base, json={"parties": [{"name": "B", "role": "Plaintiff"}, {"name": "A"}]}).json()["parties"]] == ["B", "A"]

    for call in (lambda: owner.patch(base, json={"lead_id": me}), lambda: owner.post(f"{base}/tasks", json={"title": "File reply", "owner_id": me})):
        assert call().status_code == 422  # cannot open the matter yet
    _share(owner, m["id"], "advocate@chambers-a.in", "edit")
    assert owner.patch(base, json={"lead_id": me}).json()["lead_id"] == me
    assert owner.post(f"{base}/tasks", json={"title": "File reply", "owner_id": me}).status_code == 201
    task = advocate.get(f"{base}/tasks").json()[0]
    assert task["owner_id"] == me and task["owner_name"]

    n = owner.post(f"{base}/notes", json={"text": "Called the client."}).json()
    assert n["author_name"] and advocate.patch(f"{base}/notes/{n['id']}", json={"text": "changed"}).status_code == 403
    mine = advocate.post(f"{base}/notes", json={"text": "Mine"}).json()
    assert owner.delete(f"{base}/notes/{mine['id']}").status_code == 204
    log = advocate.get(f"{base}/activity").json()
    assert {"matter.create", "matter.access.grant", "note.create", "task.create", "matter.update"} <= {e["action"] for e in log} and all(e["who"] for e in log)
    for path in ("notes", "activity"):
        assert other.get(f"{base}/{path}").status_code == 404
