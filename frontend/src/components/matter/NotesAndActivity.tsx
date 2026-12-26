"use client";

import { useCallback, useEffect, useState } from "react";
import { useMe } from "@/components/Shell";
import { api, type Note } from "@/lib/api";

type Entry = { id: string; action: string; who: string | null; at: string };

const when = (iso: string) => new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
const words = (action: string) => action.replace(/^ai\./, "assistant: ").replaceAll("_", " ").replaceAll(".", " - ");

export default function NotesAndActivity({ matterId, canEdit, isOwner }: { matterId: string; canEdit: boolean; isOwner: boolean }) {
  const me = useMe()?.id;
  const [notes, setNotes] = useState<Note[]>([]);
  const [text, setText] = useState("");
  const [log, setLog] = useState<Entry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api<Note[]>(`/matters/${matterId}/notes`).then(setNotes).catch((e) => setError(e.message)), [matterId]);
  useEffect(() => {
    load();
  }, [load]);

  async function act(work: () => Promise<unknown>) {
    setError(null);
    try {
      await work();
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <>
      <div className="panel stack">
        <h3 style={{ margin: 0 }}>Notes</h3>
        {error && <div className="error">{error}</div>}
        {canEdit && (
          <form className="row" onSubmit={(e) => { e.preventDefault(); act(async () => { await api(`/matters/${matterId}/notes`, { method: "POST", json: { text } }); setText(""); }); }}>
            <textarea className="grow" aria-label="New note" value={text} onChange={(e) => setText(e.target.value)} required style={{ minHeight: 44 }} />
            <button>Add note</button>
          </form>
        )}
        {notes.length === 0 && <div className="muted">No notes yet.</div>}
        {notes.map((n) => (
          <div key={n.id} className="row">
            <div className="grow">
              <div style={{ whiteSpace: "pre-wrap" }}>{n.text}</div>
              <div className="muted small">{n.author_name}, {when(n.created_at)}</div>
            </div>
            {canEdit && (n.author_id === me || isOwner) && (
              <button className="ghost danger" onClick={() => confirm("Delete this note?") && act(() => api(`/matters/${matterId}/notes/${n.id}`, { method: "DELETE" }))}>Delete</button>
            )}
          </div>
        ))}
      </div>
      <details className="panel" onToggle={(e) => e.currentTarget.open && api<Entry[]>(`/matters/${matterId}/activity`).then(setLog).catch((x) => setError(x.message))}>
        <summary>Activity in this matter</summary>
        {log?.map((e) => (
          <div key={e.id} className="row small">
            <span className="muted" style={{ width: 160 }}>{when(e.at)}</span>
            <span className="grow">{words(e.action)}</span>
            <span className="muted">{e.who}</span>
          </div>
        ))}
      </details>
    </>
  );
}
