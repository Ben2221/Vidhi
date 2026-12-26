"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import NotesAndActivity from "@/components/matter/NotesAndActivity";
import { api, parseParties, writeParties, type Access, type Client, type Matter } from "@/lib/api";

export default function OverviewTab({ matter, onChange }: { matter: Matter; onChange: () => void }) {
  const router = useRouter();
  const [form, setForm] = useState({
    title: matter.title,
    court: matter.court ?? "",
    case_number: matter.case_number ?? "",
    cnr: matter.cnr ?? "",
    practice_area: matter.practice_area ?? "",
    jurisdiction: matter.jurisdiction ?? "",
    description: matter.description ?? "",
    status: matter.status,
    parties: writeParties(matter.parties),
    lead_id: matter.lead_id ?? "",
  });
  const [clients, setClients] = useState<Client[]>([]);
  const [linkTo, setLinkTo] = useState<Record<string, string>>(Object.fromEntries(matter.parties.map((p) => [p.name, p.client_id ?? ""])));
  const [access, setAccess] = useState<Access[]>([]);
  const [share, setShare] = useState({ email: "", permission: "edit" });
  const [msg, setMsg] = useState<string | null>(null);
  const isOwner = matter.permission === "owner";
  const canEdit = isOwner || matter.permission === "edit";

  const loadAccess = useCallback(() => api<Access[]>(`/matters/${matter.id}/access`).then(setAccess), [matter.id]);
  useEffect(() => {
    loadAccess();
    api<Client[]>("/clients").then(setClients).catch(() => undefined); // without the list, links can still be read
  }, [loadAccess]);
  const parties = parseParties(form.parties);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      const json = { ...form, lead_id: form.lead_id || null, parties: parties.map((p) => ({ ...p, client_id: linkTo[p.name] || null })) };
      await api(`/matters/${matter.id}`, { method: "PATCH", json });
      setMsg("Saved");
      onChange();
    } catch (err) {
      setMsg((err as Error).message);
    }
  }

  async function grant(e: React.FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      await api(`/matters/${matter.id}/access`, { method: "POST", json: share });
      setShare({ email: "", permission: "edit" });
      loadAccess();
    } catch (err) {
      setMsg((err as Error).message);
    }
  }

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
    setForm({ ...form, [k]: e.target.value });

  return (
    <div className="grid2" style={{ alignItems: "start" }}>
      <form className="panel stack" onSubmit={save}>
        <h3 style={{ margin: 0 }}>Matter profile</h3>
        {matter.hold_reason && <div className="notice">On hold: {matter.hold_reason}. Nothing in this matter can be deleted until an owner or admin of the firm releases it.</div>}
        <div><label>Title</label><input value={form.title} onChange={set("title")} disabled={!canEdit} /></div>
        <div><label>Court</label><input value={form.court} onChange={set("court")} disabled={!canEdit} /></div>
        <div><label>Case number</label><input value={form.case_number} onChange={set("case_number")} disabled={!canEdit} /></div>
        <div><label htmlFor="cnr">CNR</label><input id="cnr" value={form.cnr} onChange={set("cnr")} disabled={!canEdit} placeholder="16 letters and digits, from the court's case status page" /></div>
        <div><label>Practice area</label><input value={form.practice_area} onChange={set("practice_area")} disabled={!canEdit} /></div>
        <div><label>Jurisdiction</label><input value={form.jurisdiction} onChange={set("jurisdiction")} disabled={!canEdit} /></div>
        <div>
          <label>Status</label>
          <select value={form.status} onChange={set("status")} disabled={!canEdit}>
            <option value="active">Active</option>
            <option value="closed">Closed</option>
            <option value="archived">Archived</option>
          </select>
        </div>
        <div><label>Notes</label><textarea value={form.description} onChange={set("description")} disabled={!canEdit} /></div>
        <div>
          <label htmlFor="lead">Responsible</label>
          <select id="lead" value={form.lead_id} onChange={set("lead_id")} disabled={!canEdit}>
            <option value="">Nobody named</option>
            {access.map((a) => <option key={a.user_id} value={a.user_id}>{a.name}</option>)}
            {form.lead_id && !access.some((a) => a.user_id === form.lead_id) && <option value={form.lead_id}>An owner or admin</option>}
          </select>
        </div>
        <div>
          <label htmlFor="parties">Parties (one per line, &quot;Name - role&quot;)</label>
          <textarea id="parties" value={form.parties} onChange={set("parties")} disabled={!canEdit} />
        </div>
        {clients.length > 0 && parties.map((p) => (
          <div key={p.name} className="row small">
            <span className="grow">{p.name}</span>
            <select aria-label={`Client record of ${p.name}`} value={linkTo[p.name] ?? ""} onChange={(e) => setLinkTo({ ...linkTo, [p.name]: e.target.value })} disabled={!canEdit} style={{ width: 220 }}>
              <option value="">Not our client</option>
              {clients.map((c) => <option key={c.id} value={c.id}>Our client: {c.name}</option>)}
              {linkTo[p.name] && !clients.some((c) => c.id === linkTo[p.name]) && <option value={linkTo[p.name]}>Our client</option>}
            </select>
          </div>
        ))}
        {canEdit && <div><button>Save</button> {msg === "Saved" && <span className="muted">Saved</span>}</div>}
      </form>

      <div className="stack">
        <div className="panel stack">
          <h3 style={{ margin: 0 }}>Who can access this matter</h3>
          <div className="muted small">Owners and admins of your organization can always see every matter.</div>
          <table>
            <tbody>
              {access.map((a) => (
                <tr key={a.user_id}>
                  <td>{a.name}<div className="muted small">{a.email}</div></td>
                  <td><span className="badge">{a.permission}</span>{a.expires_at && <div className="small muted">until {new Date(a.expires_at).toLocaleDateString("en-IN")}</div>}</td>
                  <td>
                    {isOwner && (
                      <button className="ghost" onClick={() => api(`/matters/${matter.id}/access/${a.user_id}`, { method: "DELETE" }).then(loadAccess)}>
                        Remove
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {isOwner && (
            <form className="row" onSubmit={grant}>
              <input className="grow" type="email" placeholder="colleague@yourchambers.in" value={share.email} onChange={(e) => setShare({ ...share, email: e.target.value })} required />
              <select value={share.permission} onChange={(e) => setShare({ ...share, permission: e.target.value })} style={{ width: 100 }}>
                <option value="view">View</option>
                <option value="edit">Edit</option>
                <option value="owner">Owner</option>
              </select>
              <button>Share</button>
            </form>
          )}
          {msg && msg !== "Saved" && <div className="error">{msg}</div>}
        </div>

        <NotesAndActivity matterId={matter.id} canEdit={canEdit} isOwner={isOwner} />

        {isOwner && (
          <div className="panel stack">
            <h3 style={{ margin: 0, color: "var(--bad)" }}>Delete matter</h3>
            <div className="muted small">Permanently deletes the matter, its original documents, extracted text, chronology, tasks and drafts. Export first if you need a copy.</div>
            <div>
              <button
                className="danger"
                disabled={!!matter.hold_reason}
                onClick={async () => {
                  if (prompt(`Type the matter title to confirm deletion:\n${matter.title}`) === matter.title) {
                    await api(`/matters/${matter.id}`, { method: "DELETE" }).then(() => router.replace("/matters"), (x) => setMsg(x.message));
                  }
                }}
              >
                Delete permanently
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
