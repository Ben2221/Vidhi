"use client";

import { useState } from "react";
import { api, type Job } from "@/lib/api";

/** What a background job is doing, with a way to stop it. */
export default function JobStatus({ job }: { job?: Job }) {
  const [stopping, setStopping] = useState(false);
  const text = !job || job.status === "queued" ? "Waiting to start…" : job.progress_total > 1 ? `Reading part ${Math.min(job.progress_done + 1, job.progress_total)} of ${job.progress_total}…` : "Working…";
  return (
    <div className="row muted" role="status">
      <span>{stopping ? "Stopping…" : text}</span>
      {job && !stopping && (
        <button type="button" className="ghost" onClick={() => { setStopping(true); api(`/jobs/${job.id}/cancel`, { method: "POST" }).catch(() => setStopping(false)); }}>
          Stop
        </button>
      )}
      <span className="small">You can leave this page; the work continues.</span>
    </div>
  );
}
