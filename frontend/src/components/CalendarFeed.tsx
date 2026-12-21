"use client";

import { useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";

type FeedStatus = { active: boolean; detail: "minimal" | "full"; created_at: string | null };

export default function CalendarFeed() {
  const [status, setStatus] = useState<FeedStatus | null>(null);
  const [detail, setDetail] = useState<"minimal" | "full">("minimal");
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => api<FeedStatus>("/calendar/feed").then(setStatus);
  useEffect(() => {
    load();
  }, []);

  async function create() {
    setError(null);
    try {
      const r = await api<{ url: string }>("/calendar/feed", { method: "POST", json: { detail } });
      setUrl(r.url);
      load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    }
  }

  async function revoke() {
    await api("/calendar/feed", { method: "DELETE" });
    setUrl(null);
    load();
  }

  return (
    <div className="panel stack">
      <h3 style={{ margin: 0 }}>Calendar subscription</h3>
      <div className="small muted">
        Subscribe from Google Calendar, Outlook or your phone, and approved hearings and deadlines stay in sync. Anyone with the link can read the feed, so treat it like a password. Calendar services keep a copy of what they fetch.
      </div>
      {status?.active && !url && (
        <div className="notice small">
          A link is active ({status.detail === "full" ? "full details" : "case numbers only"}), created {status.created_at ? new Date(status.created_at).toLocaleString("en-IN") : ""}. Creating a new link stops the old one working.
        </div>
      )}
      <div>
        <label>What the calendar shows</label>
        <select value={detail} onChange={(e) => setDetail(e.target.value as "minimal" | "full")}>
          <option value="minimal">Case number and type only (recommended)</option>
          <option value="full">Matter title, item, court and notes</option>
        </select>
      </div>
      {detail === "full" && <div className="small" style={{ color: "var(--warn)" }}>Client and party names will be stored by your calendar provider.</div>}
      {error && <div className="error">{error}</div>}
      <div className="row">
        <button onClick={create}>{status?.active ? "Create a new link" : "Create link"}</button>
        {status?.active && <button className="danger" onClick={revoke}>Turn off</button>}
      </div>
      {url && (
        <div className="stack">
          <div className="small">Copy this link now; it will not be shown again. In your calendar app choose &quot;Subscribe&quot; or &quot;Add from URL&quot;.</div>
          <div className="row">
            <input readOnly value={url} className="grow mono" onFocus={(e) => e.target.select()} />
            <button className="secondary" onClick={() => navigator.clipboard?.writeText(url)}>Copy</button>
          </div>
        </div>
      )}
      <div className="small muted">Changing your password turns the link off.</div>
    </div>
  );
}
