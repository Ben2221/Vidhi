"use client";

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import Highlight from "@/components/Highlight";
import { api, download, hasPages, type Doc, type Page } from "@/lib/api";

function Viewer() {
  const { id, docId } = useParams<{ id: string; docId: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const pageNo = Math.max(1, Number(params.get("page") ?? 1));
  const q = params.get("q") ?? "";
  const [doc, setDoc] = useState<Doc | null>(null);
  const [pages, setPages] = useState<Page[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Doc>(`/matters/${id}/documents/${docId}`).then(setDoc).catch((e) => setError(e.message));
    api<Page[]>(`/matters/${id}/documents/${docId}/pages`).then(setPages).catch((e) => setError(e.message));
  }, [id, docId]);

  useEffect(() => {
    document.querySelector("mark")?.scrollIntoView({ block: "center" });
  }, [pageNo, pages]);

  if (error) return <div className="error">{error}</div>;
  if (!doc) return <div className="muted">Loading…</div>;
  const page = pages.find((p) => p.page_number === pageNo);
  const go = (n: number) => router.replace(`/matters/${id}/documents/${docId}?page=${n}${q ? `&q=${encodeURIComponent(q)}` : ""}`);

  return (
    <div className="stack">
      <div className="row">
        <div className="grow">
          <Link href={`/matters/${id}`} className="small">← Back to matter</Link>
          <h1>{doc.filename}</h1>
          <div className="muted small">
            {doc.doc_type.replaceAll("_", " ")} · {doc.page_count} {hasPages(doc.filename) ? "pages" : "parts"} · SHA-256 <span className="mono">{doc.sha256}</span> · parser {doc.parser_version}
          </div>
        </div>
        <button className="secondary" onClick={() => download(`/matters/${id}/documents/${docId}/original`, doc.filename, true)}>
          Open original
        </button>
      </div>

      {!hasPages(doc.filename) && (
        <div className="notice small">
          Word files have no fixed page numbers. The part numbers here are Vidhi's own and will not match pages in your copy.
        </div>
      )}
      <div className="notice small" style={{ background: "var(--accent-soft)", color: "var(--accent)", borderColor: "var(--line)" }}>
        Extracted text shown below. Always confirm against the original document before relying on it.
      </div>

      <div className="row">
        <button className="secondary" disabled={pageNo <= 1} onClick={() => go(pageNo - 1)}>← Previous</button>
        <select value={pageNo} onChange={(e) => go(Number(e.target.value))} style={{ width: 140 }}>
          {pages.map((p) => (
            <option key={p.page_number} value={p.page_number}>
              {hasPages(doc.filename) ? "Page" : "Part"} {p.page_number}{p.low_confidence ? " ⚠" : ""}
            </option>
          ))}
        </select>
        <button className="secondary" disabled={pageNo >= pages.length} onClick={() => go(pageNo + 1)}>Next →</button>
        {page && (
          <span className="small muted">
            extraction: {page.extraction_method}
            {page.extraction_method === "ocr" && ` (confidence ${(page.confidence * 100).toFixed(0)}%)`}
          </span>
        )}
        {page?.low_confidence && <span className="badge warn">Low-confidence page: text may be missing or wrong; check the original</span>}
        {q && <span className="small">Highlighting: <mark>{q.slice(0, 60)}{q.length > 60 ? "…" : ""}</mark></span>}
      </div>

      <div className="pagetext">
        {page ? page.text ? <Highlight text={page.text} query={q} /> : <span className="muted">No text could be extracted from this page.</span> : <span className="muted">Loading page…</span>}
      </div>
    </div>
  );
}

export default function DocumentViewerPage() {
  return (
    <Suspense fallback={<div className="muted">Loading…</div>}>
      <Viewer />
    </Suspense>
  );
}
