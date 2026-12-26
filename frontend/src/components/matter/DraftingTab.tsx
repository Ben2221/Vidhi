"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Statements, ValidationBadge } from "@/components/Grounded";
import JobStatus from "@/components/JobStatus";
import WriteDocument from "@/components/matter/WriteDocument";
import { api, runJob, type Draft, type Job, type Statement, type Validation } from "@/lib/api";

type Review = {
  draft_id: string;
  overview: Statement[];
  contradictions: Statement[];
  missing_evidence: Statement[];
  opposing_arguments: Statement[];
  questions_for_client: string[];
  omitted_documents: string[];
  validation: Validation;
  provider: string;
  degraded: boolean;
  notice: string | null;
  disclaimer: string;
};

const SECTIONS: [keyof Review, string][] = [
  ["overview", "Overview"],
  ["contradictions", "Contradictions and inconsistencies"],
  ["missing_evidence", "Missing or unproduced evidence"],
  ["opposing_arguments", "Likely opposing arguments"],
];

const KIND_LABEL: Record<string, string> = {
  list_of_dates: "List of dates",
  case_review: "Case review",
  research_note: "Research note",
  evidence_matrix: "Evidence matrix",
  case_comparison: "Case comparison",
  comparison: "Document comparison",
  legal_notice: "Legal notice",
  reply_notice: "Reply to notice",
  petition: "Plaint or petition",
  written_statement: "Written statement",
  affidavit: "Affidavit",
  application: "Application",
  submissions: "Written submissions",
  memo: "Memorandum",
  brief: "Case brief",
  intake_report: "Intake report",
};

export default function DraftingTab({ matterId, canEdit }: { matterId: string; canEdit: boolean }) {
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [includeUnreviewed, setIncludeUnreviewed] = useState(false);
  const [focus, setFocus] = useState("");
  const [review, setReview] = useState<Review | null>(null);
  const [busy, setBusy] = useState<"" | "dates" | "review">("");
  const [job, setJob] = useState<Job | undefined>();
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api<Draft[]>(`/drafts?matter_id=${matterId}`).then(setDrafts), [matterId]);
  useEffect(() => {
    load();
  }, [load]);

  async function listOfDates() {
    setBusy("dates");
    setError(null);
    try {
      const d = await api<Draft>(`/matters/${matterId}/drafts/list-of-dates`, { method: "POST", json: { include_unreviewed: includeUnreviewed } });
      window.location.href = `/drafts/${d.id}`;
    } catch (e) {
      setError((e as Error).message);
      setBusy("");
    }
  }

  async function runReview() {
    setBusy("review");
    setError(null);
    try {
      setReview(await runJob<Review>(`/matters/${matterId}/case-review`, { focus: focus.trim() || null }, setJob));
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="stack">
      {canEdit && (
        <div className="grid2" style={{ alignItems: "start" }}>
          <div className="panel stack">
            <h3 style={{ margin: 0 }}>List of Dates and Events</h3>
            <div className="muted small">
              Built only from the matter chronology, with no AI writing: every row shows its source document and page. Approve events in the
              Chronology tab first.
            </div>
            <label style={{ display: "flex", gap: 6, alignItems: "center", margin: 0 }}>
              <input type="checkbox" checked={includeUnreviewed} onChange={(e) => setIncludeUnreviewed(e.target.checked)} style={{ width: "auto" }} />
              Include unreviewed suggestions (marked as unreviewed)
            </label>
            <div>
              <button onClick={listOfDates} disabled={!!busy}>{busy === "dates" ? "Preparing…" : "Prepare List of Dates"}</button>
            </div>
          </div>
          <div className="panel stack">
            <h3 style={{ margin: 0 }}>Case review</h3>
            <div className="muted small">
              Reads the whole case file and reports contradictions, missing evidence, likely opposing arguments and questions for the client. Every
              point is checked against its source page.
            </div>
            <input placeholder="Optional focus, e.g. limitation, delivery dispute, the defendant's likely defence" value={focus} onChange={(e) => setFocus(e.target.value)} />
            <div>
              <button onClick={runReview} disabled={!!busy}>{busy === "review" ? "Reviewing the case file…" : "Run case review"}</button>
            </div>
            {busy === "review" && <JobStatus job={job} />}
          </div>
        </div>
      )}
      {canEdit && <WriteDocument matterId={matterId} />}
      {error && <div className="error">{error}</div>}

      {review && (
        <div className="panel stack">
          <div className="row">
            <h2 className="grow" style={{ margin: 0 }}>Case review</h2>
            <ValidationBadge v={review.validation} />
            <span className="muted small">via {review.provider}</span>
            <Link href={`/drafts/${review.draft_id}`}>Open as draft</Link>
          </div>
          {review.notice && <div className="notice">{review.notice}</div>}
          {SECTIONS.map(([key, heading]) => {
            const items = review[key] as Statement[];
            return items.length ? (
              <div key={key}>
                <h3>{heading}</h3>
                <Statements statements={items} matterId={matterId} />
              </div>
            ) : null;
          })}
          {review.questions_for_client.length > 0 && (
            <div>
              <h3>Questions for the client</h3>
              <ul>{review.questions_for_client.map((q, i) => <li key={i}>{q}</li>)}</ul>
            </div>
          )}
          <div className="disclaimer">{review.disclaimer}</div>
        </div>
      )}

      <div className="panel">
        <h3 style={{ marginTop: 0 }}>Drafts for this matter</h3>
        {drafts.length === 0 ? (
          <div className="muted">None yet.</div>
        ) : (
          <table>
            <tbody>
              {drafts.map((d) => (
                <tr key={d.id}>
                  <td><Link href={`/drafts/${d.id}`}>{d.title}</Link></td>
                  <td><span className="badge">{KIND_LABEL[d.kind] ?? d.kind}</span></td>
                  <td><span className={`badge ${d.status === "approved" ? "ok" : "warn"}`}>{d.status}</span></td>
                  <td className="muted small">{new Date(d.updated_at).toLocaleString("en-IN")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
