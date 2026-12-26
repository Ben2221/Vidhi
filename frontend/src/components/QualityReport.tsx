"use client";

import { useEffect, useState } from "react";
import Loading from "@/components/Loading";
import { api } from "@/lib/api";

type Workflow = { runs: number; without_model: number; marked_useful: number; marked_wrong: number; citations_total: number; citations_verified: number; unsupported_statements: number; statements_to_check: number };
type Report = {
  days: number;
  suggestions: Record<string, { suggested: number; approved: number; rejected: number }>;
  workflows: Record<string, Workflow>;
  drafts: { written: number; edited: number; approved: number };
};

export default function QualityReport() {
  const [days, setDays] = useState(90);
  const [r, setR] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<Report>(`/admin/quality?days=${days}`).then(setR).catch((x) => setError(x.message));
  }, [days]);
  if (error) return <div className="error">{error}</div>;
  if (!r) return <Loading />;
  return (
    <div className="stack">
      <div className="notice">
        These counts show what people accepted, not whether it was right. A missed fact appears nowhere here. Ask the advocates who did the work.
      </div>
      <div>
        <label htmlFor="days">Period</label>
        <select id="days" value={days} onChange={(e) => setDays(Number(e.target.value))} style={{ width: 160 }}>
          {[30, 90, 365].map((d) => <option key={d} value={d}>Last {d} days</option>)}
        </select>
      </div>
      <div className="panel" data-testid="suggestions">
        <h3 style={{ marginTop: 0 }}>Suggestions from documents</h3>
        <table>
          <thead><tr><th>Kind</th><th>Approved</th><th>Rejected</th><th>Not reviewed</th></tr></thead>
          <tbody>
            {Object.entries(r.suggestions).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v.approved}</td><td>{v.rejected}</td><td>{v.suggested}</td></tr>)}
          </tbody>
        </table>
      </div>
      <div className="panel">
        <h3 style={{ marginTop: 0 }}>AI work</h3>
        <table>
          <thead><tr><th>Workflow</th><th>Runs</th><th>Without a model</th><th>Quotations found in the source</th><th>Statements without support</th><th>Marked useful / wrong</th></tr></thead>
          <tbody>
            {Object.entries(r.workflows).map(([k, v]) => (
              <tr key={k}>
                <td>{k.replaceAll("_", " ")}</td><td>{v.runs}</td><td>{v.without_model}</td>
                <td>{v.citations_total ? `${v.citations_verified} of ${v.citations_total}` : "none quoted"}</td>
                <td>{v.unsupported_statements}</td><td>{v.marked_useful} / {v.marked_wrong}</td>
              </tr>
            ))}
            {Object.keys(r.workflows).length === 0 && <tr><td colSpan={6} className="muted">No AI work in this period.</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="panel">
        <h3 style={{ marginTop: 0 }}>Drafts written by Vidhi</h3>
        <div className="small">{r.drafts.written} written, {r.drafts.edited} edited by a person, {r.drafts.approved} approved.</div>
      </div>
    </div>
  );
}
