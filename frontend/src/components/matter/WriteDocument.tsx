"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import JobStatus from "@/components/JobStatus";
import { api, runJob, type Job, type Source, type Template } from "@/lib/api";

const keyOf = (t: Template) => t.id ?? t.kind;

/** A document from a template, the approved facts and the authorities chosen here. */
export default function WriteDocument({ matterId }: { matterId: string }) {
  const router = useRouter();
  const [templates, setTemplates] = useState<Template[]>([]);
  const [key, setKey] = useState("legal_notice");
  const [actingFor, setActingFor] = useState("");
  const [details, setDetails] = useState<Record<string, string>>({});
  const [instructions, setInstructions] = useState("");
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<Source[] | null>(null);
  const [chosen, setChosen] = useState<Record<string, string>>({});
  const [job, setJob] = useState<Job | undefined>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Template[]>("/templates").then(setTemplates).catch((e) => setError(e.message));
  }, []);
  const template = templates.find((t) => keyOf(t) === key);

  async function search() {
    setError(null);
    try {
      const r = await api<Source[]>(`/research/search?q=${encodeURIComponent(query)}&k=15`);
      setFound(r.filter((s, i, all) => s.authority_id && all.findIndex((x) => x.authority_id === s.authority_id) === i));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function write() {
    if (!template) return;
    setBusy(true);
    setError(null);
    try {
      const asked = Object.fromEntries(template.asks.filter((a) => details[a]?.trim()).map((a) => [a, details[a]]));
      const body = { kind: template.kind, template_id: template.id, acting_for: actingFor, details: asked, instructions: instructions.trim() || null, authority_ids: Object.keys(chosen) };
      const r = await runJob<{ draft_id: string }>(`/matters/${matterId}/documents/write`, body, setJob);
      router.push(`/drafts/${r.draft_id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="panel stack">
      <div className="row">
        <h3 className="grow" style={{ margin: 0 }}>Write a document</h3>
        <Link href="/templates" className="small">Manage templates</Link>
      </div>
      <div className="muted small">
        Uses only facts and events you have approved, your instructions, and the authorities you choose. Anything that is missing is marked
        &quot;TO FILL&quot;. The built-in templates give structure only and have not been reviewed by an advocate.
      </div>
      <div className="grid2">
        <div>
          <label htmlFor="template">Document</label>
          <select id="template" value={key} onChange={(e) => setKey(e.target.value)}>
            {templates.map((t) => <option key={keyOf(t)} value={keyOf(t)}>{t.name}{t.built_in ? "" : " (your template)"}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="acting">You act for</label>
          <select id="acting" value={actingFor} onChange={(e) => setActingFor(e.target.value)}>
            <option value="">Not stated</option>
            <option value="claimant">The plaintiff, petitioner or claimant</option>
            <option value="defendant">The defendant or respondent</option>
          </select>
        </div>
      </div>
      {template && template.asks.length > 0 && (
        <details>
          <summary className="muted">Details only you know ({template.asks.length}, all optional)</summary>
          <div className="stack" style={{ marginTop: 8 }}>
            {template.asks.map((a) => (
              <label key={a}>
                {a}
                <input value={details[a] ?? ""} onChange={(e) => setDetails({ ...details, [a]: e.target.value })} />
              </label>
            ))}
          </div>
        </details>
      )}
      <details>
        <summary className="muted">Authorities to rely on ({Object.keys(chosen).length})</summary>
        <form className="row" style={{ marginTop: 8 }} onSubmit={(e) => { e.preventDefault(); search(); }}>
          <input className="grow" aria-label="Find authorities" placeholder="Name, citation or subject" value={query} onChange={(e) => setQuery(e.target.value)} minLength={2} required />
          <button className="secondary">Find</button>
        </form>
        {found?.length === 0 && <div className="muted">Nothing in the corpus matches.</div>}
        {(found ?? []).filter((s) => !chosen[s.authority_id!]).map((s) => (
          <div key={s.authority_id} className="row small">
            <span className="grow">
              {s.title} {s.citation && <span className="muted">{s.citation}</span>}
              {s.treatment_warning && <span className="badge warn">{s.treatment_warning.text}</span>}
            </span>
            <button className="ghost" onClick={() => setChosen({ ...chosen, [s.authority_id!]: s.title ?? "" })} disabled={Object.keys(chosen).length >= 12}>Use</button>
          </div>
        ))}
        {Object.entries(chosen).map(([id, title]) => (
          <div key={id} className="row small">
            <span className="grow"><span className="badge ok">chosen</span> {title}</span>
            <button className="ghost danger" onClick={() => setChosen(Object.fromEntries(Object.entries(chosen).filter(([k]) => k !== id)))}>Remove</button>
          </div>
        ))}
      </details>
      <textarea aria-label="Instructions" placeholder="Instructions, optional: points to make, tone, what to leave out. Facts you state here are cited as your instructions." value={instructions} onChange={(e) => setInstructions(e.target.value)} maxLength={8000} />
      {error && <div className="error">{error}</div>}
      <div>
        <button onClick={write} disabled={busy || !template}>{busy ? "Writing…" : "Write draft"}</button>
      </div>
      {busy && <JobStatus job={job} />}
    </div>
  );
}
