"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import JobStatus from "@/components/JobStatus";
import { useMe } from "@/components/Shell";
import Empty from "@/components/Empty";
import { api, follow, place, runJob, type Doc, type Draft, type EvidenceLink, type Finding, type Job, type Matrix } from "@/lib/api";

type Outcome = {
  facts_created?: number;
  facts_dropped_unverified?: number;
  links_created?: number;
  links_dropped_unverified?: number;
  created?: number;
  dropped_unverified?: number;
  mode: string;
  notice: string | null;
};

const SIDES: Record<string, string> = { claimant: "Claimant's side", defendant: "Defendant's side", other: "Someone else", unknown: "Side not known" };
const KINDS: Record<string, string> = { allegation: "Allegation", admission: "Admission", denial: "Denial", fact: "Fact" };
const ORIGIN: Record<string, string> = { ai: "AI-extracted", rule: "rule-extracted", manual: "manual" };
const JOBS = ["facts", "evidence_map", "statement_comparison"];

function told(r: Outcome): string {
  const made = r.facts_created ?? r.links_created ?? r.created ?? 0;
  const what = r.facts_created != null ? "facts" : r.links_created != null ? "links" : "points";
  const dropped = r.facts_dropped_unverified ?? r.links_dropped_unverified ?? r.dropped_unverified ?? 0;
  return (
    `${made} new ${what} suggested (${r.mode === "ai" ? "AI" : "rule-based"}).` +
    (dropped ? ` ${dropped} discarded because the quote could not be found in the source.` : "") +
    (r.notice ? ` ${r.notice}` : "")
  );
}

export default function EvidenceTab({ matterId, canEdit }: { matterId: string; canEdit: boolean }) {
  const canApprove = !!useMe()?.can_approve;
  const router = useRouter();
  const [matrix, setMatrix] = useState<Matrix | null>(null);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [chosen, setChosen] = useState<string[]>([]);
  const [topic, setTopic] = useState("");
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<Job | undefined>();
  const [info, setInfo] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState({ text: "", kind: "fact", side: "unknown" });
  const [editing, setEditing] = useState<string | null>(null);
  const [linking, setLinking] = useState<string | null>(null);
  const [link, setLink] = useState({ document_id: "", page_number: "1", quote: "", relation: "supports" });

  const base = `/matters/${matterId}`;
  const load = useCallback(async () => {
    try {
      const [m, f, d] = await Promise.all([api<Matrix>(`${base}/evidence/matrix`), api<Finding[]>(`${base}/findings`), api<Doc[]>(`${base}/documents`)]);
      setMatrix(m);
      setFindings(f);
      setDocs(d.filter((x) => x.status === "ready"));
    } catch (e) {
      setInfo((e as Error).message);
    }
  }, [base]);
  useEffect(() => {
    load();
  }, [load]);

  // Pick up work that is still running after the page was reloaded.
  useEffect(() => {
    if (!canEdit) return;
    api<Job[]>(`${base}/jobs`).then((jobs) => {
      const running = jobs.find((j) => JOBS.includes(j.kind));
      if (running) finish(follow(running as Job<Outcome>, setJob));
    }).catch(() => undefined);
  }, [base, canEdit]); // eslint-disable-line react-hooks/exhaustive-deps

  async function finish(work: Promise<Outcome>) {
    setBusy(true);
    setInfo(null);
    try {
      setInfo(told(await work));
      await load();
    } catch (e) {
      setInfo((e as Error).message);
    } finally {
      setBusy(false);
      setJob(undefined);
    }
  }
  const run = (path: string, body: unknown = null) => finish(runJob<Outcome>(`${base}${path}`, body, setJob));

  /** Save one change and reload; the error, if any, is shown above the list. */
  async function save(path: string, method: string, json?: unknown): Promise<boolean> {
    setInfo(null);
    try {
      await api(`${base}${path}`, { method, json });
      await load();
      return true;
    } catch (e) {
      setInfo((e as Error).message);
      return false;
    }
  }

  async function submitFact(e: React.FormEvent) {
    e.preventDefault();
    const done = editing ? await save(`/facts/${editing}`, "PATCH", draft) : await save("/facts", "POST", draft);
    if (!done) return;
    setAdding(false);
    setEditing(null);
    setDraft({ text: "", kind: "fact", side: "unknown" });
  }

  async function submitLink(e: React.FormEvent) {
    e.preventDefault();
    if (await save("/evidence/links", "POST", { ...link, page_number: Number(link.page_number), fact_id: linking })) {
      setLinking(null);
      setLink({ ...link, quote: "" });
    }
  }

  async function exportMatrix() {
    try {
      router.push(`/drafts/${(await api<Draft>(`${base}/evidence/matrix/draft`, { method: "POST" })).id}`);
    } catch (e) {
      setInfo((e as Error).message);
    }
  }

  const source = (docId: string, name: string | null | undefined, page: number | null | undefined, quote: string) => (
    <Link href={`/matters/${matterId}/documents/${docId}?page=${page}&q=${encodeURIComponent(quote.slice(0, 200))}`}>
      {name ?? "Document"}, {place(name, page)}
    </Link>
  );
  const nameOf = (id: string) => docs.find((d) => d.id === id)?.filename;

  const decide = (path: string, status: string) =>
    canEdit && canApprove && (
      <>
        {status !== "approved" && <button className="ghost" onClick={() => save(path, "PATCH", { review_status: "approved" })}>Approve</button>}
        {status !== "rejected" && <button className="ghost" onClick={() => save(path, "PATCH", { review_status: "rejected" })}>Reject</button>}
      </>
    );

  const factForm = (
    <form className="panel stack" onSubmit={submitFact}>
      <textarea aria-label="Fact" placeholder="One fact, as a party or a document states it" value={draft.text} onChange={(e) => setDraft({ ...draft, text: e.target.value })} required minLength={5} />
      <div className="row">
        <select aria-label="Kind" value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value })}>
          {Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select aria-label="Stated by" value={draft.side} onChange={(e) => setDraft({ ...draft, side: e.target.value })}>
          {Object.entries(SIDES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <button>Save fact</button>
        <button type="button" className="ghost" onClick={() => { setAdding(false); setEditing(null); }}>Cancel</button>
      </div>
    </form>
  );

  const linkRow = (l: EvidenceLink) => (
    <div key={l.id} style={{ marginTop: 6 }}>
      <span className={`badge ${l.relation === "supports" ? "ok" : l.relation === "contradicts" ? "bad" : ""}`}>{l.relation}</span>{" "}
      {source(l.document_id, nameOf(l.document_id), l.page_number, l.quote)}{" "}
      <span className="small muted">{ORIGIN[l.origin]}, {l.review_status}</span> {decide(`/evidence/links/${l.id}`, l.review_status)}
      <div className="quote">&quot;{l.quote}&quot;</div>
      {l.explanation && <div className="small muted">{l.explanation}</div>}
    </div>
  );

  const factRow = ({ fact: f, links, state, gap }: Matrix["rows"][number]) => (
    <div key={f.id} className="event" data-testid="fact">
      <div>
        <strong>{KINDS[f.kind]}</strong>
        <div className="small muted">{SIDES[f.side]}</div>
        <span className={`badge ${gap ? "warn" : ""}`}>{state}</span>
      </div>
      <div>
        {editing === f.id ? factForm : <div>{f.text}</div>}
        {f.checks.map((c) => <div key={c} className="small" style={{ color: "var(--warn)" }}>{c}</div>)}
        {f.document_id && <div className="small">Stated in {source(f.document_id, f.document_name, f.page_number, f.source_quote ?? "")}</div>}
        {links.filter((l) => l.review_status !== "rejected").map(linkRow)}
        {linking === f.id && (
          <form className="panel stack" onSubmit={submitLink}>
            <div className="row">
              <select aria-label="Document" value={link.document_id} onChange={(e) => setLink({ ...link, document_id: e.target.value })} required>
                <option value="">Choose a document</option>
                {docs.map((d) => <option key={d.id} value={d.id}>{d.filename}</option>)}
              </select>
              <input aria-label="Page" type="number" min={1} value={link.page_number} onChange={(e) => setLink({ ...link, page_number: e.target.value })} style={{ width: 80 }} />
              <select aria-label="Relation" value={link.relation} onChange={(e) => setLink({ ...link, relation: e.target.value })}>
                {["supports", "contradicts", "mentions"].map((r) => <option key={r}>{r}</option>)}
              </select>
            </div>
            <input aria-label="Quotation" placeholder="Exact words from that page" value={link.quote} onChange={(e) => setLink({ ...link, quote: e.target.value })} required minLength={8} />
            <div className="row">
              <button>Save link</button>
              <button type="button" className="ghost" onClick={() => setLinking(null)}>Cancel</button>
            </div>
          </form>
        )}
      </div>
      <div style={{ textAlign: "right" }}>
        <span className={`badge ${f.review_status === "approved" ? "ok" : "warn"}`}>{f.review_status}</span>
        <div className="small muted">{ORIGIN[f.origin]}</div>
        {decide(`/facts/${f.id}`, f.review_status)}
        {canEdit && (
          <>
            <button className="ghost" onClick={() => { setAdding(false); setEditing(f.id); setDraft({ text: f.text, kind: f.kind, side: f.side }); }}>Edit</button>
            <button className="ghost" onClick={() => setLinking(f.id)}>Add evidence</button>
          </>
        )}
      </div>
    </div>
  );

  const rows = matrix?.rows ?? [];
  const gaps = rows.filter((r) => r.gap).length;
  const open = findings.filter((f) => f.review_status !== "rejected");

  return (
    <div className="stack">
      <div className="row">
        <div className="grow muted lead">
          What each side says, and which document supports or contradicts it. Listing a fact does not mean that it is true. Suggestions stay
          suggestions until you approve them.
        </div>
        {canEdit && (
          <>
            <button className="secondary" onClick={() => { setEditing(null); setDraft({ text: "", kind: "fact", side: "unknown" }); setAdding(!adding); }}>Add fact</button>
            <button className={rows.length ? "secondary" : ""} onClick={() => run("/facts/generate")} disabled={busy}>Find facts</button>
            <button className={rows.length ? "" : "secondary"} onClick={() => run("/evidence/map")} disabled={busy || rows.length === 0}>Link evidence</button>
            <button className="secondary" onClick={exportMatrix} disabled={rows.length === 0}>Matrix as draft</button>
          </>
        )}
      </div>
      {busy && <JobStatus job={job} />}
      {info && <div className="notice">{info}</div>}
      {adding && factForm}

      <div className="panel">
        <h2>Facts and evidence</h2>
        {rows.length === 0 && <Empty title="No facts yet"><p>Find facts in the pleadings and letters of this matter, or add one yourself.</p></Empty>}
        {gaps > 0 && <div className="notice">{gaps} of {rows.length} have no linked support yet. That may mean a document is missing, or only that it has not been linked.</div>}
        {rows.map(factRow)}
      </div>

      <div className="panel stack">
        <h2>Compare statements</h2>
        <div className="muted">Differences between documents, and documents that are mentioned but not in this matter. These are points for you to check, not findings against anyone.</div>
        {canEdit && (
          <form className="stack" onSubmit={(e) => { e.preventDefault(); run("/statements/compare", { document_ids: chosen, topic: topic.trim() || null }); }}>
            <div className="row">
              {docs.map((d) => (
                <label key={d.id} className="row" style={{ gap: 6 }}>
                  <input type="checkbox" style={{ width: "auto" }} checked={chosen.includes(d.id)} disabled={!chosen.includes(d.id) && chosen.length >= 8}
                    onChange={(e) => setChosen(e.target.checked ? [...chosen, d.id] : chosen.filter((x) => x !== d.id))} />
                  {d.filename}
                </label>
              ))}
            </div>
            <div className="row">
              <input className="grow" aria-label="Topic" placeholder="Topic, optional: e.g. date of the second delivery" value={topic} onChange={(e) => setTopic(e.target.value)} />
              <button disabled={busy || chosen.length === 0}>Compare</button>
            </div>
          </form>
        )}
        {open.map((f) => (
          <div key={f.id} className="event" data-testid="finding">
            <div><strong>{f.kind === "missing" ? "May be missing" : "Possible difference"}</strong></div>
            <div>
              <div>{f.text}</div>
              {f.checks.map((c) => <div key={c} className="small" style={{ color: "var(--warn)" }}>{c}</div>)}
              {f.citations.map((c, i) => (
                <div key={i} className="small" style={{ marginTop: 4 }}>
                  {source(c.document_id, c.filename, c.page_number, c.quote)}
                  <div className="quote">&quot;{c.quote}&quot;</div>
                </div>
              ))}
            </div>
            <div style={{ textAlign: "right" }}>
              <span className={`badge ${f.review_status === "approved" ? "ok" : "warn"}`}>{f.review_status}</span>
              <div className="small muted">{ORIGIN[f.origin]}</div>
              {decide(`/findings/${f.id}`, f.review_status)}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
