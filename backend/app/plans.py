"""Plans: several workflows, one after another, with a pause where a lawyer has to decide.

A plan is rows, not a running process. Each step is an ordinary job, run with the access of the person who started the
plan, and `advance` moves the plan on from whatever the rows say. It can be called again at any time, so a crash or a
restart loses nothing. LangGraph was considered and not used: these plans are short lists without loops or branches,
and the job table already gives retries, cancellation, limits and a record.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import audit, jobs
from .ai.routing import tidy
from .courtwatch import notify
from .db import system_session
from .deps import Ctx
from .models import Draft, EvidenceLink, Fact, Job, LegalAuthority, Matter, MatterEvent, Plan, PlanStep, utcnow

log = logging.getLogger("vidhi.plans")

REVIEW, VERIFY = "review", "verify_draft"  # added by code, never chosen by a model
MAKES_DRAFT = ("research_note", "document")
REVIEWABLE: dict[str, tuple[str, type]] = {"facts": ("facts", Fact), "evidence_map": ("evidence links", EvidenceLink), "chronology": ("events", MatterEvent)}
OPEN = ("proposed", "running", "waiting", "failed")


def arrange(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order the chosen workflows, then add a second reading after each draft and a review before a document is written."""
    out: list[dict[str, Any]] = []
    for s in tidy(steps):
        before = [x["kind"] for x in out]
        if s["kind"] == "document" and REVIEW not in before and set(before) & {*REVIEWABLE, "research_note"}:
            out.append({"kind": REVIEW, "why": "A document uses only what an advocate has approved."})
        out.append(s)
        if s["kind"] in MAKES_DRAFT:
            out.append({"kind": VERIFY, "why": "Rules check the draft, and a second reading may raise doubts. It cannot approve anything."})
    return out


def set_steps(db: Session, plan: Plan, steps: list[dict[str, Any]]) -> None:
    plan.steps = [PlanStep(tenant_id=plan.tenant_id, position=i, kind=s["kind"], why=s.get("why") or "",
                           params={k: v for k, v in s.items() if k not in ("kind", "why") and v}) for i, s in enumerate(arrange(steps))]
    db.flush()


def chosen(plan: Plan) -> list[dict[str, Any]]:
    return [{"kind": s.kind, "why": s.why, **s.params} for s in plan.steps if s.kind not in (REVIEW, VERIFY)]


# --- moving on ---------------------------------------------------------------------------------------------------------------


def _params(db: Session, plan: Plan, step: PlanStep) -> dict[str, Any]:
    """What a step's job is given. Results of earlier steps are passed on here, by code."""
    before = [s for s in plan.steps if s.position < step.position]
    if step.kind == VERIFY:
        return {"draft_id": next(s.result["draft_id"] for s in reversed(before) if s.kind in MAKES_DRAFT)}
    if step.kind == "document":
        ids = next((s.result.get("authority_ids", []) for s in before if s.kind == REVIEW), [])
        # The advocate's own request is passed on word for word, never a model's version of it: a document may quote it.
        return {"kind": step.params["document_kind"], "template_id": step.params.get("template_id"), "acting_for": step.params.get("acting_for", ""),
                "details": {}, "instructions": plan.request, "authority_ids": ids}
    return dict(step.params)


def _kept(result: dict[str, Any] | None) -> dict[str, Any]:
    """The part of a job's result worth keeping. The rest is in the draft or the AI record it points to."""
    skip = ("markdown", "title", "uncertainty", "disclaimer")
    return {k: v[:1000] if isinstance(v, str) else v for k, v in (result or {}).items()
            if k not in skip and (v is None or isinstance(v, (str, int, bool)) or k == "validation")}


def _latest_job(db: Session, step: PlanStep) -> Job | None:
    return db.scalar(select(Job).where(Job.plan_step_id == step.id).order_by(Job.created_at.desc()).limit(1))


def advance(plan_id: str) -> None:
    """Record finished work and start whatever comes next. Safe to call at any time, any number of times."""
    db = system_session()
    try:
        while _one_step(db, plan_id):
            pass
    finally:
        db.close()


def _one_step(db: Session, plan_id: str) -> bool:
    db.expire_all()
    plan = db.scalar(select(Plan).where(Plan.id == plan_id).with_for_update())
    if plan is None or plan.status != "running":
        db.rollback()
        return False
    matter = db.get(Matter, plan.matter_id)
    step = next((s for s in plan.steps if s.status != "done"), None)
    if step is None:
        plan.status = "done"
        db.commit()
        return False

    if step.status == "running":
        job = _latest_job(db, step)
        if job is None or job.status in jobs.ACTIVE:
            db.rollback()
            return False
        step.finished_at = job.finished_at or utcnow()
        if job.status == "succeeded":
            step.status, step.result, step.error = "done", _kept(job.result), None
        elif job.status == "cancelled":
            step.status = "cancelled"
            plan.status = "cancelled"
        else:
            step.status, step.error = "failed", job.error
            plan.status = "failed"
        db.commit()
        return plan.status == "running"

    if step.kind == REVIEW:
        step.status, step.started_at, plan.status = "waiting", utcnow(), "waiting"
        notify(db, matter, "plan_review", "A plan is waiting for an advocate to review facts and dates before a document is written.")
        db.commit()
        return False

    # Pending: take it once, even if two workers get here together.
    taken = db.execute(update(PlanStep).where(PlanStep.id == step.id, PlanStep.status == "pending")
                       .values(status="running", started_at=utcnow(), finished_at=None, error=None))
    if taken.rowcount != 1:
        db.rollback()
        return False
    try:
        ctx = jobs._context(db, plan)
        db.info["matter_id"] = plan.matter_id
        audit.correlation_id.set(plan.id)  # every job of a plan can be found under the plan's id
        jobs.start(db, ctx, step.kind, _params(db, plan, step), plan.matter_id, plan_step_id=step.id)  # commits
    except HTTPException as exc:
        db.rollback()
        if exc.status_code != status.HTTP_429_TOO_MANY_REQUESTS:  # that one is tried again by `sweep`
            db.execute(update(PlanStep).where(PlanStep.id == step.id).values(status="failed", error=str(exc.detail)[:1000]))
            db.execute(update(Plan).where(Plan.id == plan_id).values(status="failed"))
            db.commit()
    return False


def after(job: Job) -> None:
    db = system_session()
    try:
        plan_id = db.scalar(select(PlanStep.plan_id).where(PlanStep.id == job.plan_step_id))
    finally:
        db.close()
    if plan_id:
        advance(plan_id)


def sweep() -> None:
    """Pick up plans that a crash or a full queue left standing."""
    db = system_session()
    try:
        ids = db.scalars(select(Plan.id).where(Plan.status == "running").limit(200)).all()
    finally:
        db.close()
    for i in ids:
        advance(i)


# --- decisions of people --------------------------------------------------------------------------------------------------------


def _locked(db: Session, plan: Plan, *allowed: str) -> None:
    db.refresh(plan, with_for_update=True)
    if plan.status not in allowed:
        raise HTTPException(status.HTTP_409_CONFLICT, "This plan has moved on. Reload the page.")


def start(db: Session, ctx: Ctx, plan: Plan) -> None:
    _locked(db, plan, "proposed")
    if not plan.steps:
        raise HTTPException(status.HTTP_409_CONFLICT, "This plan has no steps")
    plan.status = "running"
    _audit(db, ctx, "plan.start", plan, steps=[s.kind for s in plan.steps])
    advance(plan.id)


def retry(db: Session, ctx: Ctx, plan: Plan) -> None:
    _locked(db, plan, "failed")
    for s in plan.steps:
        if s.status == "failed":
            s.status = "pending"
    plan.status = "running"
    _audit(db, ctx, "plan.retry", plan)
    advance(plan.id)


def cancel(db: Session, ctx: Ctx, plan: Plan) -> None:
    _locked(db, plan, *OPEN)
    plan.status = "cancelled"
    running = [s for s in plan.steps if s.status == "running"]
    for s in plan.steps:
        if s.status != "done":
            s.status = "cancelled"
    _audit(db, ctx, "plan.cancel", plan)
    for s in running:
        job = _latest_job(db, s)
        if job is not None and job.status in jobs.ACTIVE:
            jobs.cancel(db, job)


def to_review(db: Session, plan: Plan) -> dict[str, Any]:
    """What an advocate has to look at before the document is written."""
    step = next(s for s in plan.steps if s.kind == REVIEW)
    done = [s for s in plan.steps if s.position < step.position]
    counts = {}
    for name, model in REVIEWABLE.values():
        by = dict(db.execute(select(model.review_status, func.count()).where(model.matter_id == plan.matter_id, model.tenant_id == plan.tenant_id)
                             .group_by(model.review_status)).all())
        counts[name] = {"suggested": by.get("suggested", 0), "approved": by.get("approved", 0)}
    ids = [s.result["draft_id"] for s in done if s.kind == "research_note" and s.result.get("draft_id")]
    found: dict[str, dict[str, Any]] = {}
    for d in db.scalars(select(Draft).where(Draft.id.in_(ids), Draft.matter_id == plan.matter_id, Draft.tenant_id == plan.tenant_id)):
        for x in d.sources:
            if x.get("authority_id"):
                found.setdefault(x["authority_id"], {"id": x["authority_id"], "title": x.get("title"), "citation": x.get("citation"),
                                                     "warning": (x.get("treatment_warning") or {}).get("text"), "draft_id": d.id})
    ready = set(db.scalars(select(LegalAuthority.id).where(LegalAuthority.id.in_(found), LegalAuthority.status == "ready")))
    return {"counts": counts, "authorities": [a for i, a in found.items() if i in ready][:12]}


def proceed(db: Session, ctx: Ctx, plan: Plan, authority_ids: list[str], note: str | None, confirm: bool) -> None:
    _locked(db, plan, "waiting")
    step = next(s for s in plan.steps if s.status == "waiting")
    review = to_review(db, plan)
    if not set(authority_ids) <= {a["id"] for a in review["authorities"]}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose authorities from the research of this plan")
    counts = review["counts"]
    waiting = [f"{n['suggested']} {name}" for name, n in counts.items() if n["suggested"]]
    nothing = not counts["facts"]["approved"] and not counts["events"]["approved"]
    if (waiting or nothing) and not confirm:
        parts = [f"Not reviewed yet: {', '.join(waiting)}. They will be left out."] if waiting else []
        parts += ["No fact or event is approved, so the document would be an empty structure."] if nothing else []
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "not_reviewed", "message": " ".join(parts)})
    step.status, step.finished_at, step.decided_by, step.note = "done", utcnow(), ctx.user_id, note
    step.result = {"counts": counts, "authority_ids": list(dict.fromkeys(authority_ids))}
    plan.status = "running"
    _audit(db, ctx, "plan.continue", plan, counts=counts, authorities=len(authority_ids), confirmed=confirm)
    advance(plan.id)


def _audit(db: Session, ctx: Ctx, action: str, plan: Plan, **detail: Any) -> None:
    audit.record(db, tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=action, resource_type="plan", resource_id=plan.id, detail=detail)

