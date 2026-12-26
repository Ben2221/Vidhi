"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import Redline from "@/components/Redline";
import { api, ApiError, place, type CompareResult, type Doc } from "@/lib/api";

export default function ComparePage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [docs, setDocs] = useState<Doc[]>([]);
  const [oldId, setOldId] = useState("");
  const [newId, setNewId] = useState("");
  const [result, setResult] = useState<CompareResult | null>(null);
  const [materialOnly, setMaterialOnly] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Doc[]>(`/matters/${id}/documents`).then((all) => {
      const ready = all.filter((d) => d.status === "ready");
      setDocs(ready);
      const q = new URLSearchParams(window.location.search);
      const o = q.get("old") ?? "";
      const n = q.get("new") ?? "";
      setOldId(o);
      setNewId(n);
      if (o && n) run(o, n, false);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  async function run(o: string, n: string, save: boolean) {
    setError(null);
    setBusy(true);
    try {
      const r = await api<CompareResult>(`/matters/${id}/compare`, { method: "POST", json: { old_document_id: o, new_document_id: n, save_draft: save } });
      if (save && r.draft_id) return router.push(`/drafts/${r.draft_id}`);
      setResult(r);
      window.history.replaceState(null, "", `?old=${o}&new=${n}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const label = (d: Doc) => `${d.filename}${d.version > 1 ? ` (v${d.version})` : ""} · ${new Date(d.created_at).toLocaleDateString("en-IN")}`;
  const shown = result ? result.changes.filter((c) => !materialOnly || c.material.length) : [];
  const viewer = (docId: string, page: number, text: string) => `/matters/${id}/documents/${docId}?page=${page}&q=${encodeURIComponent(text.slice(0, 200))}`;

  return (
    <div className="stack">
      <div>
        <Link href={`/matters/${id}`} className="small">← Back to matter</Link>
        <h1>Compare documents</h1>
        <div className="muted">Compares the extracted text paragraph by paragraph. Layout, formatting and images are not compared.</div>
      </div>
      <div className="panel row">
        <div className="grow">
          <label>Earlier</label>
          <select value={oldId} onChange={(e) => setOldId(e.target.value)}>
            <option value="">Choose a document</option>
            {docs.map((d) => <option key={d.id} value={d.id}>{label(d)}</option>)}
          </select>
        </div>
        <div className="grow">
          <label>Later</label>
          <select value={newId} onChange={(e) => setNewId(e.target.value)}>
            <option value="">Choose a document</option>
            {docs.map((d) => <option key={d.id} value={d.id}>{label(d)}</option>)}
          </select>
        </div>
        <button style={{ alignSelf: "flex-end" }} disabled={!oldId || !newId || oldId === newId || busy} onClick={() => run(oldId, newId, false)}>
          {busy ? "Comparing…" : "Compare"}
        </button>
      </div>
      {error && <div className="error">{error}</div>}

      {result && (
        <>
          <div className="panel row">
            <div className="grow">
              <strong>{result.summary.changed}</strong> changed · <strong>{result.summary.added}</strong> added · <strong>{result.summary.removed}</strong> removed ·{" "}
              <strong>{result.summary.moved}</strong> moved · {result.summary.unchanged} unchanged
              {result.summary.material > 0 && <span className="badge bad" style={{ marginLeft: 8 }}>{result.summary.material} material</span>}
            </div>
            <label className="row" style={{ margin: 0, gap: 6 }}>
              <input type="checkbox" style={{ width: "auto" }} checked={materialOnly} onChange={(e) => setMaterialOnly(e.target.checked)} />
              Material changes only
            </label>
            <button className="secondary" disabled={busy} onClick={() => run(result.old.id, result.new.id, true)}>Save as draft report</button>
          </div>
          {result.ocr_note && <div className="notice">{result.ocr_note}</div>}
          <div className="diff-grid small muted">
            <div>Earlier: {result.old.label}</div>
            <div>Later: {result.new.label}</div>
          </div>
          {shown.map((c, i) => (
            <Redline
              key={i}
              change={c}
              where={(side) => {
                const unit = c[side];
                return unit && <Link className="small" href={viewer(result[side].id, unit.page, unit.text)}>{place(result[side].filename, unit.page, unit.end_page)}</Link>;
              }}
            />
          ))}
          {shown.length === 0 && <div className="panel muted">{result.changes.length ? "No material changes." : "No differences found in the extracted text."}</div>}
        </>
      )}
    </div>
  );
}
