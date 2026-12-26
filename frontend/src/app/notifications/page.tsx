"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Empty from "@/components/Empty";
import { api, inIndia, type Notice } from "@/lib/api";

export default function NotificationsPage() {
  const [all, setAll] = useState<Notice[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api<Notice[]>("/notifications").then(setAll).catch((e) => setError(e.message)), []);
  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="stack">
      <div className="row">
        <div className="grow">
          <h1>Notifications</h1>
          <div className="muted">Plans that wait for a review, changes reported by the court data source, and checks that failed. They do not replace the court&apos;s own cause list.</div>
        </div>
        {all?.some((n) => !n.read_at) && (
          <button className="secondary" onClick={() => api("/notifications/read", { method: "POST" }).then(load).catch((e) => setError(e.message))}>Mark all as read</button>
        )}
      </div>
      {error && <div className="error">{error}</div>}
      <div className="panel">
        {all?.length === 0 && <Empty title="Nothing yet." />}
        {all?.map((n) => (
          <div key={n.id} className="row" style={{ fontWeight: n.read_at ? 400 : 600 }}>
            <span className="muted small" style={{ width: 160 }}>{inIndia(n.created_at)}</span>
            <span className="grow">{n.text}</span>
            <Link href={`/matters/${n.matter_id}?tab=${n.kind === "plan_review" ? "Assistant" : "Diary"}`}>{n.matter_title}</Link>
          </div>
        ))}
      </div>
    </div>
  );
}
