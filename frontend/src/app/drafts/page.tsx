"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Draft } from "@/lib/api";

export default function DraftsPage() {
  const [drafts, setDrafts] = useState<Draft[]>([]);
  useEffect(() => {
    api<Draft[]>("/drafts").then(setDrafts);
  }, []);
  return (
    <div className="stack">
      <h1>Drafts and research notes</h1>
      <div className="muted lead">AI-assisted drafts stay marked as drafts until an advocate approves them. Editing an approved draft returns it to draft.</div>
      <div className="panel" style={{ padding: 0 }}>
        <table className="list">
          <thead>
            <tr><th>Title</th><th>Kind</th><th>Status</th><th>Updated</th></tr>
          </thead>
          <tbody>
            {drafts.map((d) => (
              <tr key={d.id}>
                <td>
                  <Link href={`/drafts/${d.id}`}>{d.title}</Link>
                  {d.matter_id && <div className="small"><Link href={`/matters/${d.matter_id}`}>Open matter</Link></div>}
                </td>
                <td>{d.kind.replaceAll("_", " ")}</td>
                <td><span className={`badge ${d.status === "approved" ? "ok" : "warn"}`}>{d.status}</span></td>
                <td className="muted small">{new Date(d.updated_at).toLocaleString("en-IN")}</td>
              </tr>
            ))}
            {drafts.length === 0 && <tr><td colSpan={4} className="muted">No drafts yet. Prepare a research note from Legal research or a matter.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}
