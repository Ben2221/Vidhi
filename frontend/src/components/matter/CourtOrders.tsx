"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import JobStatus from "@/components/JobStatus";
import { api, inIndia, runJob, type CourtOrder, type Doc, type Job, type Task } from "@/lib/api";

const EMPTY = { title: "", order_date: "", document_id: "", judge: "" };

export default function CourtOrders({ matterId, canEdit, hearings, onRead }: { matterId: string; canEdit: boolean; hearings: Task[]; onRead: () => void }) {
  const [orders, setOrders] = useState<CourtOrder[]>([]);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [form, setForm] = useState<typeof EMPTY | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [job, setJob] = useState<Job | undefined>();
  const [info, setInfo] = useState<string | null>(null);
  const base = `/matters/${matterId}/orders`;

  const load = useCallback(() => api<CourtOrder[]>(base).then(setOrders).catch((e) => setInfo(e.message)), [base]);
  useEffect(() => {
    load();
    api<Doc[]>(`/matters/${matterId}/documents`).then((all) => setDocs(all.filter((d) => d.status === "ready"))).catch((e) => setInfo(e.message));
  }, [load, matterId]);

  async function act(work: () => Promise<string | void>) {
    setInfo(null);
    try {
      const said = await work();
      if (said) setInfo(said);
      await load();
    } catch (e) {
      setInfo((e as Error).message);
    }
  }

  const readDirections = (o: CourtOrder) =>
    act(async () => {
      setBusy(o.id);
      try {
        const r = await runJob<{ created: number; notice: string | null }>(`${base}/${o.id}/directions`, null, setJob);
        onRead();
        return [r.created ? `${r.created} direction${r.created > 1 ? "s" : ""} found. Review them above.` : "No new directions found.", r.notice].filter(Boolean).join(" ");
      } finally {
        setBusy(null);
        setJob(undefined);
      }
    });

  return (
    <div className="panel stack">
      <div className="row">
        <h3 className="grow" style={{ margin: 0 }}>Court orders</h3>
        {canEdit && (
          <>
            <button className="secondary" onClick={() => act(async () => {
              const found = await api<CourtOrder[]>(`${base}/find`, { method: "POST" });
              return found.length ? `${found.length} added from the documents. Check each date.` : "No other orders among the documents.";
            })}>Find orders in documents</button>
            <button className="secondary" onClick={() => setForm(form ? null : EMPTY)}>{form ? "Cancel" : "Add order"}</button>
          </>
        )}
      </div>
      {info && <div className="notice">{info}</div>}
      {form && (
        <form className="row" onSubmit={(e) => { e.preventDefault(); act(async () => {
          await api(base, { method: "POST", json: { title: form.title, order_date: form.order_date || null, document_id: form.document_id || null, judge: form.judge || null } });
          setForm(null);
        }); }}>
          <input className="grow" aria-label="Order" placeholder="e.g. Order on interim application" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required />
          <input type="date" aria-label="Date of the order" value={form.order_date} onChange={(e) => setForm({ ...form, order_date: e.target.value })} style={{ width: 160 }} />
          <input aria-label="Judge" placeholder="Judge, optional" value={form.judge} onChange={(e) => setForm({ ...form, judge: e.target.value })} style={{ width: 180 }} />
          <select aria-label="Document of the order" value={form.document_id} onChange={(e) => setForm({ ...form, document_id: e.target.value })} style={{ width: 200 }}>
            <option value="">No document yet</option>
            {docs.map((d) => <option key={d.id} value={d.id}>{d.filename}</option>)}
          </select>
          <button>Save order</button>
        </form>
      )}
      {orders.length === 0 && <div className="muted">No orders yet.</div>}
      {orders.map((o) => {
        const hearing = hearings.find((h) => h.id === o.hearing_id);
        return (
          <div key={o.id} className="row" data-testid="order">
            <div className="grow">
              {o.document_id ? <Link href={`/matters/${matterId}/documents/${o.document_id}`}>{o.title}</Link> : o.title}
              {o.judge && <span className="muted">, {o.judge}</span>}
              {hearing && <div className="small muted">Made at the hearing: {hearing.title}</div>}
              {o.origin === "court_source" && <div className="small muted">Listed by {o.source_name}{o.source_as_of && `, data of ${inIndia(o.source_as_of)}`}. Not a copy of the order.</div>}
            </div>
            {canEdit ? (
              <input type="date" aria-label={`Date of ${o.title}`} value={o.order_date ?? ""} style={{ width: 160 }}
                onChange={(e) => act(async () => { await api(`${base}/${o.id}`, { method: "PATCH", json: { order_date: e.target.value || null } }); })} />
            ) : <span>{o.order_date}</span>}
            {!o.date_confirmed && (
              <span className="badge warn">check the date</span>
            )}
            {canEdit && !o.date_confirmed && <button className="ghost" onClick={() => act(async () => { await api(`${base}/${o.id}`, { method: "PATCH", json: { order_date: o.order_date } }); })}>Date is right</button>}
            {canEdit && !o.document_id && (
              <select aria-label={`Document of ${o.title}`} value="" style={{ width: 180 }} onChange={(e) => act(async () => { await api(`${base}/${o.id}`, { method: "PATCH", json: { document_id: e.target.value } }); })}>
                <option value="">Attach document</option>
                {docs.map((d) => <option key={d.id} value={d.id}>{d.filename}</option>)}
              </select>
            )}
            {canEdit && o.document_id && <button className="secondary" disabled={!!busy} onClick={() => readDirections(o)}>{busy === o.id ? "Reading…" : "Read directions"}</button>}
            {canEdit && <button className="ghost danger" onClick={() => confirm("Remove this entry? The document stays.") && act(async () => { await api(`${base}/${o.id}`, { method: "DELETE" }); onRead(); })}>Remove</button>}
          </div>
        );
      })}
      {busy && <JobStatus job={job} />}
    </div>
  );
}
