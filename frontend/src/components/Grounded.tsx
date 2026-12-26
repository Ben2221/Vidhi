"use client";

import Link from "next/link";
import { place } from "@/lib/api";
import type { Citation, Source, Statement, Validation } from "@/lib/api";

/** Link to the exact page of a matter document (or the authority), highlighting the quote. */
export function citationHref(matterId: string | null, c: Citation | Source): string | null {
  const q = "quote" in c ? c.quote : (c as Source).text.slice(0, 120);
  if (c.document_id && matterId) {
    return `/matters/${matterId}/documents/${c.document_id}?page=${c.page_number ?? 1}&q=${encodeURIComponent(q.slice(0, 200))}`;
  }
  if (c.authority_id) return `/research/authorities/${c.authority_id}?q=${encodeURIComponent(q.slice(0, 200))}`;
  return null;
}

function label(c: Citation): string {
  if (c.filename) return `${c.filename}, ${place(c.filename, c.page_number)}`;
  if (c.title) return `${c.citation || c.title}, ${c.locator ?? ""}`;
  return c.source_id;
}

export function ValidationBadge({ v }: { v: Validation }) {
  if (v.citations_total === 0) return <span className="badge warn">no citations</span>;
  const bad = v.citations_verified < v.citations_total || v.unsupported_statements > 0;
  return (
    <span
      className={`badge ${v.passed ? "ok" : bad ? "bad" : "warn"}`}
      title="Checks that each quotation appears word for word in its source. It does not check that the quotation proves the statement: read it."
    >
      {v.citations_verified}/{v.citations_total} quotes found
      {v.unsupported_statements > 0 && ` · ${v.unsupported_statements} unsupported`}
      {(v.statements_to_check ?? 0) > 0 && ` · ${v.statements_to_check} to check`}
    </span>
  );
}

export function Statements({ statements, matterId }: { statements: Statement[]; matterId: string | null }) {
  return (
    <div className="stack">
      {statements.map((s, i) => (
        <div key={i} className={`statement ${s.supported === false ? "unsupported" : ""}`}>
          <div>
            <span className="kind">{s.kind === "source_excerpt" ? "source" : s.kind}</span>
            {s.supported === false && <span className="badge bad" style={{ marginRight: 6 }}>unsupported - verify</span>}
            {s.text}
          </div>
          {s.checks?.map((c, j) => (
            <div key={j} className="small">
              <span className="badge warn">check</span> {c}
            </div>
          ))}
          {s.citations.map((c, j) => {
            const href = citationHref(matterId, c);
            return (
              <div key={j}>
                <span className="cite">
                  <span className={`badge ${c.verified ? "ok" : "bad"}`} title={c.problem ?? "Quote found verbatim in source"}>
                    {c.verified ? "quote found" : c.problem === "unknown_source_id" ? "unknown source" : "quote not found"}
                  </span>
                  {href ? <Link href={href}>{label(c)}</Link> : <span>{label(c)}</span>}
                </span>
                {c.quote && <div className="quote">"{c.quote}"</div>}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

export function Sources({ sources, matterId }: { sources: Source[]; matterId: string | null }) {
  if (!sources.length) return null;
  return (
    <details>
      <summary className="muted">Retrieved source passages ({sources.length}) - exactly what the assistant was given</summary>
      <div className="stack" style={{ marginTop: 8 }}>
        {sources.map((s) => {
          const href = citationHref(matterId, s);
          const name = s.kind === "statement" ? s.title : s.kind === "document" ? `${s.filename}, ${place(s.filename, s.page_number)}` : `${s.title} - ${s.citation ?? "citation unknown"} - ${s.locator}`;
          return (
            <div key={s.label} className="source">
              <div className="row small">
                <strong>[{s.label}]</strong>
                {href ? <Link href={href}>{name}</Link> : name}
                {s.low_confidence && <span className="badge warn">low-confidence text</span>}
                {s.treatment_warning && <span className="badge warn">{s.treatment_warning.text}</span>}
                {s.superseded && <span className="badge warn">older version</span>}
                <span className="muted grow" style={{ textAlign: "right" }}>
                  score {s.score}
                </span>
              </div>
              <div className="text">{s.text}</div>
            </div>
          );
        })}
      </div>
    </details>
  );
}
