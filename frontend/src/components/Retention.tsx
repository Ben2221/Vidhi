"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, type Matter } from "@/lib/api";

type Kept = { id: string; title: string; status: string; closed_at: string | null; hold_reason: string | null };
type Lists = { due: Kept[]; on_hold: Kept[] };
type Days = { ai_history_days: number; closed_matter_days: number };

const date = (d: string | null) => (d ? new Date(d).toLocaleDateString("en-IN") : "");

/** How long the firm keeps things. The timer clears AI history only; people delete matters. */
export default function Retention({ isOwner }: { isOwner: boolean }) {
  const [days, setDays] = useState<Days | null>(null);
  const [lists, setLists] = useState<Lists | null>(null);
  const [matters, setMatters] = useState<Matter[]>([]);
  const [hold, setHold] = useState({ id: "", reason: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    api<Lists>("/admin/retention").then(setLists).catch((x) => setError(x.message));
    api<Matter[]>("/matters").then(setMatters).catch((x) => setError(x.message));
  }, []);
  useEffect(() => {
    api<Days>("/team/policy").then(setDays).catch((x) => setError(x.message));
    load();
  }, [load]);

  async function run(work: () => Promise<unknown>, done: string) {
    setError(null);
    setMsg(null);
    try {
      await work();
      setMsg(done);
      load();
    } catch (x) {
      setError((x as Error).message);
    }
  }

  function save(e: React.FormEvent) {
    e.preventDefault();
    if (!days) return;
    if (days.ai_history_days && !window.confirm(`Questions and AI answers older than ${days.ai_history_days} days will be cleared within the hour, and cannot be brought back. Continue?`)) return;
    const json = { ai_history_days: days.ai_history_days, closed_matter_days: days.closed_matter_days };
    run(() => api<Days>("/team/policy", { method: "PATCH", json }).then(setDays), "Saved");
  }

  const setHeld = (id: string, reason: string | null) => api(`/admin/matters/${id}/hold`, { method: "PUT", json: { reason } });
  const field = (k: keyof Days) => ({ id: k, type: "number", min: 0, max: 36500, disabled: !isOwner, value: days?.[k] ?? 0, style: { width: 120 },
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => days && setDays({ ...days, [k]: Number(e.target.value) }) });

  return (
    <div className="stack">
      {error && <div className="error">{error}</div>}
      {msg && <div className="notice">{msg}</div>}
      {days && (
        <form className="panel stack" onSubmit={save}>
          <h3 style={{ margin: 0 }}>How long things are kept</h3>
          <div>
            <label htmlFor="ai_history_days">Clear questions and AI answers after this many days (0 keeps them)</label>
            <input {...field("ai_history_days")} />
            <div className="small muted">Saved drafts, reviewed facts and the record of which checks ran are kept.</div>
          </div>
          <div>
            <label htmlFor="closed_matter_days">List closed matters for deletion after this many days (0 lists none)</label>
            <input {...field("closed_matter_days")} />
            <div className="small muted">Vidhi never deletes a client&apos;s file by itself. Check your duty to keep records before you choose.</div>
          </div>
          {isOwner ? <div><button>Save</button></div> : <div className="small muted">Only an owner can change these.</div>}
        </form>
      )}
      {lists && (
        <>
          <div className="panel" data-testid="due">
            <h3 style={{ marginTop: 0 }}>Closed long enough to delete</h3>
            {lists.due.map((m) => (
              <div key={m.id} className="row small">
                <span className="grow"><Link href={`/matters/${m.id}`}>{m.title}</Link> · closed {date(m.closed_at)}</span>
                {m.hold_reason && <span className="badge warn">on hold</span>}
              </div>
            ))}
            {lists.due.length === 0 && <div className="small muted">None.</div>}
            {lists.due.length > 0 && <div className="small muted">Open a matter to check it. An owner of the matter can delete it there.</div>}
          </div>
          <div className="panel stack" data-testid="holds">
            <h3 style={{ margin: 0 }}>On hold</h3>
            <div className="small muted">Nobody in the firm can delete a matter on hold or anything in it, and its AI answers are not cleared.</div>
            {lists.on_hold.map((m) => (
              <div key={m.id} className="row small">
                <span className="grow"><Link href={`/matters/${m.id}`}>{m.title}</Link> · {m.hold_reason}</span>
                <button className="ghost" onClick={() => run(() => setHeld(m.id, null), "Released")}>Release</button>
              </div>
            ))}
            <form className="row" onSubmit={(e) => { e.preventDefault(); run(() => setHeld(hold.id, hold.reason).then(() => setHold({ id: "", reason: "" })), "On hold"); }}>
              <select aria-label="Matter" value={hold.id} onChange={(e) => setHold({ ...hold, id: e.target.value })} required style={{ width: 240 }}>
                <option value="">Choose a matter</option>
                {matters.filter((m) => !lists.on_hold.some((h) => h.id === m.id)).map((m) => <option key={m.id} value={m.id}>{m.title}</option>)}
              </select>
              <input className="grow" aria-label="Reason" placeholder="Reason, e.g. appeal pending" value={hold.reason} onChange={(e) => setHold({ ...hold, reason: e.target.value })} required />
              <button>Put on hold</button>
            </form>
          </div>
        </>
      )}
    </div>
  );
}
