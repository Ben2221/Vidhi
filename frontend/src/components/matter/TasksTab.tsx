"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import CourtOrders from "@/components/matter/CourtOrders";
import CourtSource from "@/components/matter/CourtSource";
import { useMe } from "@/components/Shell";
import { api, ApiError, day, inIndia, place, todayInIndia, type DeadlineResult, type Access, type LimitationRule, type Task } from "@/lib/api";

/** Where a date came from. A date that a person typed is not marked as checked by anyone. */
function Origin({ t }: { t: Task }) {
  if (t.source_name)
    return <div className="small muted">{t.origin === "court_source" ? "From" : "Same date in"} {t.source_name}{t.source_as_of && `, data of ${inIndia(t.source_as_of)}`}. Not confirmed by the court.</div>;
  return <div className="small muted">{{ manual: "Entered by hand", order_scan: "Read from a document", calculator: "Computed", direction: "Direction in an order", court_source: "" }[t.origin]}</div>;
}

const KIND_BADGE: Record<string, string> = { hearing: "", deadline: "bad", task: "ok" };

function sourceLink(matterId: string, t: Task) {
  if (!t.document_id) return null;
  return `/matters/${matterId}/documents/${t.document_id}?page=${t.page_number ?? 1}&q=${encodeURIComponent((t.source_quote ?? "").slice(0, 200))}`;
}

export default function TasksTab({ matterId, canEdit }: { matterId: string; canEdit: boolean }) {
  const canApprove = !!useMe()?.can_approve;
  const [tasks, setTasks] = useState<Task[]>([]);
  const [form, setForm] = useState({ kind: "hearing", title: "", due_date: "", notes: "", owner_id: "" });
  const [people, setPeople] = useState<Access[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [scanMsg, setScanMsg] = useState<string | null>(null);
  const [outcomeFor, setOutcomeFor] = useState<string | null>(null);
  const [showDone, setShowDone] = useState(false);

  const load = useCallback(() => api<Task[]>(`/matters/${matterId}/tasks`).then(setTasks), [matterId]);
  useEffect(() => {
    load();
    api<Access[]>(`/matters/${matterId}/access`).then(setPeople).catch(() => undefined);
  }, [load, matterId]);

  async function run(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    }
  }

  async function add(e: React.FormEvent) {
    e.preventDefault();
    await run(() => api(`/matters/${matterId}/tasks`, { method: "POST", json: { ...form, due_date: form.due_date || null, notes: form.notes || null, owner_id: form.owner_id || null } }));
    setForm({ ...form, title: "", due_date: "", notes: "" });
  }

  async function scan() {
    await run(async () => {
      const found = await api<Task[]>(`/matters/${matterId}/hearings/scan`, { method: "POST" });
      setScanMsg(found.length ? `${found.length} hearing date${found.length > 1 ? "s" : ""} found in orders. Check each against its source, then approve or reject.` : "No new future hearing dates found in this matter's documents.");
    });
  }

  const patch = (id: string, json: object) => run(() => api(`/matters/${matterId}/tasks/${id}`, { method: "PATCH", json }));
  const today = todayInIndia();
  const suggested = tasks.filter((t) => t.review_status === "suggested");
  const open = tasks.filter((t) => t.review_status === "approved" && t.status !== "done");
  const done = tasks.filter((t) => t.review_status === "approved" && t.status === "done");

  return (
    <div className="stack">
      <div className="disclaimer">
        Vidhi keeps the diary; it does not file, appear or act on any date. Dates read from orders and computed deadlines are suggestions with their working shown. Check them before relying on them.
      </div>
      {error && <div className="error">{error}</div>}

      {canEdit && (
        <form className="panel row" onSubmit={add}>
          <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })} style={{ width: 120 }}>
            <option value="hearing">Hearing</option>
            <option value="deadline">Deadline</option>
            <option value="task">Task</option>
          </select>
          <input className="grow" placeholder={form.kind === "hearing" ? "Purpose, e.g. Arguments on interim application" : form.kind === "deadline" ? "e.g. File rejoinder" : "e.g. Collect certified copy"} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required />
          <input type="date" value={form.due_date} onChange={(e) => setForm({ ...form, due_date: e.target.value })} style={{ width: 160 }} />
          <input placeholder="Notes" value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} style={{ width: 200 }} />
          <select aria-label="Assigned to" value={form.owner_id} onChange={(e) => setForm({ ...form, owner_id: e.target.value })} style={{ width: 150 }}>
            <option value="">Nobody</option>
            {people.map((p) => <option key={p.user_id} value={p.user_id}>{p.name}</option>)}
          </select>
          <button>Add</button>
          <button type="button" className="secondary" onClick={scan}>Find next dates in orders</button>
        </form>
      )}
      {scanMsg && <div className="notice">{scanMsg}</div>}
      <CourtSource matterId={matterId} canEdit={canEdit} onChecked={load} />

      {suggested.length > 0 && (
        <div className="panel">
          <h3 style={{ marginTop: 0 }}>To review ({suggested.length})</h3>
          <div className="stack">
            {suggested.map((t) => (
              <div key={t.id} className="statement">
                <div className="row">
                  <span className="badge warn">suggested</span>
                  <strong>{day(t.due_date) || "No date"}</strong> <span>{t.title}</span>
                  <span className="grow" />
                  {sourceLink(matterId, t) && <Link href={sourceLink(matterId, t)!}>Open source, {place(t.document_name, t.page_number)}</Link>}
                  {canEdit && canApprove && (
                    <>
                      <button className="secondary" onClick={() => patch(t.id, { review_status: "approved" })}>Approve</button>
                      <button className="ghost" onClick={() => patch(t.id, { review_status: "rejected" })}>Reject</button>
                    </>
                  )}
                </div>
                {t.source_quote && t.source_quote !== t.title && <div className="quote">{t.source_quote}</div>}
                {t.basis && <div className="small muted" style={{ whiteSpace: "pre-wrap" }}>{t.basis}</div>}
                <Origin t={t} />
                {canEdit && !t.due_date && (
                  <label className="row small" style={{ gap: 6 }}>Date <input type="date" style={{ width: 160 }} onChange={(e) => e.target.value && patch(t.id, { due_date: e.target.value })} /></label>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="panel" style={{ padding: 0 }}>
        <table>
          <thead>
            <tr>
              <th />
              <th>Item</th>
              <th style={{ width: 150 }}>Date</th>
              <th>Notes</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {open.map((t) => {
              const past = !!t.due_date && t.due_date < today;
              return (
                <tr key={t.id}>
                  <td style={{ width: 30 }}>
                    {t.kind !== "hearing" && <input type="checkbox" checked={false} disabled={!canEdit} title="Mark done" onChange={() => patch(t.id, { status: "done" })} />}
                  </td>
                  <td>
                    <span className={`badge ${KIND_BADGE[t.kind] ?? ""}`}>{t.kind}</span> {t.title}
                    {t.basis && (
                      <details className="small muted">
                        <summary>How this date was worked out</summary>
                        <div style={{ whiteSpace: "pre-wrap" }}>{t.basis}</div>
                      </details>
                    )}
                    {sourceLink(matterId, t) && <div className="small"><Link href={sourceLink(matterId, t)!}>Source, {place(t.document_name, t.page_number)}</Link></div>}
                    <Origin t={t} />
                    {outcomeFor === t.id && <OutcomeForm matterId={matterId} task={t} onDone={() => { setOutcomeFor(null); load(); }} onError={setError} />}
                  </td>
                  <td>
                    {t.due_date ? <strong>{day(t.due_date)}</strong> : <span className="muted">-</span>}
                    {past && t.kind === "hearing" && <span className="badge warn" style={{ marginLeft: 6 }}>outcome?</span>}
                    {past && t.kind !== "hearing" && <span className="badge bad" style={{ marginLeft: 6 }}>overdue</span>}
                    {t.due_date === today && <span className="badge" style={{ marginLeft: 6 }}>today</span>}
                  </td>
                  <td className="small">{t.notes}{t.owner_name && <div className="muted">Assigned to {t.owner_name}</div>}</td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    {canEdit && t.kind === "hearing" && outcomeFor !== t.id && (
                      <button className="secondary" onClick={() => setOutcomeFor(t.id)}>Record outcome</button>
                    )}
                    {canEdit && (
                      <button className="ghost danger" onClick={() => run(() => api(`/matters/${matterId}/tasks/${t.id}`, { method: "DELETE" }))}>Remove</button>
                    )}
                  </td>
                </tr>
              );
            })}
            {open.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">Nothing open in the diary for this matter.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <CourtOrders matterId={matterId} canEdit={canEdit} hearings={tasks.filter((t) => t.kind === "hearing" && t.review_status === "approved")} onRead={load} />

      {canEdit && <DeadlineCalculator matterId={matterId} onCreated={load} />}

      {done.length > 0 && (
        <div className="panel">
          <button className="ghost" onClick={() => setShowDone(!showDone)}>{showDone ? "Hide" : "Show"} past hearings and completed items ({done.length})</button>
          {showDone && (
            <table>
              <tbody>
                {done
                  .slice()
                  .sort((a, b) => (b.due_date ?? "").localeCompare(a.due_date ?? ""))
                  .map((t) => (
                    <tr key={t.id} style={{ opacity: 0.75 }}>
                      <td style={{ width: 110 }}>{day(t.due_date) || "-"}</td>
                      <td>
                        <span className={`badge ${KIND_BADGE[t.kind] ?? ""}`}>{t.kind}</span> {t.title}
                        {t.outcome && <div className="small">{t.outcome}</div>}
                      </td>
                      <td>
                        {canEdit && t.kind !== "hearing" && (
                          <button className="ghost" onClick={() => patch(t.id, { status: "open" })}>Reopen</button>
                        )}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  );
}

function OutcomeForm({ matterId, task, onDone, onError }: { matterId: string; task: Task; onDone: () => void; onError: (m: string) => void }) {
  const [outcome, setOutcome] = useState("");
  const [nextDate, setNextDate] = useState("");
  const [purpose, setPurpose] = useState("");
  const [busy, setBusy] = useState(false);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await api(`/matters/${matterId}/tasks/${task.id}/outcome`, {
        method: "POST",
        json: { outcome, next_date: nextDate || null, next_purpose: purpose || null },
      });
      onDone();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={save} style={{ marginTop: 8 }}>
      <div>
        <label>What happened at the hearing</label>
        <textarea value={outcome} onChange={(e) => setOutcome(e.target.value)} placeholder="e.g. Notice issued. Reply within four weeks, rejoinder two weeks thereafter." required />
      </div>
      <div className="row">
        <div style={{ width: 170 }}>
          <label>Next date</label>
          <input type="date" value={nextDate} min={task.due_date ?? undefined} onChange={(e) => setNextDate(e.target.value)} />
        </div>
        <div className="grow">
          <label>Purpose of next date</label>
          <input value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="e.g. Completion of pleadings" />
        </div>
      </div>
      <div className="row">
        <button disabled={busy}>Save outcome</button>
        <span className="small muted">Closes this hearing, adds it to the chronology and diaries the next date.</span>
      </div>
    </form>
  );
}

function DeadlineCalculator({ matterId, onCreated }: { matterId: string; onCreated: () => void }) {
  const [rules, setRules] = useState<LimitationRule[]>([]);
  const [rule, setRule] = useState("");
  const [trigger, setTrigger] = useState("");
  const [excluded, setExcluded] = useState(0);
  const [result, setResult] = useState<DeadlineResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (open && !rules.length)
      api<{ rules: LimitationRule[] }>("/limitation-rules").then((r) => {
        setRules(r.rules);
        setRule(r.rules[0]?.key ?? "");
      });
  }, [open, rules.length]);

  const selected = rules.find((r) => r.key === rule);

  async function calc(create: boolean) {
    setError(null);
    try {
      const r = await api<DeadlineResult>(`/matters/${matterId}/deadlines`, {
        method: "POST",
        json: { rule, trigger_date: trigger, excluded_days: excluded, create },
      });
      setResult(r);
      if (create) onCreated();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    }
  }

  if (!open)
    return (
      <div>
        <button className="secondary" onClick={() => setOpen(true)}>Deadline calculator</button>
      </div>
    );

  return (
    <div className="panel stack">
      <h3 style={{ margin: 0 }}>Deadline calculator</h3>
      <div className="row">
        <div className="grow">
          <label>Period</label>
          <select value={rule} onChange={(e) => { setRule(e.target.value); setResult(null); }}>
            {rules.map((r) => (
              <option key={r.key} value={r.key}>{r.label} ({r.authority})</option>
            ))}
          </select>
        </div>
        <div style={{ width: 170 }}>
          <label>{selected?.trigger ?? "Start date"}</label>
          <input type="date" value={trigger} onChange={(e) => { setTrigger(e.target.value); setResult(null); }} />
        </div>
        {selected?.limitation_act && (
          <div style={{ width: 170 }}>
            <label>Days to exclude (s. 12(2))</label>
            <input type="number" min={0} value={excluded} onChange={(e) => { setExcluded(Math.max(0, Number(e.target.value) || 0)); setResult(null); }} />
          </div>
        )}
      </div>
      {selected?.note && <div className="small muted">{selected.note}</div>}
      {error && <div className="error">{error}</div>}
      <div className="row">
        <button className="secondary" disabled={!rule || !trigger} onClick={() => calc(false)}>Work it out</button>
        {result && !result.task && <button onClick={() => calc(true)}>Add {day(result.due_date)} to diary</button>}
        {result?.task && <span className="badge ok">Added to diary</span>}
        <span className="grow" />
        <button className="ghost" onClick={() => setOpen(false)}>Close</button>
      </div>
      {result && (
        <div className="statement">
          <div style={{ fontSize: 16 }}>
            Due <strong>{day(result.due_date)}</strong>
            {result.outer_date && <span className="muted"> · outer limit {day(result.outer_date)}</span>}
            {result.reopens_on && <div className="small">Court closed that day. Filing on {day(result.reopens_on)}, when it reopens, is in time (Limitation Act s. 4).</div>}
          </div>
          <ol className="small" style={{ margin: "8px 0 0", paddingLeft: 18 }}>
            {result.steps.map((s, i) => (
              <li key={i}>{s}</li>
            ))}
          </ol>
          {result.warnings.map((w, i) => (
            <div key={i} className="notice small" style={{ marginTop: 8 }}>{w}</div>
          ))}
          <div className="disclaimer" style={{ marginTop: 8 }}>{result.disclaimer}</div>
        </div>
      )}
    </div>
  );
}
