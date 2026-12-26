"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";

type Item = {
  id: string; treatment: string; citation: string; quote: string; locator: string; by_id: string; by_title: string;
  target_id: string | null; target_title: string | null;
};
export const TREATMENTS = ["overruled", "reversed", "doubted", "distinguished", "affirmed", "followed"];

/** Links between judgments found by rule, waiting for a person to read the passage. */
export default function TreatmentReview() {
  const [items, setItems] = useState<Item[]>([]);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    api<Item[]>("/corpus/treatments").then(setItems).catch((e) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  async function decide(id: string, status: string, treatment: string) {
    try {
      await api(`/corpus/treatments/${id}`, { method: "PATCH", json: { status, treatment } });
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!items.length && !error) return null;
  return (
    <div className="panel stack">
      <h3 style={{ margin: 0 }}>How judgments treat each other: to review ({items.length})</h3>
      <div className="muted small">Found from words such as &quot;overruled&quot; near a citation. Read the passage before confirming: the words may belong to an argument, or to another case.</div>
      {error && <div className="error">{error}</div>}
      {items.map((t) => (
        <div key={t.id} className="statement stack">
          <div className="row small">
            <Link href={`/research/authorities/${t.by_id}?q=${encodeURIComponent(t.quote.slice(0, 200))}`}>{t.by_title}</Link>
            <span className="muted">{t.locator} on</span>
            <span className="mono">{t.citation}</span>
            {t.target_id ? <Link href={`/research/authorities/${t.target_id}`}>{t.target_title}</Link> : <span className="muted">(not in the corpus)</span>}
          </div>
          <div className="quote">{t.quote}</div>
          <div className="row">
            <select aria-label="Treatment" defaultValue={t.treatment} id={`treat-${t.id}`} style={{ width: 160 }}>
              {TREATMENTS.map((x) => <option key={x}>{x}</option>)}
            </select>
            <button onClick={() => decide(t.id, "verified", (document.getElementById(`treat-${t.id}`) as HTMLSelectElement).value)}>Confirm</button>
            <button className="secondary" onClick={() => decide(t.id, "rejected", t.treatment)}>Not a treatment</button>
          </div>
        </div>
      ))}
    </div>
  );
}
