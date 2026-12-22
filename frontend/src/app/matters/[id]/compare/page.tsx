"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, type CompareChange, type CompareResult, type Doc } from "@/lib/api";

const KIND_BADGE: Record<string, string> = { changed: "warn", added: "ok", removed: "bad", moved: "" };

function where(u: { page: number; end_page: number }) {
  return u.page === u.end_page ? `p. ${u.page}` : `pp. ${u.page}-${u.end_page}`;
}

function Side({ change, side }: { change: CompareChange; side: "old" | "new" }) {
  const unit = change[side];
  if (!unit) return <div className="muted small">{side === "old" ? "Not in the earlier document" : "Not in the later document"}</div>;
  if (change.kind !== "changed") return <div className="redline">{change.kind === "removed" ? <del>{unit.text}</del> : change.kind === "added" ? <ins>{unit.text}</ins> : unit.text}</div>;
  const drop = side === "old" ? "insert" : "delete";
  return (
    <div className="redline">
      {change.segments
        .filter((s) => s.op !== drop)
        .map((s, i) => (
          <span key={i}>
            {i > 0 && " "}
            {s.op === "equal" ? s.text : s.op === "delete" ? <del>{s.text}</del> : <ins>{s.text}</ins>}
          </span>
        ))}
    </div>
  );
}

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
            <div key={i} className="panel stack">
              <div className="row">
                <span className={`badge ${KIND_BADGE[c.kind]}`}>{c.kind}</span>
                {c.material.map((m, j) => (
                  <span key={j} className="badge bad">{m}</span>
                ))}
              </div>
              <div className="diff-grid">
                <div>
                  {c.old && <Link className="small" href={viewer(result.old.id, c.old.page, c.old.text)}>{where(c.old)}</Link>}
                  <Side change={c} side="old" />
                </div>
                <div>
                  {c.new && <Link className="small" href={viewer(result.new.id, c.new.page, c.new.text)}>{where(c.new)}</Link>}
                  <Side change={c} side="new" />
                </div>
              </div>
            </div>
          ))}
          {shown.length === 0 && <div className="panel muted">{result.changes.length ? "No material changes." : "No differences found in the extracted text."}</div>}
        </>
      )}
    </div>
  );
}
