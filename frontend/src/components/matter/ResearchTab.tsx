"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import ResearchPanel from "@/components/ResearchPanel";
import { api, type Draft } from "@/lib/api";

export default function ResearchTab({ matterId }: { matterId: string }) {
  const [drafts, setDrafts] = useState<Draft[]>([]);
  useEffect(() => {
    api<Draft[]>(`/drafts?matter_id=${matterId}`).then((d) => setDrafts(d.filter((x) => x.kind === "research_note")));
  }, [matterId]);

  return (
    <div className="stack">
      <ResearchPanel matterId={matterId} />
      {drafts.length > 0 && (
        <div className="panel">
          <h3 style={{ marginTop: 0 }}>Research notes for this matter</h3>
          <table>
            <tbody>
              {drafts.map((d) => (
                <tr key={d.id}>
                  <td><Link href={`/drafts/${d.id}`}>{d.title}</Link></td>
                  <td><span className={`badge ${d.status === "approved" ? "ok" : "warn"}`}>{d.status}</span></td>
                  <td className="muted small">{new Date(d.updated_at).toLocaleString("en-IN")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
