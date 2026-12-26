"""Requests to the assistant that take more than one step."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, job_handlers, jobs, plans
from ..ai.workflows import DISCLAIMER
from ..db import get_db
from ..deps import Ctx, get_ctx, load_matter, require_approver
from ..models import AIExecution, AIUsage, Job, Plan, PlanStep, User
from ..schemas import JobOut, PlanContinueIn, PlanIn, PlanStepsIn
from .research import load_draft

router = APIRouter(tags=["plans"])


def _load(db: Session, ctx: Ctx, plan_id: str, *, write: bool = False, own: bool = False) -> Plan:
    plan = db.scalar(select(Plan).where(Plan.id == plan_id, Plan.tenant_id == ctx.tenant_id))
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plan not found")
    load_matter(db, ctx, plan.matter_id, write=write)
    if own and plan.user_id != ctx.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The plan runs with the access of the person who asked for it. Only they can do this")
    return plan


def _records(db: Session, plan: Plan) -> dict[str, dict[str, Any]]:
    """For each step: every AI record its jobs left, and the tokens they used."""
    step_of = dict(db.execute(select(Job.id, Job.plan_step_id).where(Job.plan_step_id.in_([s.id for s in plan.steps]))).all())
    out: dict[str, dict[str, Any]] = {s.id: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "records": []} for s in plan.steps}
    for job_id, n, i, o in db.execute(select(AIUsage.job_id, func.count(), func.sum(AIUsage.input_tokens), func.sum(AIUsage.output_tokens))
                                      .where(AIUsage.job_id.in_(step_of), AIUsage.tenant_id == plan.tenant_id).group_by(AIUsage.job_id)):
        x = out[step_of[job_id]]
        x["calls"] += n
        x["input_tokens"] += int(i or 0)
        x["output_tokens"] += int(o or 0)
    for e in db.scalars(select(AIExecution).where(AIExecution.job_id.in_(step_of), AIExecution.tenant_id == plan.tenant_id).order_by(AIExecution.created_at)):
        out[step_of[e.job_id]]["records"].append({"id": e.id, "workflow": e.workflow, "provider": e.provider, "model": e.model, "prompt_version": e.prompt_version,
                                                  "source_ids": e.retrieved_source_ids})
    return out


def _answer(db: Session, plan: Plan, step: PlanStep) -> dict[str, Any] | None:
    e = db.get(AIExecution, step.result.get("execution_id") or "") if step.kind == "ask" and step.status == "done" else None
    if e is None or e.tenant_id != plan.tenant_id or e.cleared_at:
        return None
    return {"execution_id": e.id, **e.output, "sources": [], "validation": e.validation, "provider": e.provider, "degraded": e.provider == "deterministic",
            "notice": step.result.get("notice"), "disclaimer": DISCLAIMER}


def view(db: Session, plan: Plan) -> dict[str, Any]:
    records = _records(db, plan)
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_({plan.user_id, *(s.decided_by for s in plan.steps if s.decided_by)}))).all())
    return {"id": plan.id, "matter_id": plan.matter_id, "request": plan.request, "status": plan.status, "origin": plan.origin, "notice": plan.notice,
            "not_possible": plan.not_possible, "created_at": plan.created_at, "created_by": plan.user_id, "created_by_name": names.get(plan.user_id),
            "review": plans.to_review(db, plan) if plan.status == "waiting" else None,
            "steps": [{"id": s.id, "kind": s.kind, "why": s.why, "params": s.params, "status": s.status, "result": s.result, "error": s.error, "note": s.note,
                       "decided_by_name": names.get(s.decided_by), "started_at": s.started_at, "finished_at": s.finished_at,
                       "answer": _answer(db, plan, s), "usage": records[s.id]} for s in plan.steps]}


@router.post("/matters/{matter_id}/plans", status_code=201)
def make_plan(matter_id: str, body: PlanIn, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Propose steps for a request. Nothing runs until the person starts the plan."""
    if background:
        m = load_matter(db, ctx, matter_id, write=True)
        response.status_code = status.HTTP_202_ACCEPTED
        return JobOut.model_validate(jobs.start(db, ctx, "plan", body.model_dump(), m.id))
    r = job_handlers.plan(db, ctx, matter_id, body.model_dump())
    return view(db, _load(db, ctx, r["plan_id"]))


@router.get("/matters/{matter_id}/plans")
def list_plans(matter_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    m = load_matter(db, ctx, matter_id)
    rows = db.scalars(select(Plan).where(Plan.matter_id == m.id, Plan.tenant_id == ctx.tenant_id).order_by(Plan.created_at.desc()).limit(50)).all()
    return [{"id": p.id, "request": p.request, "status": p.status, "created_at": p.created_at} for p in rows]


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    return view(db, _load(db, ctx, plan_id))


@router.put("/plans/{plan_id}/steps")
def change_steps(plan_id: str, body: PlanStepsIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Replace the chosen steps before the plan starts. The review and the second readings are put back by code."""
    plan = _load(db, ctx, plan_id, write=True, own=True)
    plans._locked(db, plan, "proposed")
    steps = [s.model_dump() for s in body.steps]
    for s in steps:
        if s["kind"] == "document":
            job_handlers.load_template(db, ctx, s["document_kind"], s.get("template_id"))
    plans.set_steps(db, plan, steps)
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action="plan.change", resource_type="plan", resource_id=plan.id,
                 detail={"steps": [s.kind for s in plan.steps]})
    return view(db, plan)


@router.post("/plans/{plan_id}/start")
def start_plan(plan_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    plan = _load(db, ctx, plan_id, write=True, own=True)
    plans.start(db, ctx, plan)
    return _fresh(db, plan)


@router.post("/plans/{plan_id}/continue")
def continue_plan(plan_id: str, body: PlanContinueIn, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """The decision a plan waits for. It need not be the person who started the plan."""
    plan = _load(db, ctx, plan_id, write=True)
    require_approver(ctx, "continue a plan after review")
    plans.proceed(db, ctx, plan, body.authority_ids, body.note, body.confirm)
    return _fresh(db, plan)


@router.post("/plans/{plan_id}/retry")
def retry_plan(plan_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    plan = _load(db, ctx, plan_id, write=True, own=True)
    plans.retry(db, ctx, plan)
    return _fresh(db, plan)


@router.post("/plans/{plan_id}/cancel")
def cancel_plan(plan_id: str, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    plan = _load(db, ctx, plan_id, write=True)
    if plan.user_id != ctx.user_id:
        require_approver(ctx, "stop a colleague's plan")
    plans.cancel(db, ctx, plan)
    return _fresh(db, plan)


def _fresh(db: Session, plan: Plan) -> dict[str, Any]:
    db.expire_all()
    return view(db, plan)


# --- second reading of one draft --------------------------------------------------------------------------------------------


@router.post("/drafts/{draft_id}/second-reading")
def second_reading(draft_id: str, response: Response, background: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)):
    """Look for problems in a draft. The model may raise doubts; it cannot approve or certify."""
    d = load_draft(db, ctx, draft_id, write=True)
    if not background:
        return job_handlers.verify(db, ctx, d.matter_id, {"draft_id": d.id})
    response.status_code = status.HTTP_202_ACCEPTED
    return JobOut.model_validate(jobs.start(db, ctx, "verify_draft", {"draft_id": d.id}, d.matter_id))
