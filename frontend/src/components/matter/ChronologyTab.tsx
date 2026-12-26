"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useMe } from "@/components/Shell";
import JobStatus from "@/components/JobStatus";
import Empty from "@/components/Empty";
import { api, day, follow, place, runJob, type Job, type MatterEvent } from "@/lib/api";

type Extraction = { events_created: number; events_dropped_unverified: number; events_already_reviewed: number; documents: number; mode: string; notice: string | null };

export default function ChronologyTab({ matterId, canEdit }: { matterId: string; canEdit: boolean }) {
  const [events, setEvents] = useState<MatterEvent[]>([]);
  const canApprove = !!useMe()?.can_approve;
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState<string | null>(null);
  const [job, setJob] = useState<Job | undefined>();
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState({ event_date: "", date_text: "", description: "" });
  const [adding, setAdding] = useState(false);

  const load = useCallback(() => api<MatterEvent[]>(`/matters/${matterId}/events`).then(setEvents), [matterId]);
  useEffect(() => {
    load();
  }, [load]);

  // Pick up an extraction that is still running after the page was reloaded.
  useEffect(() => {
    if (!canEdit) return;
    api<Job[]>(`/matters/${matterId}/jobs`).then((jobs) => {
      const running = jobs.find((j) => j.kind === "chronology");
      if (running) finish(follow(running as Job<Extraction>, setJob));
    });
  }, [matterId, canEdit]); // eslint-disable-line react-hooks/exhaustive-deps

  async function finish(work: Promise<Extraction>) {
    setBusy(true);
    setInfo(null);
    try {
      const r = await work;
      setInfo(
        `${r.events_created} events suggested from ${r.documents} documents (${r.mode === "ai" ? "AI extraction" : "rule-based extraction"}).` +
          (r.events_dropped_unverified ? ` ${r.events_dropped_unverified} discarded because their quote could not be found in the source.` : "") +
          (r.events_already_reviewed ? ` ${r.events_already_reviewed} skipped because you have already reviewed them.` : "") +
          (r.notice ? ` ${r.notice}` : ""),
      );
      load();
    } catch (e) {
      setInfo((e as Error).message);
    } finally {
      setBusy(false);
      setJob(undefined);
    }
  }

  async function patch(id: string, body: object) {
    await api(`/matters/${matterId}/events/${id}`, { method: "PATCH", json: body });
    setEditing(null);
    load();
  }

  async function addEvent(e: React.FormEvent) {
    e.preventDefault();
    await api(`/matters/${matterId}/events`, { method: "POST", json: { ...draft, event_date: draft.event_date || null } });
    setDraft({ event_date: "", date_text: "", description: "" });
    setAdding(false);
    load();
  }

  return (
    <div className="stack">
      <div className="row">
        <div className="grow muted lead">
          Every suggested event links to the page it came from. Suggestions stay suggestions until you approve them; conflicts are candidates
          for your review, not conclusions.
        </div>
        {canEdit && (
          <>
            <button className="secondary" onClick={() => setAdding(!adding)}>Add event</button>
            <button onClick={() => finish(runJob<Extraction>(`/matters/${matterId}/chronology/generate`, null, setJob))} disabled={busy}>{busy ? "Extracting…" : events.length ? "Re-extract suggestions" : "Extract chronology"}</button>
          </>
        )}
      </div>
      {busy && <JobStatus job={job} />}
      {info && <div className="notice">{info}</div>}

      {adding && (
        <form className="panel row" onSubmit={addEvent}>
          <input type="date" value={draft.event_date} onChange={(e) => setDraft({ ...draft, event_date: e.target.value, date_text: draft.date_text || e.target.value })} style={{ width: 160 }} />
          <input placeholder="Date as written" value={draft.date_text} onChange={(e) => setDraft({ ...draft, date_text: e.target.value })} required style={{ width: 160 }} />
          <input className="grow" placeholder="What happened" value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} required />
          <button>Save</button>
        </form>
      )}

      <div className="panel">
        {events.length === 0 && <Empty title="No events yet"><p>Extract the chronology from the uploaded documents, or add events by hand.</p></Empty>}
        {events.map((e) => (
          <div key={e.id} className={`event ${e.conflict_note ? "conflict" : ""}`}>
            <div>
              <strong>{day(e.event_date) || "Date unknown"}</strong>
              <div className="small muted">{e.date_text}</div>
            </div>
            <div>
              {editing === e.id ? (
                <div className="stack">
                  <input type="date" value={draft.event_date} onChange={(x) => setDraft({ ...draft, event_date: x.target.value })} />
                  <textarea value={draft.description} onChange={(x) => setDraft({ ...draft, description: x.target.value })} />
                  <div className="row">
                    <button onClick={() => patch(e.id, { event_date: draft.event_date || null, description: draft.description })}>Save</button>
                    <button className="ghost" onClick={() => setEditing(null)}>Cancel</button>
                  </div>
                </div>
              ) : (
                <>
                  <div>{e.description}</div>
                  {e.amounts.length > 0 && <div className="small">Amounts: {e.amounts.join(", ")}</div>}
                  {e.actors.length > 0 && <div className="small muted">Involving: {e.actors.join(", ")}</div>}
                  {e.source_quote && <div className="quote">"{e.source_quote}"</div>}
                  <div className="small" style={{ marginTop: 4 }}>
                    {e.document_id ? (
                      <Link href={`/matters/${matterId}/documents/${e.document_id}?page=${e.page_number}&q=${encodeURIComponent((e.source_quote ?? "").slice(0, 200))}`}>
                        Open source, {place(e.document_name, e.page_number)}
                      </Link>
                    ) : (
                      <span className="muted">Manual entry</span>
                    )}
                  </div>
                  {e.conflict_note && <div className="small" style={{ color: "var(--warn)", marginTop: 4 }}>{e.conflict_note}</div>}
                </>
              )}
            </div>
            <div style={{ textAlign: "right" }}>
              <span className={`badge ${e.review_status === "approved" ? "ok" : "warn"}`}>{e.review_status}</span>
              <div className="small muted">{e.origin === "ai" ? "AI-extracted" : e.origin === "rule" ? "rule-extracted" : "manual"}</div>
              {canEdit && editing !== e.id && (
                <div>
                  {canApprove && e.review_status !== "approved" && <button className="ghost" onClick={() => patch(e.id, { review_status: "approved" })}>Approve</button>}
                  <button
                    className="ghost"
                    onClick={() => {
                      setEditing(e.id);
                      setDraft({ event_date: e.event_date ?? "", date_text: e.date_text, description: e.description });
                    }}
                  >
                    Edit
                  </button>
                  {canApprove && <button className="ghost" onClick={() => patch(e.id, { review_status: "rejected" })}>Reject</button>}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
