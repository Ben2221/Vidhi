"""Matter-scoped AI assistant, chronology and tasks."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, job_handlers, jobs
from ..ai.drafting import list_of_dates
from ..ai.workflows import DISCLAIMER, refresh_conflicts
from ..db import get_db
from ..deps import Ctx, can_open, get_ctx, load_matter, refuse_if_held, require_approver
from ..models import AIExecution, Conversation, Document, Matter, MatterEvent, Task
from ..schemas import (AskIn, CaseReviewIn, ConversationIn, ConversationOut, DraftOut, EventIn, EventOut, EventPatch, FeedbackIn, JobOut, ListOfDatesIn,
                       TaskIn, TaskOut, TaskPatch)

router = APIRouter(tags=["workspace"])


def _run(db: Session, ctx: Ctx, kind: str, handler, matter_id: str, params: dict, response: Response, background: bool, *,
         write: bool = False, once: bool = False):
    """With background=true: reply 202 with a job to follow at /jobs/{id}. Otherwise wait for the result."""
    if not background:
        return handler(db, ctx, matter_id, params)
    m = load_matter(db, ctx, matter_id, write=write)
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, kind, params, m.id, once=once))


# --- assistant -------------------------------------------------------------------------


@router.post("/matters/{matter_id}/ask")
def ask(matter_id: str, body: AskIn, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx),
        db: Session = Depends(get_db)):
    return _run(db, ctx, "ask", job_handlers.ask, matter_id, body.model_dump(), response, background)


@router.get("/matters/{matter_id}/conversations", response_model=list[ConversationOut])
def list_conversations(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """The user's own conversations about a matter."""
    m = load_matter(db, ctx, matter_id)
    return db.scalars(select(Conversation).where(Conversation.tenant_id == ctx.tenant_id, Conversation.matter_id == m.id,
                                                 Conversation.user_id == ctx.user_id).order_by(Conversation.updated_at.desc()).limit(100)).all()


@router.post("/matters/{matter_id}/conversations", response_model=ConversationOut, status_code=201)
def start_conversation(matter_id: str, body: ConversationIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    c = Conversation(tenant_id=ctx.tenant_id, matter_id=m.id, user_id=ctx.user_id, title=body.title)
    db.add(c)
    db.commit()
    return c


@router.get("/matters/{matter_id}/conversations/{conversation_id}")
def get_conversation(matter_id: str, conversation_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    c = job_handlers.load_conversation(db, ctx, m.id, conversation_id)
    turns = db.scalars(select(AIExecution).where(AIExecution.conversation_id == c.id, AIExecution.cleared_at.is_(None)).order_by(AIExecution.created_at)).all()
    return {**ConversationOut.model_validate(c).model_dump(mode="json"), "turns": [
        {"question": t.query, "asked_at": t.created_at, "feedback": t.review_status, "answer": {
            "execution_id": t.id, **t.output, "sources": [], "validation": t.validation, "provider": t.provider,
            "degraded": t.provider == "deterministic", "notice": None, "disclaimer": DISCLAIMER}} for t in turns]}


@router.delete("/matters/{matter_id}/conversations/{conversation_id}", status_code=204)
def delete_conversation(matter_id: str, conversation_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Removes the conversation. The record of each AI run stays, as for any other run."""
    m = load_matter(db, ctx, matter_id)
    c = job_handlers.load_conversation(db, ctx, m.id, conversation_id)
    refuse_if_held(m)
    db.delete(c)
    db.commit()


@router.get("/matters/{matter_id}/ai-executions")
def list_executions(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    rows = db.scalars(select(AIExecution).where(AIExecution.matter_id == m.id, AIExecution.tenant_id == ctx.tenant_id)
                      .order_by(AIExecution.created_at.desc()).limit(100)).all()
    return [{"id": r.id, "workflow": r.workflow, "query": r.query, "provider": r.provider, "model": r.model,
             "status": r.output.get("status"), "validation": r.validation, "review_status": r.review_status,
             "created_at": r.created_at} for r in rows]


@router.post("/ai-executions/{execution_id}/feedback")
def feedback(execution_id: str, body: FeedbackIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    ex = db.scalar(select(AIExecution).where(AIExecution.id == execution_id, AIExecution.tenant_id == ctx.tenant_id))
    if ex is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if ex.matter_id:
        load_matter(db, ctx, ex.matter_id)
    elif ex.user_id != ctx.user_id and not ctx.is_tenant_admin:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    ex.review_status, ex.feedback = body.review_status, body.feedback
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="ai.feedback", resource_type="ai_execution",
                 resource_id=ex.id, detail={"review_status": body.review_status})
    return {"ok": True}


# --- chronology ------------------------------------------------------------------------


@router.get("/matters/{matter_id}/events", response_model=list[EventOut])
def list_events(matter_id: str, include_rejected: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    stmt = select(MatterEvent).where(MatterEvent.matter_id == m.id, MatterEvent.tenant_id == ctx.tenant_id)
    if not include_rejected:
        stmt = stmt.where(MatterEvent.review_status != "rejected")
    events = db.scalars(stmt).all()
    # Dated events in order; undated ones (unknown date) at the end.
    return sorted(events, key=lambda e: (e.event_date is None, e.event_date or "", e.page_number or 0))


@router.post("/matters/{matter_id}/chronology/generate")
def chronology(matter_id: str, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return _run(db, ctx, "chronology", job_handlers.chronology, matter_id, {}, response, background, write=True, once=True)


@router.post("/matters/{matter_id}/events", response_model=EventOut, status_code=201)
def add_event(matter_id: str, body: EventIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    if body.document_id and not db.scalar(select(Document.id).where(Document.id == body.document_id, Document.matter_id == m.id)):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Document is not part of this matter")
    e = MatterEvent(tenant_id=ctx.tenant_id, matter_id=m.id, origin="manual",
                    review_status="approved" if ctx.can_approve else "suggested",
                    reviewed_by=ctx.user_id if ctx.can_approve else None, **body.model_dump())
    db.add(e)
    db.flush()
    refresh_conflicts(db, ctx.tenant_id, m.id)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="event.create", resource_type="event", resource_id=e.id)
    return e


@router.patch("/matters/{matter_id}/events/{event_id}", response_model=EventOut)
def update_event(matter_id: str, event_id: str, body: EventPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    e = db.scalar(select(MatterEvent).where(MatterEvent.id == event_id, MatterEvent.matter_id == m.id))
    if e is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    changes = body.model_dump(exclude_unset=True)
    if "review_status" in changes and changes["review_status"] != e.review_status:
        require_approver(ctx, "approve or reject events")
    for k, v in changes.items():
        setattr(e, k, v)
    if set(changes) - {"review_status"} and "review_status" not in changes:
        # A lawyer's edit counts as review; anyone else's needs one.
        e.review_status = "approved" if ctx.can_approve else "suggested"
    e.reviewed_by = ctx.user_id if ctx.can_approve else None
    db.flush()
    refresh_conflicts(db, ctx.tenant_id, m.id)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="event.update", resource_type="event",
                 resource_id=e.id, detail={"fields": sorted(changes)})
    return e


@router.delete("/matters/{matter_id}/events/{event_id}", status_code=204)
def delete_event(matter_id: str, event_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    e = db.scalar(select(MatterEvent).where(MatterEvent.id == event_id, MatterEvent.matter_id == m.id))
    if e is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    refuse_if_held(m)
    db.delete(e)
    db.flush()
    refresh_conflicts(db, ctx.tenant_id, m.id)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="event.delete", resource_type="event", resource_id=event_id)


# --- drafting ---------------------------------------------------------------------------


@router.post("/matters/{matter_id}/drafts/list-of-dates", response_model=DraftOut, status_code=201)
def make_list_of_dates(matter_id: str, body: ListOfDatesIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    draft = list_of_dates(db, ctx, m, include_unreviewed=body.include_unreviewed)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="draft.list_of_dates", resource_type="draft",
                 resource_id=draft.id, detail={"matter_id": m.id})
    return draft


@router.post("/matters/{matter_id}/case-review")
def run_case_review(matter_id: str, body: CaseReviewIn, response: Response, background: bool = False,
                    ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return _run(db, ctx, "case_review", job_handlers.review, matter_id, body.model_dump(), response, background, write=True)


# --- tasks & hearings ------------------------------------------------------------------


@router.get("/matters/{matter_id}/tasks", response_model=list[TaskOut])
def list_tasks(matter_id: str, include_rejected: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    stmt = select(Task).where(Task.matter_id == m.id, Task.tenant_id == ctx.tenant_id)
    if not include_rejected:
        stmt = stmt.where(Task.review_status != "rejected")
    tasks = db.scalars(stmt).all()
    return sorted(tasks, key=lambda t: (t.status == "done", t.due_date is None, t.due_date or ""))


def _check_owner(db: Session, ctx: Ctx, m: Matter, user_id: str | None) -> None:
    if user_id and not can_open(db, ctx.tenant_id, user_id, m):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That person cannot open this matter. Share it with them first.")


@router.post("/matters/{matter_id}/tasks", response_model=TaskOut, status_code=201)
def add_task(matter_id: str, body: TaskIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    _check_owner(db, ctx, m, body.owner_id)
    t = Task(tenant_id=ctx.tenant_id, matter_id=m.id, created_by=ctx.user_id, **body.model_dump())
    db.add(t)
    db.flush()  # assigns the id for the audit record
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="task.create", resource_type="task", resource_id=t.id)
    return t


@router.patch("/matters/{matter_id}/tasks/{task_id}", response_model=TaskOut)
def update_task(matter_id: str, task_id: str, body: TaskPatch, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    t = db.scalar(select(Task).where(Task.id == task_id, Task.matter_id == m.id))
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    changes = body.model_dump(exclude_unset=True)
    if "review_status" in changes and changes["review_status"] != t.review_status:
        require_approver(ctx, "confirm or reject a suggested date")
    if "status" in changes and changes["status"] != t.status:
        t.completed_at = datetime.now(timezone.utc) if changes["status"] == "done" else None
    _check_owner(db, ctx, m, changes.get("owner_id"))
    for k, v in changes.items():
        setattr(t, k, v)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="task.update", resource_type="task", resource_id=t.id)
    return t


@router.delete("/matters/{matter_id}/tasks/{task_id}", status_code=204)
def delete_task(matter_id: str, task_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id, write=True)
    t = db.scalar(select(Task).where(Task.id == task_id, Task.matter_id == m.id))
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    refuse_if_held(m)
    db.delete(t)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="task.delete", resource_type="task", resource_id=task_id)
