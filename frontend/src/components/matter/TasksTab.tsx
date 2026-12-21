"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type Task } from "@/lib/api";

export default function TasksTab({ matterId, canEdit }: { matterId: string; canEdit: boolean }) {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [form, setForm] = useState({ kind: "task", title: "", due_date: "", notes: "" });

  const load = useCallback(() => api<Task[]>(`/matters/${matterId}/tasks`).then(setTasks), [matterId]);
  useEffect(() => {
    load();
  }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    await api(`/matters/${matterId}/tasks`, { method: "POST", json: { ...form, due_date: form.due_date || null, notes: form.notes || null } });
    setForm({ kind: "task", title: "", due_date: "", notes: "" });
    load();
  }

  const today = new Date().toISOString().slice(0, 10);

  return (
    <div className="stack">
      <div className="muted">Hearing dates and tasks are entered by you; Vidhi does not file, submit or act on deadlines automatically.</div>
      {canEdit && (
        <form className="panel row" onSubmit={add}>
          <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })} style={{ width: 120 }}>
            <option value="task">Task</option>
            <option value="hearing">Hearing</option>
          </select>
          <input className="grow" placeholder={form.kind === "hearing" ? "e.g. Arguments on interim application" : "e.g. Draft rejoinder"} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} required />
          <input type="date" value={form.due_date} onChange={(e) => setForm({ ...form, due_date: e.target.value })} style={{ width: 160 }} />
          <input placeholder="Notes" value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} style={{ width: 220 }} />
          <button>Add</button>
        </form>
      )}
      <div className="panel" style={{ padding: 0 }}>
        <table>
          <thead>
            <tr>
              <th />
              <th>Item</th>
              <th>Date</th>
              <th>Notes</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {tasks.map((t) => (
              <tr key={t.id} style={{ opacity: t.status === "done" ? 0.55 : 1 }}>
                <td style={{ width: 30 }}>
                  <input
                    type="checkbox"
                    checked={t.status === "done"}
                    disabled={!canEdit}
                    onChange={(e) => api(`/matters/${matterId}/tasks/${t.id}`, { method: "PATCH", json: { status: e.target.checked ? "done" : "open" } }).then(load)}
                  />
                </td>
                <td>
                  <span className={`badge ${t.kind === "hearing" ? "" : "ok"}`}>{t.kind}</span> {t.title}
                </td>
                <td>
                  {t.due_date ?? <span className="muted">-</span>}
                  {t.due_date && t.status !== "done" && t.due_date < today && <span className="badge bad" style={{ marginLeft: 6 }}>overdue</span>}
                </td>
                <td className="small">{t.notes}</td>
                <td>
                  {canEdit && (
                    <button className="ghost" onClick={() => api(`/matters/${matterId}/tasks/${t.id}`, { method: "DELETE" }).then(load)}>
                      Remove
                    </button>
                  )}
                </td>
              </tr>
            ))}
            {tasks.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">No tasks or hearings yet.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
