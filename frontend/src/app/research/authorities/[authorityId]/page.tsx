"use client";

import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import Highlight from "@/components/Highlight";
import Link from "next/link";
import { Statements, ValidationBadge } from "@/components/Grounded";
import JobStatus from "@/components/JobStatus";
import { api, download, runJob, type Job, type Statement, type TreatmentWarning, type Validation } from "@/lib/api";
import { useMe } from "@/components/Shell";

type Authority = {
  id: string;
  title: string;
  citation: string | null;
  authority_type: string;
  court_or_issuer: string | null;
  decision_date: string | null;
  effective_date: string | null;
  publication_date: string | null;
  source_url: string | null;
  retrieved_at: string | null;
  sha256: string;
  version: number;
  is_current: boolean;
};

type Summary = { parts: { key: string; heading: string; statements: Statement[] }[]; truncated: boolean; validation: Validation; disclaimer: string };

type Provision = {
  id: string; number: string; heading: string; effective_from: string | null; effective_to: string | null;
  amendment_note: string | null; amendment_source: string | null;
};

type Detail = {
  provisions: Provision[];
  cites: { citation: string; locator: string; authority_id: string | null; title: string | null }[];
  treatments: { id: string; treatment: string; status: string; quote: string; locator: string; by_id: string; by_title: string; by_citation: string | null; by_date: string | null }[];
  treatment_warning: TreatmentWarning | null;
  summary: Summary | null;
  authority: Authority;
  source: { name: string; attribution: string | null; canonical_url: string | null } | null;
  related_versions: Authority[];
  passages: { id: string; locator: string; page_number: number; text: string }[];
};

function SummaryPanel({ id, initial }: { id: string; initial: Summary | null }) {
  const [summary, setSummary] = useState(initial);
  const [job, setJob] = useState<Job | undefined>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setSummary(initial), [initial]);

  async function make() {
    setBusy(true);
    setError(null);
    try {
      setSummary(await runJob<Summary>(`/research/authorities/${id}/summary`, {}, setJob));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!summary) {
    return (
      <div className="row">
        <button className="secondary" onClick={make} disabled={busy}>Summarise this judgment</button>
        {busy && <JobStatus job={job} />}
        {error && <div className="error">{error}</div>}
      </div>
    );
  }
  return (
    <details className="panel" open>
      <summary><strong>AI summary</strong> <ValidationBadge v={summary.validation} /></summary>
      <div className="stack" style={{ marginTop: 10 }}>
        {summary.truncated && <div className="notice">This judgment is very long. Only its first part was summarised.</div>}
        {summary.parts.filter((p) => p.statements.length > 0).map((p) => (
          <div key={p.key}>
            <h3>{p.heading}</h3>
            <Statements statements={p.statements} matterId={null} />
          </div>
        ))}
        <div className="disclaimer">{summary.disclaimer}</div>
      </div>
    </details>
  );
}

function Provisions({ items, canEdit }: { items: Provision[]; canEdit: boolean }) {
  const [rows, setRows] = useState(items);
  const [edit, setEdit] = useState<Provision | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setRows(items), [items]);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!edit) return;
    try {
      const body = Object.fromEntries((["effective_from", "effective_to", "amendment_note", "amendment_source"] as const).map((k) => [k, edit[k] || null]));
      const p = await api<Provision>(`/corpus/provisions/${edit.id}`, { method: "PATCH", json: body });
      setRows((r) => r.map((x) => (x.id === p.id ? p : x)));
      setEdit(null);
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <details className="panel">
      <summary><strong>Provisions ({rows.length})</strong></summary>
      <table style={{ marginTop: 10 }}>
        <thead><tr><th>No.</th><th>Heading</th><th>In force</th>{canEdit && <th />}</tr></thead>
        <tbody>
          {rows.map((p) => (
            <tr key={p.id}>
              <td className="mono">{p.number}</td>
              <td>{p.heading}{p.amendment_note && <div className="small muted">{p.amendment_note}</div>}</td>
              <td className="small" title={p.amendment_source ?? undefined}>
                {p.effective_from || p.effective_to ? `${p.effective_from ?? "start not recorded"} to ${p.effective_to ?? "date"}` : <span className="muted">not recorded</span>}
              </td>
              {canEdit && <td><button className="ghost" onClick={() => setEdit(p)}>Edit</button></td>}
            </tr>
          ))}
        </tbody>
      </table>
      {edit && (
        <form className="stack" onSubmit={save} style={{ marginTop: 12 }}>
          <strong>{edit.number}. {edit.heading}</strong>
          <div className="grid2">
            <label>In force from<input type="date" value={edit.effective_from ?? ""} onChange={(e) => setEdit({ ...edit, effective_from: e.target.value })} /></label>
            <label>In force until<input type="date" value={edit.effective_to ?? ""} onChange={(e) => setEdit({ ...edit, effective_to: e.target.value })} /></label>
            <label>Amending Act or notification (source)<input value={edit.amendment_source ?? ""} onChange={(e) => setEdit({ ...edit, amendment_source: e.target.value })} /></label>
            <label>Note<input value={edit.amendment_note ?? ""} onChange={(e) => setEdit({ ...edit, amendment_note: e.target.value })} /></label>
          </div>
          {error && <div className="error">{error}</div>}
          <div className="row"><button>Save</button><button type="button" className="ghost" onClick={() => setEdit(null)}>Cancel</button></div>
        </form>
      )}
    </details>
  );
}

function AuthorityView() {
  const { authorityId } = useParams<{ authorityId: string }>();
  const q = useSearchParams().get("q") ?? "";
  const [d, setD] = useState<Detail | null>(null);
  const me = useMe();

  useEffect(() => {
    api<Detail>(`/corpus/authorities/${authorityId}`).then(setD);
  }, [authorityId]);
  useEffect(() => {
    document.querySelector("mark")?.scrollIntoView({ block: "center" });
  }, [d]);

  if (!d) return <div className="muted">Loading…</div>;
  const a = d.authority;
  return (
    <div className="stack">
      <div className="row">
        <div className="grow">
          <h1>{a.title}</h1>
          <div className="muted">
            <span className="mono">{a.citation ?? "citation unknown"}</span> · {a.court_or_issuer ?? "issuer unknown"} · {a.authority_type}
          </div>
        </div>
        <button className="secondary" onClick={() => download(`/corpus/authorities/${a.id}/original`, `${a.title}.pdf`, true)}>Official copy as ingested</button>
      </div>
      <div className="panel small grid2">
        <div>Decision date: {a.decision_date ?? "unknown"}</div>
        <div>Effective date: {a.effective_date ?? "unknown"}</div>
        <div>Publication date: {a.publication_date ?? "unknown"}</div>
        <div>Retrieved: {a.retrieved_at ? new Date(a.retrieved_at).toLocaleString() : "unknown"}</div>
        <div>Version {a.version} {a.is_current ? <span className="badge ok">current</span> : <span className="badge warn">superseded</span>}</div>
        <div>Source: {d.source?.name}{a.source_url && <> · <a href={a.source_url} target="_blank" rel="noreferrer noopener">source URL</a></>}</div>
        {d.source?.attribution && <div>Attribution: {d.source.attribution}</div>}
        <div className="mono">SHA-256 {a.sha256.slice(0, 24)}…</div>
      </div>
      {d.related_versions.length > 0 && (
        <div className="notice">
          Other versions:{" "}
          {d.related_versions.map((v) => (
            <a key={v.id} href={`/research/authorities/${v.id}`} style={{ marginRight: 8 }}>
              v{v.version} ({v.is_current ? "current" : "superseded"})
            </a>
          ))}
        </div>
      )}
      {d.treatment_warning && (
        <div className={d.treatment_warning.status === "verified" ? "error" : "notice"}>
          {d.treatment_warning.text}. <Link href={`/research/authorities/${d.treatment_warning.by_id}`}>Open that judgment</Link>
        </div>
      )}
      {a.authority_type === "judgment" && <SummaryPanel id={a.id} initial={d.summary} />}
      {d.provisions.length > 0 && <Provisions items={d.provisions} canEdit={!!me?.is_platform_admin} />}
      {(d.treatments.length > 0 || d.cites.length > 0) && (
        <details className="panel">
          <summary><strong>Connected judgments</strong></summary>
          {d.treatments.length > 0 && <h3>Later treatment in this corpus</h3>}
          {d.treatments.map((t) => (
            <div key={t.id} className="statement" style={{ marginBottom: 8 }}>
              <div className="row small">
                <span className="badge">{t.treatment}</span>
                <span className={`badge ${t.status === "verified" ? "ok" : "warn"}`}>{t.status === "verified" ? "checked by a person" : "found by rule, not checked"}</span>
                <Link href={`/research/authorities/${t.by_id}?q=${encodeURIComponent(t.quote.slice(0, 200))}`}>{t.by_title}</Link>
                <span className="muted">{t.by_citation} {t.by_date} {t.locator}</span>
              </div>
              <div className="quote">{t.quote}</div>
            </div>
          ))}
          {d.cites.length > 0 && <h3>Cases this document cites</h3>}
          <ul className="small">
            {d.cites.map((c) => (
              <li key={c.citation}>
                <span className="mono">{c.citation}</span> at {c.locator} {c.authority_id ? <Link href={`/research/authorities/${c.authority_id}`}>{c.title}</Link> : <span className="muted">(not in this corpus)</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
      <div className="pagetext">
        {d.passages.map((p) => (
          <div key={p.id} style={{ marginBottom: 14 }}>
            <span className="mono muted">[{p.locator}]</span> <Highlight text={p.text} query={q} />
          </div>
        ))}
      </div>
    </div>
  );
}

export default function AuthorityPage() {
  return (
    <Suspense fallback={<div className="muted">Loading…</div>}>
      <AuthorityView />
    </Suspense>
  );
}
