"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Sources } from "@/components/Grounded";
import Markdown from "@/components/Markdown";
import { api, download, type Draft } from "@/lib/api";

export default function DraftPage() {
  const { draftId } = useParams<{ draftId: string }>();
  const router = useRouter();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [content, setContent] = useState("");
  const [title, setTitle] = useState("");
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Draft>(`/drafts/${draftId}`)
      .then((d) => {
        setDraft(d);
        setContent(d.content);
        setTitle(d.title);
      })
      .catch((e) => setError(e.message));
  }, [draftId]);

  async function patch(body: object) {
    setError(null);
    try {
      const d = await api<Draft>(`/drafts/${draftId}`, { method: "PATCH", json: body });
      setDraft(d);
      setContent(d.content);
      setEditing(false);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (error && !draft) return <div className="error">{error}</div>;
  if (!draft) return <div className="muted">Loading…</div>;

  return (
    <div className="stack">
      {draft.matter_id && <Link href={`/matters/${draft.matter_id}`} className="small">← Back to matter</Link>}
      <div className="row">
        {editing ? <input className="grow" value={title} onChange={(e) => setTitle(e.target.value)} /> : <h1 className="grow">{draft.title}</h1>}
        <span className={`badge ${draft.status === "approved" ? "ok" : "warn"}`}>{draft.status === "approved" ? "approved by advocate" : "draft - requires review"}</span>
        {editing ? (
          <>
            <button onClick={() => patch({ title, content })}>Save</button>
            <button className="ghost" onClick={() => setEditing(false)}>Cancel</button>
          </>
        ) : (
          <>
            <button className="secondary" onClick={() => setEditing(true)}>Edit</button>
            {draft.status !== "approved" ? (
              <button onClick={() => confirm("Approve this draft? Confirm you have checked every statement and source.") && patch({ status: "approved" })}>Approve</button>
            ) : (
              <button className="secondary" onClick={() => patch({ status: "draft" })}>Return to draft</button>
            )}
            <button className="ghost" onClick={() => download(`/drafts/${draftId}/export.docx`, `${draft.title}.docx`)}>
              Download Word
            </button>
            <button
              className="ghost"
              onClick={() => {
                const blob = new Blob([draft.content], { type: "text/markdown" });
                const a = document.createElement("a");
                a.href = URL.createObjectURL(blob);
                a.download = `${draft.title}.md`;
                a.click();
              }}
            >
              Download .md
            </button>
            <button
              className="ghost"
              onClick={async () => {
                if (confirm("Delete this draft?")) {
                  await api(`/drafts/${draftId}`, { method: "DELETE" });
                  router.replace(draft.matter_id ? `/matters/${draft.matter_id}` : "/drafts");
                }
              }}
            >
              Delete
            </button>
          </>
        )}
      </div>
      {error && <div className="error">{error}</div>}
      <div className="panel">
        {editing ? (
          <textarea value={content} onChange={(e) => setContent(e.target.value)} style={{ minHeight: 500, fontFamily: "inherit" }} />
        ) : (
          <Markdown source={draft.content} />
        )}
      </div>
      <Sources sources={draft.sources} matterId={draft.matter_id} />
    </div>
  );
}
