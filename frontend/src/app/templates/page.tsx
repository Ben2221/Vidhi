"use client";

import { useCallback, useEffect, useState } from "react";
import { useMe } from "@/components/Shell";
import { api, type Template } from "@/lib/api";

const FIELDS: [string, string][] = [
  ["{{court}}  {{case_number}}  {{matter}}", "from the matter"],
  ["{{claimants}}  {{defendants}}", "parties, by their role in the matter"],
  ["{{advocate}}  {{firm}}  {{today}}", "you, your chambers and today's date"],
  ["{{ask: Reliefs sought}}", "a detail you are asked for; left visible if you do not give it"],
  ["{{facts: what to cover}}", "paragraphs written from approved facts, on a line of its own"],
  ["{{write: what to cover}}", "paragraphs written from approved facts and chosen authorities, on a line of its own"],
  ["{{dates}}", "table of approved events, on a line of its own"],
];

export default function TemplatesPage() {
  const canChange = !!useMe()?.can_approve;
  const [templates, setTemplates] = useState<Template[]>([]);
  const [open, setOpen] = useState<Template | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api<Template[]>("/templates").then(setTemplates).catch((e) => setError(e.message)), []);
  useEffect(() => {
    load();
  }, [load]);

  async function act(work: () => Promise<unknown>) {
    setError(null);
    try {
      await work();
      setOpen(null);
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const save = (t: Template) =>
    act(() => api(t.id ? `/templates/${t.id}` : "/templates", { method: t.id ? "PUT" : "POST", json: { kind: t.kind, name: t.name, body: t.body } }));

  return (
    <div className="stack">
      <h1>Templates</h1>
      <div className="muted">
        The built-in templates give structure only and have not been reviewed by an advocate. Copy one to make your chambers&apos; own version.
      </div>
      {error && <div className="error">{error}</div>}
      <div className="panel">
        <table>
          <tbody>
            {templates.map((t) => (
              <tr key={t.id ?? t.kind}>
                <td>{t.name}</td>
                <td><span className={`badge ${t.built_in ? "" : "ok"}`}>{t.built_in ? "built in" : "your template"}</span></td>
                <td style={{ textAlign: "right" }}>
                  <button className="ghost" onClick={() => setOpen(t)}>{t.built_in || !canChange ? "View" : "Edit"}</button>
                  {canChange && t.built_in && <button className="ghost" onClick={() => setOpen({ ...t, id: null, built_in: false, name: `Our ${t.name.toLowerCase()}` })}>Copy</button>}
                  {canChange && !t.built_in && <button className="ghost danger" onClick={() => confirm(`Delete "${t.name}"?`) && act(() => api(`/templates/${t.id}`, { method: "DELETE" }))}>Delete</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {open && (
        <form className="panel stack" onSubmit={(e) => { e.preventDefault(); save(open); }}>
          <label>
            Name
            <input value={open.name} onChange={(e) => setOpen({ ...open, name: e.target.value })} readOnly={open.built_in || !canChange} required minLength={2} />
          </label>
          <label>
            Text
            <textarea value={open.body} onChange={(e) => setOpen({ ...open, body: e.target.value })} readOnly={open.built_in || !canChange} style={{ minHeight: 420 }} />
          </label>
          <details>
            <summary className="muted">Fields you can use</summary>
            <table><tbody>{FIELDS.map(([f, what]) => <tr key={f}><td><code>{f}</code></td><td>{what}</td></tr>)}</tbody></table>
          </details>
          <div className="row">
            {!open.built_in && canChange && <button>Save template</button>}
            <button type="button" className="ghost" onClick={() => setOpen(null)}>Close</button>
          </div>
        </form>
      )}
    </div>
  );
}
