"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Empty from "@/components/Empty";
import Loading from "@/components/Loading";
import { api, day, parseParties, type Matter } from "@/lib/api";

const EMPTY = { title: "", court: "", case_number: "", cnr: "", practice_area: "", jurisdiction: "", description: "", parties: "" };

export default function MattersPage() {
  const [matters, setMatters] = useState<Matter[] | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("active");
  const [showNew, setShowNew] = useState(false);
  const [form, setForm] = useState(EMPTY);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (status) p.set("status", status);
    api<Matter[]>(`/matters?${p}`).then(setMatters).catch((e) => setError(e.message));
  }, [q, status]);

  useEffect(() => {
    const t = setTimeout(load, 200);
    return () => clearTimeout(t);
  }, [load]);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const parties = parseParties(form.parties);
      const body = Object.fromEntries(Object.entries({ ...form, parties: undefined }).filter(([, v]) => v));
      await api("/matters", { method: "POST", json: { ...body, parties } });
      setForm(EMPTY);
      setShowNew(false);
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const set = (k: keyof typeof EMPTY) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setForm({ ...form, [k]: e.target.value });

  return (
    <div className="stack">
      <div className="row">
        <div className="grow">
          <h1>Matters</h1>
          <div className="muted">Each matter is an isolated workspace: documents, chronology, research and tasks.</div>
        </div>
        <button onClick={() => setShowNew(!showNew)}>{showNew ? "Cancel" : "New matter"}</button>
      </div>

      {showNew && (
        <form className="panel stack" onSubmit={create}>
          <div>
            <label>Title *</label>
            <input value={form.title} onChange={set("title")} required placeholder="e.g. Acme Traders v. Zenith Supplies" />
          </div>
          <div className="grid2">
            <div>
              <label>Court</label>
              <input value={form.court} onChange={set("court")} placeholder="High Court of Delhi" />
            </div>
            <div>
              <label>Case number</label>
              <input value={form.case_number} onChange={set("case_number")} placeholder="CS (COMM) 123/2023" />
            </div>
            <div>
              <label htmlFor="cnr">CNR</label>
              <input id="cnr" value={form.cnr} onChange={set("cnr")} placeholder="16 letters and digits, if the case has one" />
            </div>
            <div>
              <label>Practice area</label>
              <input value={form.practice_area} onChange={set("practice_area")} placeholder="Commercial" />
            </div>
            <div>
              <label>Jurisdiction</label>
              <input value={form.jurisdiction} onChange={set("jurisdiction")} placeholder="Delhi" />
            </div>
          </div>
          <div>
            <label>Parties (one per line, "Name - role")</label>
            <textarea value={form.parties} onChange={set("parties")} placeholder={"Acme Traders - Plaintiff\nZenith Supplies - Defendant"} />
          </div>
          <div>
            <label>Notes</label>
            <textarea value={form.description} onChange={set("description")} />
          </div>
          <div>
            <button>Create matter</button>
          </div>
        </form>
      )}

      {error && <div className="error">{error}</div>}

      <div className="row">
        <input className="grow" aria-label="Search matters" placeholder="Search title, party, case number, court…" value={q} onChange={(e) => setQ(e.target.value)} style={{ maxWidth: 420 }} />
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: 160 }}>
          <option value="active">Active</option>
          <option value="closed">Closed</option>
          <option value="archived">Archived</option>
          <option value="">All</option>
        </select>
      </div>

      {!matters && !error && <Loading />}
      {matters?.length === 0 && (
        <div className="panel">
          {q || status !== "active" ? (
            <Empty title="No matter found"><p>Nothing matches this search and status. Try fewer words, or choose All.</p></Empty>
          ) : (
            <Empty title="No matters yet">
              <p>A matter holds one case: its papers, dates, evidence and drafts. Create it first, then upload the case file.</p>
              {!showNew && <button onClick={() => setShowNew(true)}>Create your first matter</button>}
            </Empty>
          )}
        </div>
      )}
      {matters && matters.length > 0 && <div className="panel" style={{ padding: 0 }}>
        <table className="list">
          <thead>
            <tr>
              <th>Matter</th>
              <th>Court</th>
              <th>Case no.</th>
              <th>Area</th>
              <th>Docs</th>
              <th>Updated</th>
            </tr>
          </thead>
          <tbody>
            {matters.map((m) => (
              <tr key={m.id}>
                <td>
                  <Link href={`/matters/${m.id}`}>{m.title}</Link>
                  {m.permission === "view" && <span className="badge" style={{ marginLeft: 6 }}>view only</span>}
                </td>
                <td>{m.court ?? <span className="muted">-</span>}</td>
                <td className="nowrap">{m.case_number ?? ""}</td>
                <td>{m.practice_area ?? ""}</td>
                <td>{m.document_count}</td>
                <td className="muted nowrap">{day(m.updated_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>}
    </div>
  );
}
