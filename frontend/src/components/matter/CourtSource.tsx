"use client";

import { useEffect, useState } from "react";
import { useMe } from "@/components/Shell";
import { api, day, inIndia, type CourtWatch } from "@/lib/api";

/** Says plainly whether anything outside Vidhi is being checked, when it last worked, and what it showed. */
export default function CourtSource({ matterId, canEdit, onChecked }: { matterId: string; canEdit: boolean; onChecked: () => void }) {
  const canApprove = !!useMe()?.can_approve;
  const [w, setW] = useState<CourtWatch | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<CourtWatch>(`/matters/${matterId}/court-watch`).then(setW).catch((e) => setError(e.message));
  }, [matterId]);

  async function act(path: string, method: string, json?: unknown) {
    setError(null);
    setBusy(true);
    try {
      setW(await api<CourtWatch>(`/matters/${matterId}/court-watch${path}`, { method, json }));
      onChecked();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <div className="error">{error}</div>;
  if (!w) return null;
  if (!w.available) return <div className="muted small">No court data source is connected. Vidhi does not check cause lists: enter dates by hand or read them from orders.</div>;
  return (
    <div className="panel row">
      <div className="grow">
        <strong>{w.source}</strong>{" "}
        {!w.enabled && <span className="muted">is not being checked for this matter.</span>}
        {w.enabled && !w.last_tried_at && <span className="muted">has not been checked yet.</span>}
        {w.enabled && w.last_error && <span className="badge bad">{w.found ? "may be out of date" : "last check failed"}</span>}
        {w.enabled && !w.last_error && w.found === false && <span className="badge warn">does not list this case</span>}
        {w.enabled && w.found && (
          <span>shows next date {day(w.listing.next_date) || "none"}{w.listing.purpose && ` (${w.listing.purpose})`}{w.listing.status && `, status ${w.listing.status}`}.</span>
        )}
        {w.enabled && w.last_error && <div className="small" style={{ color: "var(--bad)" }}>{w.last_error} {w.last_ok_at ? `Last read on ${inIndia(w.last_ok_at)}; dates may have changed since.` : "It has never been read for this matter."}</div>}
        {w.enabled && !w.last_error && w.last_ok_at && <div className="small muted">Read on {inIndia(w.last_ok_at)}{w.as_of && `, data of ${inIndia(w.as_of)}`}. Check the court&apos;s own cause list.</div>}
        {!w.ready && <div className="small muted">Enter the {w.by_cnr ? "CNR" : "court and case number"} under Overview first.</div>}
      </div>
      {canEdit && w.enabled && <button className="secondary" disabled={busy} onClick={() => act("/check", "POST")}>{busy ? "Checking, up to a minute" : "Check now"}</button>}
      {canEdit && canApprove && <button className="ghost" disabled={busy} onClick={() => act("", "PUT", { enabled: !w.enabled })}>{w.enabled ? "Stop checking" : "Check this matter"}</button>}
    </div>
  );
}
