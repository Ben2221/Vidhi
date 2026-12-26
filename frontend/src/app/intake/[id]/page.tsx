"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import IntakeFields, { toEditing, toForm, type Editing } from "@/components/IntakeFields";
import JobStatus from "@/components/JobStatus";
import Markdown from "@/components/Markdown";
import { useMe } from "@/components/Shell";
import Loading from "@/components/Loading";
import { api, runJob, type ConflictMatch, type Intake, type IntakeItem, type Job } from "@/lib/api";

type Member = { user_id: string; name: string; status: string };

const GROUPS: [IntakeItem["kind"], string][] = [
  ["person", "People"], ["event", "Events"], ["fact", "Other facts"], ["issue", "Questions to consider"], ["missing", "Still missing"],
];

export default function EnquiryPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const me = useMe();
  const canApprove = !!me?.can_approve;
  const [row, setRow] = useState<Intake | null>(null);
  const [form, setForm] = useState<Editing | null>(null);
  const [matches, setMatches] = useState<{ matches: ConflictMatch[]; limits: string } | null>(null);
  const [note, setNote] = useState("");
  const [added, setAdded] = useState({ kind: "fact", text: "" });
  const [team, setTeam] = useState<Member[]>([]);
  const [job, setJob] = useState<Job | undefined>();
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Intake>(`/intakes/${id}`).then(setRow).catch((e) => setError(e.message));
    api<Member[]>("/team/members").then((all) => setTeam(all.filter((m) => m.status === "active"))).catch((e) => setError(e.message));
  }, [id]);

  async function act(path: string, method: string, json?: unknown): Promise<Intake | null> {
    setError(null);
    try {
      const r = await api<Intake>(`/intakes/${id}${path}`, { method, json });
      setRow(r);
      return r;
    } catch (e) {
      setError((e as Error).message);
      return null;
    }
  }

  async function read() {
    setBusy(true);
    setInfo(null);
    setError(null);
    try {
      const r = await runJob<{ items_added: number; notice: string | null }>(`/intakes/${id}/read`, null, setJob);
      setInfo([`${r.items_added} suggestions added.`, r.notice].filter(Boolean).join(" "));
      setRow(await api<Intake>(`/intakes/${id}`));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      setJob(undefined);
    }
  }

  async function checkConflicts() {
    setError(null);
    try {
      setMatches(await api(`/intakes/${id}/conflicts`));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!row) return error ? <div className="error">{error}</div> : <Loading />;
  const live = row.status === "open" || row.status === "approved";
  const canEdit = live && me?.role !== "reviewer";

  return (
    <div className="stack">
      <Link href="/intake" className="small">← All enquiries</Link>
      <div className="row">
        <h1 className="grow">{row.form.client_name}</h1>
        <span className="badge">{row.status}</span>
        {row.matter_id && <Link href={`/matters/${row.matter_id}`}>Open the matter</Link>}
        {live && canApprove && <button className="ghost" onClick={() => confirm("Decline this enquiry? It is then closed.") && act("/decline", "POST")}>Decline</button>}
        <button
          className="ghost"
          onClick={async () => {
            if (!confirm("Delete this enquiry and what the client said?")) return;
            try {
              await api(`/intakes/${id}`, { method: "DELETE" });
              router.replace("/intake");
            } catch (e) {
              setError((e as Error).message);
            }
          }}
        >
          Delete
        </button>
      </div>
      {error && <div className="error">{error}</div>}
      {info && <div className="notice">{info}</div>}

      {form ? (
        <form className="panel stack" onSubmit={async (e) => { e.preventDefault(); if (await act("", "PUT", { form: toForm(form, row.form), client_id: row.client_id, assigned_to: row.assigned_to })) { setForm(null); setMatches(null); } }}>
          <IntakeFields form={form} onChange={setForm} />
          <div className="row"><button>Save</button><button type="button" className="ghost" onClick={() => setForm(null)}>Cancel</button></div>
        </form>
      ) : canEdit && (
        <div className="row">
          <button className="secondary" onClick={() => setForm(toEditing(row.form))}>Edit what was said</button>
          <button onClick={read} disabled={busy}>{busy ? "Reading…" : "Read the statement"}</button>
          <select aria-label="Given to" value={row.assigned_to ?? ""} onChange={(e) => act("", "PUT", { form: row.form, client_id: row.client_id, assigned_to: e.target.value || null })} style={{ width: 200 }}>
            <option value="">Not given to anyone</option>
            {team.map((t) => <option key={t.user_id} value={t.user_id}>Given to {t.name}</option>)}
          </select>
          {busy && <JobStatus job={job} />}
        </div>
      )}

      <div className="panel stack">
        <h2 style={{ marginTop: 0 }}>For review</h2>
        <div className="muted small">Drawn from what the client said. It has not been verified, and it is not advice. Only approved entries go into the report and the matter.</div>
        {GROUPS.map(([kind, heading]) => {
          const items = row.items.filter((x) => x.kind === kind && x.status !== "rejected");
          return items.length > 0 && (
            <div key={kind}>
              <h3>{heading}</h3>
              {items.map((x) => (
                <div key={x.id} className="row" data-testid="item">
                  <div className="grow">
                    {x.date_text && <strong>{x.date_text} </strong>}{x.text}
                    {x.quote && x.quote !== x.text && <div className="quote">&quot;{x.quote}&quot;</div>}
                    {x.checks.map((c) => <div key={c} className="small" style={{ color: "var(--warn)" }}>{c}</div>)}
                  </div>
                  <span className={`badge ${x.status === "approved" ? "ok" : "warn"}`}>{x.status}</span>
                  {canEdit && canApprove && (
                    <>
                      {x.status !== "approved" && <button className="ghost" onClick={() => act(`/items/${x.id}`, "PATCH", { status: "approved" })}>Approve</button>}
                      <button className="ghost" onClick={() => act(`/items/${x.id}`, "PATCH", { status: "rejected" })}>Reject</button>
                    </>
                  )}
                </div>
              ))}
            </div>
          );
        })}
        {canEdit && (
          <form className="row" onSubmit={async (e) => { e.preventDefault(); if (await act("/items", "POST", added)) setAdded({ ...added, text: "" }); }}>
            <select aria-label="Kind" value={added.kind} onChange={(e) => setAdded({ ...added, kind: e.target.value })} style={{ width: 180 }}>
              {GROUPS.map(([k, h]) => <option key={k} value={k}>{h}</option>)}
            </select>
            <input className="grow" aria-label="Entry" value={added.text} onChange={(e) => setAdded({ ...added, text: e.target.value })} required minLength={2} />
            <button className="secondary">Add</button>
          </form>
        )}
      </div>

      {live && (
        <div className="panel stack">
          <div className="row">
            <h2 className="grow" style={{ margin: 0 }}>Conflict check</h2>
            <button className="secondary" onClick={checkConflicts}>Check names</button>
          </div>
          {matches && (
            <>
              {matches.matches.length === 0 && <div>No similar name found.</div>}
              {matches.matches.map((x, i) => (
                <div key={i} className="row">
                  <span className={`badge ${x.adverse ? "bad" : ""}`}>{x.adverse ? "possible conflict" : "already known"}</span>
                  <span>{x.name}: {x.match} name. {x.relation}{" "}
                    {x.matter_id ? <Link href={`/matters/${x.matter_id}`}>{x.matter_title}</Link> : x.matter_title}{x.found && ` (${x.found})`}</span>
                </div>
              ))}
              <div className="muted small">{matches.limits}</div>
            </>
          )}
          {canApprove && row.status === "open" && (
            <>
              <textarea aria-label="Conflict note" placeholder="Conflict note: why the firm can take this matter. Needed when a possible conflict is found." value={note} onChange={(e) => setNote(e.target.value)} />
              <div><button onClick={() => act("/approve", "POST", { conflict_note: note.trim() || null })}>Approve enquiry</button></div>
            </>
          )}
          {row.status === "approved" && canEdit && (
            <div className="row">
              <span className="grow">Approved. Creating the matter copies the client, the parties and every approved entry.</span>
              <button onClick={async () => { const r = await act("/convert", "POST"); if (r?.matter_id) router.push(`/matters/${r.matter_id}`); }}>Create matter</button>
            </div>
          )}
        </div>
      )}

      <details className="panel"><summary>Intake report</summary><Markdown source={row.report} /></details>
    </div>
  );
}
