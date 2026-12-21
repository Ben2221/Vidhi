"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, type Matter } from "@/lib/api";

type Access = { user_id: string; email: string; name: string; permission: string; expires_at: string | null };

export default function OverviewTab({ matter, onChange }: { matter: Matter; onChange: () => void }) {
  const router = useRouter();
  const [form, setForm] = useState({
    title: matter.title,
    court: matter.court ?? "",
    case_number: matter.case_number ?? "",
    practice_area: matter.practice_area ?? "",
    jurisdiction: matter.jurisdiction ?? "",
    description: matter.description ?? "",
    status: matter.status,
  });
  const [access, setAccess] = useState<Access[]>([]);
  const [share, setShare] = useState({ email: "", permission: "edit" });
  const [msg, setMsg] = useState<string | null>(null);
  const isOwner = matter.permission === "owner";
  const canEdit = isOwner || matter.permission === "edit";

  const loadAccess = useCallback(() => api<Access[]>(`/matters/${matter.id}/access`).then(setAccess), [matter.id]);
  useEffect(() => {
    loadAccess();
  }, [loadAccess]);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    await api(`/matters/${matter.id}`, { method: "PATCH", json: form });
    setMsg("Saved");
    onChange();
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
        <div><label>Title</label><input value={form.title} onChange={set("title")} disabled={!canEdit} /></div>
        <div><label>Court</label><input value={form.court} onChange={set("court")} disabled={!canEdit} /></div>
        <div><label>Case number</label><input value={form.case_number} onChange={set("case_number")} disabled={!canEdit} /></div>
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
        {matter.parties.length > 0 && (
          <div>
            <label>Parties</label>
            {matter.parties.map((p, i) => <div key={i}>{p.name} <span className="muted">{p.role}</span></div>)}
          </div>
        )}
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
                  <td><span className="badge">{a.permission}</span>{a.expires_at && <div className="small muted">until {new Date(a.expires_at).toLocaleDateString()}</div>}</td>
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

        {isOwner && (
          <div className="panel stack">
            <h3 style={{ margin: 0, color: "var(--bad)" }}>Delete matter</h3>
            <div className="muted small">Permanently deletes the matter, its original documents, extracted text, chronology, tasks and drafts. Export first if you need a copy.</div>
            <div>
              <button
                className="danger"
                onClick={async () => {
                  if (prompt(`Type the matter title to confirm deletion:\n${matter.title}`) === matter.title) {
                    await api(`/matters/${matter.id}`, { method: "DELETE" });
                    router.replace("/matters");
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
