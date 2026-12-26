"""Clients, new enquiries, the conflict check, and turning an approved enquiry into a matter."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from .. import audit, conflicts, job_handlers, jobs
from ..ai.intake import item, report
from ..ai.validation import statement_checks
from ..db import get_db
from ..deps import Ctx, accessible_matter_ids, get_ctx, require_approver
from ..job_handlers import load_intake
from ..models import Client, Draft, Fact, Intake, Matter, MatterAccess, MatterEvent, MatterNote, Membership, Party, Task
from ..schemas import ClientIn, ClientOut, IntakeApprove, IntakeIn, IntakeItemIn, IntakeItemPatch, IntakeOut, JobOut
from ..templates import side_of

router = APIRouter(tags=["intake"])


def _audit(db: Session, ctx: Ctx, action: str, kind: str, row_id: str, **detail) -> None:
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=action, resource_type=kind, resource_id=row_id, detail=detail)


# --- clients -------------------------------------------------------------------------------------------------------------


def _client(db: Session, ctx: Ctx, client_id: str) -> Client:
    c = db.scalar(conflicts.visible_clients(db, ctx).where(Client.id == client_id))
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Client not found")
    return c


def _may_write(ctx: Ctx) -> None:
    if ctx.role == "reviewer":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Reviewers cannot change clients or enquiries")


@router.get("/clients", response_model=list[ClientOut])
def list_clients(q: str | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = conflicts.visible_clients(db, ctx)
    if q:
        stmt = stmt.where(Client.name.ilike(f"%{q}%"))
    return db.scalars(stmt.order_by(Client.name).limit(500)).all()


@router.post("/clients", response_model=ClientOut, status_code=201)
def add_client(body: ClientIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    _may_write(ctx)
    c = Client(tenant_id=ctx.tenant_id, created_by=ctx.user_id, **body.model_dump())
    db.add(c)
    db.flush()
    _audit(db, ctx, "client.create", "client", c.id)
    return c


@router.get("/clients/{client_id}")
def get_client(client_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    c = _client(db, ctx, client_id)
    stmt = select(Matter).where(Matter.tenant_id == ctx.tenant_id, Matter.id.in_(select(Party.matter_id).where(Party.client_id == c.id)))
    ids = accessible_matter_ids(db, ctx)
    if ids is not None:
        stmt = stmt.where(Matter.id.in_(ids))
    return {**ClientOut.model_validate(c).model_dump(mode="json"),
            "matters": [{"id": m.id, "title": m.title, "status": m.status} for m in db.scalars(stmt.order_by(Matter.updated_at.desc()))]}


@router.put("/clients/{client_id}", response_model=ClientOut)
def change_client(client_id: str, body: ClientIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    _may_write(ctx)
    c = _client(db, ctx, client_id)
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    _audit(db, ctx, "client.update", "client", c.id)
    return c


@router.delete("/clients/{client_id}", status_code=204)
def delete_client(client_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    require_approver(ctx, "delete a client")
    c = _client(db, ctx, client_id)
    if db.scalar(select(Party.id).where(Party.client_id == c.id).limit(1)):
        raise HTTPException(status.HTTP_409_CONFLICT, "This client is a party in a matter. Remove the link in the matter first.")
    db.delete(c)
    _audit(db, ctx, "client.delete", "client", client_id)


# --- enquiries -------------------------------------------------------------------------------------------------------------


def _out(row: Intake) -> dict:
    return {**IntakeOut.model_validate(row).model_dump(mode="json"), "report": report(row)}


def _check_links(db: Session, ctx: Ctx, body: IntakeIn) -> None:
    if body.client_id:
        _client(db, ctx, body.client_id)
    if body.assigned_to and not db.scalar(select(Membership.id).where(Membership.user_id == body.assigned_to, Membership.tenant_id == ctx.tenant_id,
                                                                      Membership.status == "active")):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That person is not an active member of your firm")


@router.get("/intakes", response_model=list[IntakeOut])
def list_intakes(status_: str | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = select(Intake).where(Intake.tenant_id == ctx.tenant_id)
    if not ctx.is_tenant_admin:
        stmt = stmt.where(or_(Intake.created_by == ctx.user_id, Intake.assigned_to == ctx.user_id))
    if status_:
        stmt = stmt.where(Intake.status == status_)
    return db.scalars(stmt.order_by(Intake.updated_at.desc()).limit(300)).all()


@router.post("/intakes", status_code=201)
def add_intake(body: IntakeIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    _may_write(ctx)
    _check_links(db, ctx, body)
    row = Intake(tenant_id=ctx.tenant_id, created_by=ctx.user_id, form=body.form.model_dump(), client_id=body.client_id, assigned_to=body.assigned_to,
                 items=[], conflict={})
    db.add(row)
    db.flush()
    _audit(db, ctx, "intake.create", "intake", row.id)
    return _out(row)


@router.get("/intakes/{intake_id}")
def get_intake(intake_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return _out(load_intake(db, ctx, intake_id))


def _reopen(row: Intake) -> None:
    """An approval covers the text and names as they were."""
    row.status, row.conflict, row.reviewed_by = "open", {}, None


@router.put("/intakes/{intake_id}")
def change_intake(intake_id: str, body: IntakeIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    _may_write(ctx)
    row = load_intake(db, ctx, intake_id, write=True)
    _check_links(db, ctx, body)
    form = body.form.model_dump()
    if form != row.form or body.client_id != row.client_id:
        _reopen(row)
    row.form, row.client_id, row.assigned_to = form, body.client_id, body.assigned_to
    _audit(db, ctx, "intake.update", "intake", row.id)
    return _out(row)


@router.delete("/intakes/{intake_id}", status_code=204)
def delete_intake(intake_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    row = load_intake(db, ctx, intake_id)
    if row.created_by != ctx.user_id or row.status != "open":
        require_approver(ctx, "delete this enquiry")
    db.delete(row)
    _audit(db, ctx, "intake.delete", "intake", intake_id)


@router.post("/intakes/{intake_id}/read")
def read_statement(intake_id: str, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    _may_write(ctx)
    row = load_intake(db, ctx, intake_id, write=True)
    if not background:
        return job_handlers.intake(db, ctx, None, {"intake_id": row.id})
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, "intake", {"intake_id": row.id}))


@router.post("/intakes/{intake_id}/items", status_code=201)
def add_item(intake_id: str, body: IntakeItemIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    _may_write(ctx)
    row = load_intake(db, ctx, intake_id, write=True)
    db.refresh(row, with_for_update=True)
    row.items = [*row.items, item(body.kind, body.text, "manual", date_text=body.text if body.kind == "event" else None,
                                  status="approved" if ctx.can_approve else "suggested")]
    _audit(db, ctx, "intake.item.create", "intake", row.id)
    return _out(row)


@router.patch("/intakes/{intake_id}/items/{item_id}")
def change_item(intake_id: str, item_id: str, body: IntakeItemPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    _may_write(ctx)
    row = load_intake(db, ctx, intake_id, write=True)
    db.refresh(row, with_for_update=True)
    x = next((x for x in row.items if x["id"] == item_id), None)
    if x is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if body.status and body.status != x["status"]:
        require_approver(ctx, "approve or reject this")
    if body.text and body.text != x["text"]:
        x["text"], x["checks"] = body.text, statement_checks(body.text, [x["quote"]]) if x["quote"] else []
        x["status"] = "approved" if ctx.can_approve else "suggested"
    if body.status:
        x["status"] = body.status
    flag_modified(row, "items")
    _audit(db, ctx, "intake.item.update", "intake", row.id, status=x["status"])
    return _out(row)


def _matches(db: Session, ctx: Ctx, row: Intake) -> list[dict]:
    form = row.form
    return conflicts.check(db, ctx, form["client_name"], [p["name"] for p in form.get("other_parties", [])], form.get("email"), form.get("phone"))


@router.get("/intakes/{intake_id}/conflicts")
def conflict_check(intake_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    row = load_intake(db, ctx, intake_id)
    found = _matches(db, ctx, row)
    _audit(db, ctx, "intake.conflict_check", "intake", row.id, matches=len(found), adverse=sum(x["adverse"] for x in found))
    return {"matches": found, "limits": "Compares spellings in the firm's own clients and matters. It does not know about group companies, directors, relatives "
                                        "or names written in another script. An empty result does not clear a conflict."}


@router.post("/intakes/{intake_id}/approve")
def approve(intake_id: str, body: IntakeApprove, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """The conflict check always runs again here, on the names as they now stand."""
    require_approver(ctx, "approve an enquiry")
    row = load_intake(db, ctx, intake_id, write=True)
    if not row.form.get("other_parties") and not body.conflict_note:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "conflict", "message": "No other party is named, so there is nothing to check for a conflict. Add the name, or explain in the conflict note."})
    found = _matches(db, ctx, row)
    if any(x["adverse"] for x in found) and not body.conflict_note:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "conflict", "message": "The firm may act, or may have acted, for the other side. Write a conflict note that says why the firm can take this matter.",
                                                       "matches": found})
    row.status, row.reviewed_by = "approved", ctx.user_id
    # Titles of matters are not stored: others who read the enquiry may not open those matters.
    row.conflict = {"checked_at": datetime.now(timezone.utc).isoformat(), "by": ctx.user_id, "note": body.conflict_note,
                    "matches": [{k: x[k] for k in ("name", "match", "adverse", "relation")} for x in found]}
    _audit(db, ctx, "intake.approve", "intake", row.id, matches=len(found), adverse=sum(x["adverse"] for x in found))
    return _out(row)


@router.post("/intakes/{intake_id}/decline")
def decline(intake_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    require_approver(ctx, "decline an enquiry")
    row = load_intake(db, ctx, intake_id, write=True)
    row.status, row.reviewed_by = "declined", ctx.user_id
    _audit(db, ctx, "intake.decline", "intake", row.id)
    return _out(row)


@router.post("/intakes/{intake_id}/convert", status_code=201)
def convert(intake_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Create the client, the matter and everything approved in the enquiry, in one step."""
    _may_write(ctx)
    row = load_intake(db, ctx, intake_id, write=True)
    db.refresh(row, with_for_update=True)
    if row.status != "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, "Approve the enquiry first" if row.status == "open" else "This enquiry is closed")
    form, tid = row.form, ctx.tenant_id
    if row.client_id is None:
        c = Client(tenant_id=tid, created_by=ctx.user_id, name=form["client_name"], kind=form["client_kind"],
                   **{k: form.get(k) for k in ("email", "phone", "address")})
        db.add(c)
        db.flush()
        row.client_id = c.id
    others = form.get("other_parties", [])
    title = form.get("title") or (f"{form['client_name']} v. {others[0]['name']}" if others else form["client_name"])
    lead = row.assigned_to or ctx.user_id
    m = Matter(tenant_id=tid, created_by=ctx.user_id, lead_id=lead, title=title[:300], court=form.get("court"), practice_area=form.get("practice_area"),
               description=row.summary, tags=[])
    m.parties = [Party(tenant_id=tid, seq=0, name=form["client_name"], role=form.get("client_role") or "", client_id=row.client_id),
                 *(Party(tenant_id=tid, seq=i, name=p["name"], role=p.get("role") or "", client_id=p.get("client_id")) for i, p in enumerate(others, 1))]
    db.add(m)
    db.flush()
    for user_id in {ctx.user_id, lead, row.created_by}:
        db.add(MatterAccess(tenant_id=tid, matter_id=m.id, user_id=user_id, permission="owner" if user_id in (ctx.user_id, lead) else "edit", granted_by=ctx.user_id))
    side = side_of(form.get("client_role"))
    done = {"origin": "manual", "review_status": "approved", "reviewed_by": row.reviewed_by}
    for x in (x for x in row.items if x["status"] == "approved"):
        common = {"tenant_id": tid, "matter_id": m.id}
        if x["kind"] == "event":
            db.add(MatterEvent(**common, **done, event_date=x["event_date"], date_text=(x["date_text"] or "Date not known")[:120] if x["event_date"] else "Date not known",
                               description=x["text"], source_quote=x["quote"]))
        elif x["kind"] == "fact":
            db.add(Fact(**common, **done, text=x["text"], kind="allegation", side=side if side != "other" else "unknown", source_quote=x["quote"], checks=x["checks"]))
        elif x["kind"] == "missing":
            db.add(Task(**common, title=f"Obtain: {x['text']}"[:300], created_by=ctx.user_id, owner_id=lead))
        elif x["kind"] == "issue":
            db.add(MatterNote(**common, author_id=ctx.user_id, text=f"To consider: {x['text']}"))
    db.add(Draft(tenant_id=tid, matter_id=m.id, kind="intake_report", title=f"Intake report - {title}"[:300], content=report(row), sources=[],
                 ai_execution_id=row.ai_execution_id, created_by=ctx.user_id))
    row.status, row.matter_id = "converted", m.id
    db.info["matter_id"] = m.id
    _audit(db, ctx, "intake.convert", "intake", row.id, matter_id=m.id)
    return _out(row)
