"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useMe } from "@/components/Shell";
import Empty from "@/components/Empty";
import { api, type Client } from "@/lib/api";

const EMPTY = { name: "", kind: "person", email: "", phone: "", address: "", notes: "" };
type Detail = Client & { matters: { id: string; title: string; status: string }[] };

export default function ClientsPage() {
  const me = useMe();
  const [clients, setClients] = useState<Client[]>([]);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Detail | null>(null);
  const [form, setForm] = useState<typeof EMPTY | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api<Client[]>(`/clients${q ? `?q=${encodeURIComponent(q)}` : ""}`).then(setClients).catch((e) => setError(e.message)), [q]);
  useEffect(() => {
    const t = setTimeout(load, 200);
    return () => clearTimeout(t);
  }, [load]);

  async function act(work: () => Promise<unknown>) {
    setError(null);
    try {
      await work();
      setForm(null);
      setOpen(null);
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function show(c: Client) {
    setError(null);
    try {
      const d = await api<Detail>(`/clients/${c.id}`);
      setOpen(d);
      setForm({ name: d.name, kind: d.kind, email: d.email ?? "", phone: d.phone ?? "", address: d.address ?? "", notes: d.notes ?? "" });
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => form && setForm({ ...form, [k]: e.target.value });

  return (
    <div className="stack">
      <div className="row">
        <div className="grow">
          <h1>Clients</h1>
          <div className="muted">Clients of the matters you can open, and those you added.</div>
        </div>
        <button onClick={() => { setOpen(null); setForm(form && !open ? null : EMPTY); }}>{form && !open ? "Cancel" : "New client"}</button>
      </div>
      {error && <div className="error">{error}</div>}
      {form && (
        <form
          className="panel stack"
          onSubmit={(e) => {
            e.preventDefault();
            const json = { ...form, email: form.email || null, phone: form.phone || null, address: form.address || null, notes: form.notes || null };
            act(() => api(open ? `/clients/${open.id}` : "/clients", { method: open ? "PUT" : "POST", json }));
          }}
        >
          <div className="grid2">
            <label>Name<input value={form.name} onChange={set("name")} required /></label>
            <label>Kind
              <select value={form.kind} onChange={set("kind")}><option value="person">Person</option><option value="organisation">Organisation</option></select>
            </label>
            <label>E-mail<input type="email" value={form.email} onChange={set("email")} /></label>
            <label>Telephone<input value={form.phone} onChange={set("phone")} /></label>
          </div>
          <label>Address<textarea value={form.address} onChange={set("address")} /></label>
          <label>Notes<textarea value={form.notes} onChange={set("notes")} /></label>
          {open && (
            <div>
              {open.matters.length === 0 ? <span className="muted">No matters you can open.</span> : open.matters.map((m) => <div key={m.id}><Link href={`/matters/${m.id}`}>{m.title}</Link> <span className="badge">{m.status}</span></div>)}
            </div>
          )}
          <div className="row">
            <button>Save client</button>
            {open && me?.can_approve && <button type="button" className="ghost danger" onClick={() => confirm(`Delete ${open.name}?`) && act(() => api(`/clients/${open.id}`, { method: "DELETE" }))}>Delete</button>}
            <button type="button" className="ghost" onClick={() => { setForm(null); setOpen(null); }}>Close</button>
          </div>
        </form>
      )}
      <input aria-label="Search clients" placeholder="Search by name" value={q} onChange={(e) => setQ(e.target.value)} style={{ maxWidth: 420 }} />
      <div className="panel">
        {clients.length === 0 && <Empty title={q ? "No client found" : "No clients yet"}><p>{q ? "No name matches this search." : "Add one here. Approving and converting an enquiry also adds one."}</p></Empty>}
        {clients.length > 0 && (
          <table>
            <tbody>
              {clients.map((c) => (
                <tr key={c.id}>
                  <td><button className="ghost" onClick={() => show(c)}>{c.name}</button></td>
                  <td>{c.kind}</td>
                  <td className="muted small">{[c.phone, c.email].filter(Boolean).join(" · ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
