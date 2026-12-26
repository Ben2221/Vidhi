"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import AnswerView from "@/components/AnswerView";
import JobStatus from "@/components/JobStatus";
import { useMe } from "@/components/Shell";
import { api, ApiError, inIndia, runJob, type Job, type Plan, type PlanStep, type Template } from "@/lib/api";

const NAMES: Record<string, string> = {
  ask: "Answer a question from the documents",
  chronology: "Find dated events",
  facts: "Find the facts each side states",
  evidence_map: "Find evidence for and against each fact",
  case_review: "Review the whole file",
  research_note: "Research a legal question",
  document: "Write a first draft",
  review: "You review",
  verify_draft: "Second reading of the draft",
};
const TONE: Record<string, string> = { done: "ok", failed: "bad", cancelled: "bad", waiting: "warn", running: "warn" };
const PLAN_STATUS: Record<string, string> = {
  proposed: "not started", running: "working", waiting: "waiting for review", done: "finished", failed: "stopped by a problem", cancelled: "stopped",
};
const COUNTS: [string, string][] = [
  ["facts_created", "facts suggested"], ["events_created", "events suggested"], ["links_created", "evidence links suggested"],
  ["points_from_rules", "points found by the rules"], ["doubts", "doubts raised"],
];
const added = (s: PlanStep) => s.kind === "review" || s.kind === "verify_draft"; // put in by Vidhi, cannot be removed

export default function PlansTab({ matterId, canEdit }: { matterId: string; canEdit: boolean }) {
  const me = useMe();
  const [request, setRequest] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [past, setPast] = useState<Pick<Plan, "id" | "request" | "status" | "created_at">[]>([]);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [job, setJob] = useState<Job | undefined>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unreviewed, setUnreviewed] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [note, setNote] = useState("");

  const load = useCallback(() => {
    api<typeof past>(`/matters/${matterId}/plans`).then(setPast).catch((e) => setError(e.message));
  }, [matterId]);
  const show = useCallback((id: string) => {
    setUnreviewed(null);
    setChosen([]);
    setNote("");
    return api<Plan>(`/plans/${id}`).then(setPlan).catch((e) => setError(e.message));
  }, []);
  useEffect(() => {
    load();
    api<Template[]>("/templates").then(setTemplates).catch(() => undefined);
    const wanted = new URLSearchParams(window.location.search).get("plan");
    if (wanted) show(wanted);
  }, [load, show]);

  // Follow a plan while it works.
  const id = plan?.id;
  const working = plan?.status === "running";
  useEffect(() => {
    if (!id || !working) return;
    const timer = setInterval(() => {
      api<Plan>(`/plans/${id}`).then((p) => {
        setPlan((now) => (now?.id === id ? p : now));
        if (p.status !== "running") load();
      }).catch(() => undefined);
    }, 1500);
    return () => clearInterval(timer);
  }, [id, working, load]);

  async function act(path: string, method = "POST", json?: object) {
    if (!plan) return;
    setError(null);
    setBusy(true);
    try {
      setPlan(await api<Plan>(`/plans/${plan.id}/${path}`, { method, json }));
      setUnreviewed(null);
      load();
    } catch (e) {
      if (e instanceof ApiError && e.code === "not_reviewed") setUnreviewed(e.message);
      else setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function propose(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const r = await runJob<{ plan_id: string }>(`/matters/${matterId}/plans`, { request: request.trim() }, setJob);
      await show(r.plan_id);
      setRequest("");
      load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
      setJob(undefined);
    }
  }

  const steps = (plan?.steps ?? []).filter((s) => !added(s));
  const save = (next: { kind: string; why: string; params: PlanStep["params"] }[]) =>
    act("steps", "PUT", { steps: next.map((s) => ({ kind: s.kind, why: s.why, ...s.params })) });
  const change = (s: PlanStep, params: PlanStep["params"]) => save(steps.map((x) => (x.id === s.id ? { ...x, params: { ...x.params, ...params } } : x)));
  const add = (kind: string) =>
    save([...steps, { kind, why: "Added by you.", params: kind === "document" ? { document_kind: "legal_notice" } : kind === "ask" || kind === "research_note" ? { question: plan!.request } : {} }]);
  const mine = plan?.created_by === me?.id;
  const editable = canEdit && mine && plan?.status === "proposed";
  const tokens = (plan?.steps ?? []).reduce((n, s) => n + s.usage.input_tokens + s.usage.output_tokens, 0);

  return (
    <div className="stack">
      {canEdit ? (
        <form className="panel stack" onSubmit={propose}>
          <label htmlFor="request">What do you need? Vidhi proposes the steps; nothing runs until you start them.</label>
          <textarea id="request" value={request} onChange={(e) => setRequest(e.target.value)} minLength={3} maxLength={4000} required
            placeholder="e.g. Find the facts, research when the notice period starts, and draft a legal notice for the plaintiff" />
          <div className="row">
            <button disabled={busy}>Propose steps</button>
            <span className="muted small">Vidhi never files, sends or serves anything. People who can open this matter can see its plans.</span>
          </div>
          {job && <JobStatus job={job} />}
        </form>
      ) : <div className="muted">You can read this matter&apos;s plans, but not start one.</div>}
      {error && <div className="error">{error}</div>}

      {plan && (
        <div className="panel stack" data-testid="plan">
          <div className="row">
            <strong className="grow">{plan.request}</strong>
            <span className={`badge ${TONE[plan.status] ?? ""}`}>{PLAN_STATUS[plan.status]}</span>
          </div>
          <div className="muted small">
            Asked by {plan.created_by_name}, {inIndia(plan.created_at)}. {tokens > 0 && `${tokens.toLocaleString("en-IN")} tokens used so far.`}
          </div>
          {plan.notice && <div className="notice">{plan.notice}</div>}
          {plan.not_possible.length > 0 && (
            <div className="notice">Vidhi cannot do this part: {plan.not_possible.join("; ")}</div>
          )}

          <ol className="stack" style={{ paddingLeft: 20 }}>
            {plan.steps.map((s) => (
              <li key={s.id} data-testid="step">
                <div className="row">
                  <strong className="grow">{NAMES[s.kind] ?? s.kind}</strong>
                  {plan.status !== "proposed" && <span className={`badge ${TONE[s.status] ?? ""}`}>{s.status}</span>}
                  {editable && !added(s) && steps.length > 1 && (
                    <button className="ghost danger" disabled={busy} aria-label={`Remove ${NAMES[s.kind]}`} onClick={() => save(steps.filter((x) => x.id !== s.id))}>Remove</button>
                  )}
                </div>
                {s.why && <div className="muted small">{s.why}</div>}
                <StepInput step={s} editable={editable} templates={templates} onChange={(p) => change(s, p)} />
                <StepOutput step={s} plan={plan} />
              </li>
            ))}
          </ol>

          {plan.review && (
            <div className="stack" data-testid="review">
              <h3>Before the document is written</h3>
              <ul style={{ margin: 0 }}>
                {Object.entries(plan.review.counts).map(([name, c]) => (
                  <li key={name}>{name}: {c.approved} approved, {c.suggested} not reviewed</li>
                ))}
              </ul>
              <div className="row small">
                <Link href={`/matters/${matterId}?tab=Evidence`} target="_blank">Review facts and evidence</Link>
                <Link href={`/matters/${matterId}?tab=Chronology`} target="_blank">Review events</Link>
                <button className="ghost" onClick={() => api<Plan>(`/plans/${plan.id}`).then(setPlan)}>Count again</button>
              </div>
              {plan.review.authorities.length > 0 && (
                <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
                  <legend>Authorities the document may rely on. Read them first; none is chosen for you.</legend>
                  {plan.review.authorities.map((a) => (
                    <label key={a.id} style={{ display: "flex", gap: 6, alignItems: "center" }}>
                      <input type="checkbox" style={{ width: "auto" }} checked={chosen.includes(a.id)}
                        onChange={(e) => setChosen(e.target.checked ? [...chosen, a.id] : chosen.filter((x) => x !== a.id))} />
                      <span>{a.title} <span className="muted">{a.citation}</span> {a.warning && <span className="badge warn">{a.warning}</span>}</span>
                      <Link href={`/research/authorities/${a.id}`} target="_blank" className="small">read</Link>
                    </label>
                  ))}
                </fieldset>
              )}
              {canEdit && me?.can_approve ? (
                <>
                  <input aria-label="Note on this decision" placeholder="Note, optional" value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
                  {unreviewed && <div className="notice">{unreviewed}</div>}
                  <div>
                    <button disabled={busy} onClick={() => act("continue", "POST", { authority_ids: chosen, note: note.trim() || null, confirm: !!unreviewed })}>
                      {unreviewed ? "Continue anyway" : "Continue"}
                    </button>
                  </div>
                </>
              ) : <div className="muted">An advocate, reviewer, admin or owner decides whether to go on.</div>}
            </div>
          )}

          <div className="row">
            {editable && (
              <select aria-label="Add a step" value="" disabled={busy || steps.length >= 6} onChange={(e) => e.target.value && add(e.target.value)} style={{ width: 220 }}>
                <option value="">Add a step…</option>
                {Object.entries(NAMES).filter(([k]) => k !== "review" && k !== "verify_draft").map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            )}
            {editable && <button disabled={busy} onClick={() => act("start")}>Start</button>}
            {canEdit && mine && plan.status === "failed" && <button disabled={busy} onClick={() => act("retry")}>Try the failed step again</button>}
            {canEdit && ["proposed", "running", "waiting", "failed"].includes(plan.status) && <button className="ghost" disabled={busy} onClick={() => act("cancel")}>Stop this plan</button>}
            {plan.status === "running" && <span className="muted small" role="status">You can leave this page; the work continues.</span>}
          </div>
        </div>
      )}

      {past.length > 0 && (
        <div className="panel">
          <h3>Plans in this matter</h3>
          {past.map((p) => (
            <div key={p.id} className="row">
              <span className="muted small" style={{ width: 160 }}>{inIndia(p.created_at)}</span>
              <button className="ghost grow" style={{ textAlign: "left" }} onClick={() => show(p.id)}>{p.request.slice(0, 140)}</button>
              <span className={`badge ${TONE[p.status] ?? ""}`}>{PLAN_STATUS[p.status]}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function StepInput({ step: s, editable, templates, onChange }: { step: PlanStep; editable: boolean; templates: Template[]; onChange: (p: PlanStep["params"]) => void }) {
  if (s.kind === "ask" || s.kind === "research_note") {
    return editable ? (
      <input key={s.params.question} aria-label="Question" defaultValue={s.params.question} minLength={3} maxLength={4000}
        onBlur={(e) => e.target.value.trim().length > 2 && e.target.value !== s.params.question && onChange({ question: e.target.value.trim() })} />
    ) : <div className="small">“{s.params.question}”</div>;
  }
  if (s.kind !== "document") return s.params.focus ? <div className="small">“{s.params.focus}”</div> : null;
  const key = s.params.template_id ?? s.params.document_kind;
  if (!editable) return <div className="small">{templates.find((t) => (t.id ?? t.kind) === key)?.name ?? s.params.document_kind}</div>;
  return (
    <div className="row">
      <select aria-label="Document" value={key} style={{ width: 260 }} onChange={(e) => {
        const t = templates.find((x) => (x.id ?? x.kind) === e.target.value);
        if (t) onChange({ document_kind: t.kind, template_id: t.id });
      }}>
        {templates.map((t) => <option key={t.id ?? t.kind} value={t.id ?? t.kind}>{t.name}{t.built_in ? "" : " (your template)"}</option>)}
      </select>
      <select aria-label="You act for" value={s.params.acting_for ?? ""} style={{ width: 260 }} onChange={(e) => onChange({ acting_for: e.target.value })}>
        <option value="">Side not stated</option>
        <option value="claimant">For the plaintiff or claimant</option>
        <option value="defendant">For the defendant or respondent</option>
      </select>
    </div>
  );
}

function StepOutput({ step: s, plan }: { step: PlanStep; plan: Plan }) {
  const counts = COUNTS.filter(([k]) => typeof s.result[k] === "number").map(([k, label]) => `${s.result[k]} ${label}`);
  const { calls, input_tokens, output_tokens, records } = s.usage;
  return (
    <>
      {s.error && <div className="error">{s.error}</div>}
      {s.answer ? <AnswerView answer={s.answer} matterId={plan.matter_id} /> : typeof s.result.notice === "string" && <div className="notice">{s.result.notice}</div>}
      {counts.length > 0 && <div className="small">{counts.join(", ")}</div>}
      {typeof s.result.draft_id === "string" && <Link href={`/drafts/${s.result.draft_id}`}>{s.kind === "verify_draft" ? "Read the points in the draft" : "Open the draft"}</Link>}
      {s.decided_by_name && <div className="small">Continued by {s.decided_by_name}{s.finished_at && `, ${inIndia(s.finished_at)}`}{s.note && `: “${s.note}”`}</div>}
      {records.length > 0 && (
        <details className="small muted">
          <summary>Record</summary>
          {records.map((r) => (
            <div key={r.id}>{r.workflow}, {r.provider === "deterministic" ? "rules only" : r.model}, instructions {r.prompt_version}, {r.source_ids.length} sources</div>
          ))}
          <div>{calls} model calls, {(input_tokens + output_tokens).toLocaleString("en-IN")} tokens</div>
        </details>
      )}
    </>
  );
}
