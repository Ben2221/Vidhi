"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Empty from "@/components/Empty";
import Loading from "@/components/Loading";
import { api, download, place, type Doc } from "@/lib/api";

const DOC_TYPES = [
  "unclassified", "plaint_or_petition", "written_statement_or_reply", "affidavit", "judgment_or_order",
  "contract_or_agreement", "notice_or_letter", "fir_or_police_record", "evidence_or_exhibit", "other",
];

function statusBadge(d: Doc) {
  const cls = d.status === "ready" ? "ok" : d.status === "failed" || d.status === "quarantined" ? "bad" : "warn";
  return (
    <>
      <span className={`badge ${cls}`}>{d.status}</span>
      {d.scan_status === "clean" && <span className="badge ok" style={{ marginLeft: 4 }} title="Scanned for malware before it was opened">scanned</span>}
      {d.status === "queued" && d.next_attempt_at && (
        <div className="small muted">next try {new Date(d.next_attempt_at).toLocaleTimeString("en-IN")}</div>
      )}
    </>
  );
}

export default function DocumentsTab({ matterId, canEdit }: { matterId: string; canEdit: boolean }) {
  const [loaded, setLoaded] = useState<Doc[] | null>(null);
  const docs = useMemo(() => loaded ?? [], [loaded]);
  const [uploading, setUploading] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<{ document_id: string; filename: string; page_number: number; text: string; score: number }[] | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(() => api<Doc[]>(`/matters/${matterId}/documents`).then(setLoaded).catch((e) => setError(e.message)), [matterId]);
  useEffect(() => {
    load();
  }, [load]);

  // Poll while anything is still processing; users can keep working with completed documents.
  useEffect(() => {
    if (!docs.some((d) => d.status === "queued" || d.status === "processing")) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [docs, load]);

  async function upload(files: FileList | null) {
    if (!files) return;
    setError(null);
    for (const f of Array.from(files)) {
      setUploading((u) => [...u, f.name]);
      const fd = new FormData();
      fd.append("file", f);
      try {
        await api(`/matters/${matterId}/documents`, { method: "POST", body: fd });
      } catch (e) {
        setError(`${f.name}: ${(e as Error).message}`);
      } finally {
        setUploading((u) => u.filter((n) => n !== f.name));
      }
    }
    if (fileRef.current) fileRef.current.value = "";
    load();
  }

  async function setType(d: Doc, doc_type: string) {
    await api(`/matters/${matterId}/documents/${d.id}`, { method: "PATCH", json: { doc_type } });
    load();
  }

  async function search(e: React.FormEvent) {
    e.preventDefault();
    if (q.trim().length < 2) return setHits(null);
    setHits(await api(`/matters/${matterId}/search?q=${encodeURIComponent(q)}`));
  }

  return (
    <div className="stack">
      {canEdit && (
        <div className="panel row">
          <div className="grow">
            <strong>Upload case documents</strong>
            <div className="muted small">PDF or DOCX, up to 50 MB each. Choose files or drop them on the box. Originals are stored unchanged with a SHA-256 checksum.</div>
          </div>
          <input ref={fileRef} type="file" accept=".pdf,.docx" multiple aria-label="Case documents" onChange={(e) => upload(e.target.files)} style={{ width: "auto" }} />
        </div>
      )}
      {uploading.length > 0 && <div className="notice">Uploading {uploading.join(", ")}…</div>}
      {error && <div className="error">{error}</div>}

      <form className="row" onSubmit={search}>
        <input className="grow" placeholder="Search the text of this matter's documents (exact words, names, case numbers)…" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="secondary">Search</button>
        {docs.filter((d) => d.status === "ready").length > 1 && <Link href={`/matters/${matterId}/compare`}>Compare two documents</Link>}
      </form>
      {hits && (
        <div className="panel stack">
          <strong>{hits.length} matching passages</strong>
          {hits.map((h, i) => (
            <div key={i} className="source">
              <Link href={`/matters/${matterId}/documents/${h.document_id}?page=${h.page_number}&q=${encodeURIComponent(q)}`}>
                {h.filename}, {place(h.filename, h.page_number)}
              </Link>
              <div className="text">{h.text}</div>
            </div>
          ))}
        </div>
      )}

      {!loaded && !error && <Loading />}
      {loaded?.length === 0 && (
        <div className="panel">
          <Empty title="No documents yet">
            <p>{canEdit ? "Upload the plaint, replies, orders and annexures. Questions, chronology and evidence all work from them." : "Someone who can edit this matter has to upload them."}</p>
          </Empty>
        </div>
      )}
      {docs.length > 0 && <div className="panel" style={{ padding: 0 }}>
        <table className="list">
          <thead>
            <tr>
              <th>Document</th>
              <th>Type</th>
              <th>Status</th>
              <th>Pages</th>
              <th>Detected</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.id}>
                <td>
                  {d.status === "ready" ? <Link href={`/matters/${matterId}/documents/${d.id}`}>{d.filename}</Link> : d.filename}
                  {d.version > 1 && <span className="badge" style={{ marginLeft: 6 }}>v{d.version}</span>}
                  {d.version > 1 && d.status === "ready" && (() => {
                    const prev = docs.filter((x) => x.filename === d.filename && x.version < d.version && x.status === "ready").sort((a, b) => b.version - a.version)[0];
                    return prev ? (
                      <Link href={`/matters/${matterId}/compare?old=${prev.id}&new=${d.id}`} className="small" style={{ marginLeft: 8 }}>
                        Compare with v{prev.version}
                      </Link>
                    ) : null;
                  })()}
                  <div className="mono muted" title="SHA-256 of the original file">
                    {d.sha256.slice(0, 16)}… · {(d.size_bytes / 1024).toFixed(0)} KB
                  </div>
                </td>
                <td>
                  {canEdit ? (
                    <select aria-label={`Type of ${d.filename}`} value={d.doc_type} onChange={(e) => setType(d, e.target.value)} style={{ width: 200 }}>
                      {[...new Set([d.doc_type, ...DOC_TYPES])].map((t) => (
                        <option key={t} value={t}>
                          {t.replaceAll("_", " ")}
                        </option>
                      ))}
                    </select>
                  ) : (
                    d.doc_type.replaceAll("_", " ")
                  )}
                  <div className="small muted">{d.doc_type_confirmed ? "confirmed by user" : "suggested"}</div>
                </td>
                <td>
                  {statusBadge(d)}
                  {d.error && <div className="small" style={{ color: "var(--bad)" }}>{d.error}</div>}
                  {d.status === "failed" && canEdit && (
                    <button className="ghost" onClick={() => api(`/matters/${matterId}/documents/${d.id}/retry`, { method: "POST" }).then(load)}>
                      Retry
                    </button>
                  )}
                </td>
                <td>
                  {d.page_count}
                  {d.low_confidence_pages > 0 && (
                    <div>
                      <span className="badge warn" title="Little or no text extracted; check the original">
                        {d.low_confidence_pages} low-confidence
                      </span>
                    </div>
                  )}
                </td>
                <td className="small">
                  {d.extracted_metadata.case_numbers?.join(", ")}
                  {d.extracted_metadata.courts?.length ? <div className="muted">{d.extracted_metadata.courts.join(", ")}</div> : null}
                </td>
                <td><div className="actions">
                  <button className="ghost" onClick={() => download(`/matters/${matterId}/documents/${d.id}/original`, d.filename, true)}>
                    Original
                  </button>
                  {canEdit && (
                    <button
                      className="ghost danger"
                      onClick={async () => {
                        if (confirm(`Delete ${d.filename}? The original file will be removed.`)) {
                          await api(`/matters/${matterId}/documents/${d.id}`, { method: "DELETE" });
                          load();
                        }
                      }}
                    >
                      Delete
                    </button>
                  )}
                </div></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>}
    </div>
  );
}
