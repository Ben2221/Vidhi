"use client";

import Link from "next/link";
import { useState } from "react";
import { api, type CheckedCitation } from "@/lib/api";

export function CitationList({ items }: { items: CheckedCitation[] }) {
  if (!items.length) return <div className="muted">No case citations recognised in this text.</div>;
  return (
    <div className="stack">
      {items.map((c) => (
        <div key={c.citation} className="row small">
          <span className="mono">{c.citation}</span>
          {c.authority ? (
            <>
              <span className="badge ok">in the corpus</span>
              <Link href={`/research/authorities/${c.authority.id}`}>{c.authority.title}</Link>
            </>
          ) : (
            <span className="badge warn" title="The corpus is limited. Check this citation in an official report.">not in this corpus - check it yourself</span>
          )}
          {c.warning && <span className={`badge ${c.warning.status === "verified" ? "bad" : "warn"}`}>{c.warning.text}</span>}
        </div>
      ))}
    </div>
  );
}

export default function CitationCheck() {
  const [text, setText] = useState("");
  const [items, setItems] = useState<CheckedCitation[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function check(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      setItems(await api<CheckedCitation[]>("/research/citations/check", { method: "POST", json: { text } }));
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <details className="panel">
      <summary><strong>Check the citations in a text</strong></summary>
      <form className="stack" onSubmit={check} style={{ marginTop: 12 }}>
        <label htmlFor="cite-text">Paste a paragraph, a list of authorities or a whole draft. The text is not stored.</label>
        <textarea id="cite-text" value={text} onChange={(e) => setText(e.target.value)} />
        <button disabled={text.trim().length < 3}>Check citations</button>
        {error && <div className="error">{error}</div>}
        {items && <CitationList items={items} />}
      </form>
    </details>
  );
}
