"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import CitationCheck from "@/components/CitationCheck";
import { Sources, Statements, ValidationBadge } from "@/components/Grounded";
import JobStatus from "@/components/JobStatus";
import { api, runJob, type Job, type Source, type Statement, type Validation } from "@/lib/api";

type Note = {
  draft_id: string;
  title: string;
  status: string;
  issues: { issue: string; statements: Statement[] }[];
  contrary_or_limiting: Statement[];
  gaps: string[];
  sources: Source[];
  validation: Validation;
  provider: string;
  notice: string | null;
  disclaimer: string;
};

type Hit = Source & { authority_type: string; decision_date?: string; effective_date?: string };

type Coverage = { total: number; last_added: string | null; sources: string[]; groups: { type: string; court_or_issuer: string | null; count: number; from: string | null; to: string | null }[] };

/** What the corpus holds, shown before anyone reads meaning into an empty result. */
function CoverageLine() {
  const [c, setC] = useState<Coverage | null>(null);
  useEffect(() => {
    api<Coverage>("/research/coverage").then(setC).catch(() => undefined);
  }, []);
  if (!c) return null;
  if (!c.total) return <div className="notice">The corpus is empty. A platform administrator adds Acts and judgments under Administration.</div>;
  return (
    <details className="muted small">
      <summary>
        Covers {c.total} {c.total === 1 ? "document" : "documents"} from {c.sources.join(", ")}
        {c.last_added && `, last added to on ${new Date(c.last_added).toLocaleDateString("en-IN")}`}. It is not a complete collection of the law.
      </summary>
      <ul>
        {c.groups.map((g, i) => (
          <li key={i}>
            {g.court_or_issuer ?? "Issuer not recorded"}: {g.count} {g.type}{g.count === 1 ? "" : "s"}{g.from && `, dated ${g.from} to ${g.to}`}
          </li>
        ))}
      </ul>
    </details>
  );
}

export default function ResearchPanel({ matterId }: { matterId: string | null }) {
  const [q, setQ] = useState("");
  const [filters, setFilters] = useState({ authority_type: "", court: "", date_from: "", date_to: "", as_of: "" });
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [note, setNote] = useState<Note | null>(null);
  const [busy, setBusy] = useState<"" | "search" | "note" | "compare">("");
  const [job, setJob] = useState<Job | undefined>();
  const [error, setError] = useState<string | null>(null);
  const [chosen, setChosen] = useState<Record<string, string>>({});
  const router = useRouter();

  const params = () => {
    const p = new URLSearchParams({ q });
    Object.entries(filters).forEach(([k, v]) => v && p.set(k, v));
    return p;
  };

  async function search(e: React.FormEvent) {
    e.preventDefault();
    if (q.trim().length < 2) return;
    setBusy("search");
    setError(null);
    try {
      setHits(await api<Hit[]>(`/research/search?${params()}`));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy("");
    }
  }

  async function makeNote() {
    if (q.trim().length < 3) return;
    setBusy("note");
    setError(null);
    try {
      const body = { question: q, matter_id: matterId, ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) };
      setNote(await runJob<Note>("/research/notes", body, setJob));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy("");
    }
  }

  async function compare() {
    setBusy("compare");
    setError(null);
    try {
      const r = await runJob<{ draft_id: string }>("/research/compare", { authority_ids: Object.keys(chosen), question: q, matter_id: matterId }, setJob);
      router.push(`/drafts/${r.draft_id}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy("");
    }
  }

  const picks = Object.keys(chosen).length;
  return (
    <div className="stack">
      <CoverageLine />
      <form className="panel stack" onSubmit={search}>
        <label>
          Search the curated corpus of Acts and judgments{matterId ? " (research notes also draw on this matter's documents)" : ""}. Exact
          citations and phrases work.
        </label>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. interest on delayed payment to MSME supplier" />
        <div className="row">
          <select value={filters.authority_type} onChange={(e) => setFilters({ ...filters, authority_type: e.target.value })} style={{ width: 160 }}>
            <option value="">All types</option>
            <option value="act">Acts</option>
            <option value="judgment">Judgments</option>
            <option value="rule">Rules</option>
            <option value="notification">Notifications</option>
          </select>
          <input placeholder="Court / issuer" value={filters.court} onChange={(e) => setFilters({ ...filters, court: e.target.value })} style={{ width: 200 }} />
          <label style={{ margin: 0 }}>Dated from</label>
          <input type="date" value={filters.date_from} onChange={(e) => setFilters({ ...filters, date_from: e.target.value })} style={{ width: 150 }} />
          <label style={{ margin: 0 }}>to</label>
          <input type="date" value={filters.date_to} onChange={(e) => setFilters({ ...filters, date_to: e.target.value })} style={{ width: 150 }} />
          <label style={{ margin: 0 }} title="Use the version of each Act, rule or notification in force on this date">Law as on</label>
          <input type="date" value={filters.as_of} onChange={(e) => setFilters({ ...filters, as_of: e.target.value })} style={{ width: 150 }} />
        </div>
        <div className="row">
          <button disabled={!!busy}>{busy === "search" ? "Searching…" : "Search passages"}</button>
          <button type="button" className="secondary" disabled={!!busy} onClick={makeNote}>
            {busy === "note" ? "Preparing note…" : "Prepare research note"}
          </button>
        </div>
      </form>
      {(busy === "note" || busy === "compare") && <JobStatus job={job} />}
      {error && <div className="error">{error}</div>}

      <CitationCheck />

      {note && (
        <div className="panel stack">
          <div className="row">
            <h2 className="grow" style={{ margin: 0 }}>{note.title}</h2>
            <ValidationBadge v={note.validation} />
            <Link href={`/drafts/${note.draft_id}`}>Open draft to edit / approve</Link>
          </div>
          {note.notice && <div className="notice">{note.notice}</div>}
          {note.issues.map((iss, i) => (
            <div key={i}>
              <h3>{iss.issue}</h3>
              <Statements statements={iss.statements} matterId={matterId} />
            </div>
          ))}
          {note.contrary_or_limiting.length > 0 && (
            <div>
              <h3>Contrary or limiting material</h3>
              <Statements statements={note.contrary_or_limiting} matterId={matterId} />
            </div>
          )}
          {note.gaps.length > 0 && (
            <div>
              <h3>Gaps and further research</h3>
              <ul>{note.gaps.map((g, i) => <li key={i}>{g}</li>)}</ul>
            </div>
          )}
          <Sources sources={note.sources} matterId={matterId} />
          <div className="disclaimer">{note.disclaimer}</div>
        </div>
      )}

      {hits && (
        <div className="panel stack">
          <div className="row">
            <strong className="grow">{hits.length} passages</strong>
            {picks > 0 && (
              <button className="secondary" disabled={picks < 2 || picks > 4 || !!busy || q.trim().length < 3} onClick={compare}>
                {picks < 2 ? "Tick another judgment to compare" : picks > 4 ? "Choose at most four" : `Compare ${picks} judgments on this question`}
              </button>
            )}
          </div>
          {hits.length === 0 && <div className="muted">Nothing in the curated corpus matched. The corpus is deliberately limited; absence here is not absence in law.</div>}
          {hits.map((h, i) => (
            <div key={i} className="source">
              <div className="row small">
                <Link href={`/research/authorities/${h.authority_id}?q=${encodeURIComponent(q)}`}>
                  <strong>{h.title}</strong>
                </Link>
                <span className="mono">{h.citation ?? "citation unknown"}</span>
                <span className="muted">
                  {h.court_or_issuer} · {h.decision_date ?? h.effective_date ?? "date unknown"} · {h.locator} · v{h.version}
                </span>
                <span className="badge">{h.authority_type}</span>
                {h.treatment_warning && (
                  <span className={`badge ${h.treatment_warning.status === "verified" ? "bad" : "warn"}`}>{h.treatment_warning.text}</span>
                )}
                {h.authority_type === "judgment" && (
                  <label style={{ display: "flex", gap: 4, alignItems: "center", margin: 0 }}>
                    <input type="checkbox" style={{ width: "auto" }} checked={!!chosen[h.authority_id!]} onChange={(e) => {
                      const { [h.authority_id!]: _, ...rest } = chosen;
                      setChosen(e.target.checked ? { ...rest, [h.authority_id!]: h.title! } : rest);
                    }} />
                    compare
                  </label>
                )}
                {h.superseded && <span className="badge warn">replaced by a later version</span>}
              </div>
              <div className="text">{h.text}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
