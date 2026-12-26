"use client";

import { Statements, Sources, ValidationBadge } from "@/components/Grounded";
import type { Answer } from "@/lib/api";

const STATUS_LABEL: Record<string, string> = {
  answered: "Answered from documents",
  partial: "Partially answered",
  insufficient_evidence: "Not found in the supplied documents",
};

/** An answer from a matter's documents, with its quotations and what is missing. */
export default function AnswerView({ answer: a, matterId }: { answer: Answer; matterId: string }) {
  return (
    <>
      <div className="row">
        <span className={`badge ${a.status === "answered" ? "ok" : "warn"}`}>{STATUS_LABEL[a.status] ?? a.status}</span>
        <ValidationBadge v={a.validation} />
        <span className="muted small">via {a.provider}</span>
      </div>
      {a.notice && <div className="notice">{a.notice}</div>}
      <Statements statements={a.statements} matterId={matterId} />
      {a.conflicts.length > 0 && (
        <div>
          <h3>Conflicting statements in the sources</h3>
          <Statements statements={a.conflicts} matterId={matterId} />
        </div>
      )}
      {a.missing_evidence.length > 0 && (
        <div>
          <h3>Missing or needed evidence</h3>
          <ul>{a.missing_evidence.map((c, j) => <li key={j}>{c}</li>)}</ul>
        </div>
      )}
      {a.uncertainty && <div className="muted"><strong>Limitations:</strong> {a.uncertainty}</div>}
      <Sources sources={a.sources} matterId={matterId} />
    </>
  );
}
