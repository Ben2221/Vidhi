"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import CourtHolidays from "@/components/CourtHolidays";
import { useMe } from "@/components/Shell";
import QualityReport from "@/components/QualityReport";
import Retention from "@/components/Retention";
import TreatmentReview from "@/components/TreatmentReview";
import Loading from "@/components/Loading";
import { api, type Doc } from "@/lib/api";

type Member = { user_id: string; email: string; name: string; role: string; status: string };
type AuditRow = { id: string; actor_id: string | null; action: string; resource_type: string; resource_id: string | null; outcome: string; detail: object; created_at: string };
type Pending = { id: string; title: string; status: string; error: string | null };
type LegalSource = { id: string; name: string; canonical_url: string | null; access_method: string; terms_review_date: string | null; terms_reviewed_by: string | null; commercial_use: string; redistribution: string; attribution: string | null; notes: string | null };
type Stats = { matters: number; documents: number; documents_failed: number; documents_quarantined: number; pages_low_confidence: number; ai_runs: Record<string, { count: number; total_latency_ms: number }>; ai_feedback: Record<string, number> };

const TABS = ["Overview", "Team", "Court holidays", "Ingestion jobs", "Retention", "Quality", "Audit log", "Legal corpus"] as const;

export default function AdminPage() {
  const me = useMe();
  const tenantAdmin = me?.role === "owner" || me?.role === "admin";
  const [tab, setTab] = useState<(typeof TABS)[number]>(tenantAdmin ? "Overview" : "Legal corpus");
  const tabs = TABS.filter((t) => (t === "Legal corpus" ? true : tenantAdmin));

  return (
    <div>
      <h1>Administration</h1>
      <div className="tabs">
        {tabs.map((t) => (
          <button key={t} className={t === tab ? "active" : ""} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      {tab === "Overview" && <Overview />}
      {tab === "Team" && <Team />}
      {tab === "Court holidays" && <CourtHolidays />}
      {tab === "Retention" && <Retention isOwner={me?.role === "owner"} />}
      {tab === "Quality" && <QualityReport />}
      {tab === "Ingestion jobs" && <Ingestion />}
      {tab === "Audit log" && <Audit />}
      {tab === "Legal corpus" && <Corpus canEdit={!!me?.is_platform_admin} />}
    </div>
  );
}

function Overview() {
  const [s, setS] = useState<Stats | null>(null);
  useEffect(() => {
    api<Stats>("/admin/stats").then(setS);
  }, []);
  if (!s) return <Loading />;
  return (
    <div className="stack">
      <div className="grid2">
        <div className="panel"><div className="muted small">Matters</div><h1>{s.matters}</h1></div>
        <div className="panel"><div className="muted small">Documents</div><h1>{s.documents}</h1><div className="small">{s.documents_failed} failed · {s.documents_quarantined} quarantined · {s.pages_low_confidence} low-confidence pages</div></div>
      </div>
      <div className="panel">
        <h3 style={{ marginTop: 0 }}>AI usage</h3>
        <table>
          <thead><tr><th>Workflow</th><th>Runs</th><th>Avg latency</th></tr></thead>
          <tbody>
            {Object.entries(s.ai_runs).map(([w, v]) => (
              <tr key={w}><td>{w}</td><td>{v.count}</td><td>{v.count ? Math.round(v.total_latency_ms / v.count) : 0} ms</td></tr>
            ))}
          </tbody>
        </table>
        <div className="small muted" style={{ marginTop: 8 }}>
          Lawyer feedback: {Object.entries(s.ai_feedback).map(([k, v]) => `${k} ${v}`).join(" · ") || "none yet"}
        </div>
      </div>
      <UsagePanel />
    </div>
  );
}

type Usage = { user_daily_limit: number; firm_monthly_limit: number; firm_used_this_month: number; rows: { user_id: string; name: string; workflow: string; calls: number; input_tokens: number; output_tokens: number }[] };

function UsagePanel() {
  const [u, setU] = useState<Usage | null>(null);
  useEffect(() => {
    api<Usage>("/admin/usage").then(setU);
  }, []);
  if (!u) return null;
  const n = (x: number) => x.toLocaleString("en-IN");
  return (
    <div className="panel">
      <h3 style={{ marginTop: 0 }}>AI use in the last 30 days</h3>
      <div className="small muted">
        This month the firm has used {n(u.firm_used_this_month)} tokens{u.firm_monthly_limit ? ` of ${n(u.firm_monthly_limit)}` : ""}.
        {u.user_daily_limit ? ` Each person may use ${n(u.user_daily_limit)} a day.` : ""}
      </div>
      <table>
        <thead><tr><th>Person</th><th>Workflow</th><th>Model calls</th><th>Tokens in</th><th>Tokens out</th></tr></thead>
        <tbody>
          {u.rows.map((r) => (
            <tr key={r.user_id + r.workflow}><td>{r.name}</td><td>{r.workflow.replaceAll("_", " ")}</td><td>{n(r.calls)}</td><td>{n(r.input_tokens)}</td><td>{n(r.output_tokens)}</td></tr>
          ))}
          {u.rows.length === 0 && <tr><td colSpan={5} className="muted">No model calls.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}

function Team() {
  const [members, setMembers] = useState<Member[]>([]);
  const me = useMe();
  const [invites, setInvites] = useState<Invite[]>([]);
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [form, setForm] = useState({ email: "", role: "advocate" });
  const [link, setLink] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    api<Member[]>("/team/members").then(setMembers);
    api<Invite[]>("/team/invitations").then(setInvites);
    api<Policy>("/team/policy").then(setPolicy);
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const inv = await api<Invite>("/team/invitations", { method: "POST", json: form });
      setLink(inv.url);
      setForm({ email: "", role: "advocate" });
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <div className="stack">
      <form className="panel row" onSubmit={add}>
        <input className="grow" type="email" placeholder="E-mail" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required />
        <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} style={{ width: 130 }}>
          <option value="advocate">Advocate</option>
          <option value="staff">Staff</option>
          <option value="reviewer">Reviewer</option>
          <option value="admin">Admin</option>
        </select>
        <button>Invite</button>
      </form>
      {link && (
        <div className="notice">
          This server does not send e-mail. Give this link to the person you invited, and to nobody else. It works once, for seven days, and is not shown again.
          <div className="mono" style={{ overflowWrap: "anywhere", marginTop: 6 }}>{link}</div>
        </div>
      )}
      {invites.length > 0 && (
        <div className="panel">
          <h3 style={{ marginTop: 0 }}>Waiting for a reply</h3>
          {invites.map((i) => (
            <div key={i.id} className="row small">
              <span className="grow">{i.email} · {i.role} · until {new Date(i.expires_at).toLocaleDateString("en-IN")}</span>
              <button className="ghost" onClick={() => api(`/team/invitations/${i.id}`, { method: "DELETE" }).then(load)}>Withdraw</button>
            </div>
          ))}
        </div>
      )}
      {error && <div className="error">{error}</div>}
      <div className="muted small">Owners and admins see every matter. Advocates, staff and reviewers only see matters shared with them.</div>
      <div className="panel" style={{ padding: 0 }}>
        <table>
          <thead><tr><th>Name</th><th>E-mail</th><th>Role</th><th>Status</th></tr></thead>
          <tbody>
            {members.map((m) => (
              <tr key={m.user_id}>
                <td>{m.name}</td>
                <td>{m.email}</td>
                <td>
                  <select value={m.role} onChange={(e) => api(`/team/members/${m.user_id}`, { method: "PATCH", json: { role: e.target.value } }).then(load).catch((x) => setError(x.message))} style={{ width: 130 }}>
                    {["owner", "admin", "advocate", "staff", "reviewer"].map((r) => <option key={r}>{r}</option>)}
                  </select>
                </td>
                <td>
                  <button className="ghost" onClick={() => api(`/team/members/${m.user_id}`, { method: "PATCH", json: { status: m.status === "active" ? "suspended" : "active" } }).then(load).catch((x) => setError(x.message))}>
                    {m.status === "active" ? "Active - suspend" : "Suspended - reactivate"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {policy && (
        <div className="panel stack">
          <h3 style={{ margin: 0 }}>Firm settings</h3>
          {POLICY_TEXT.map(([key, text]) => (
            <label key={key} style={{ display: "flex", gap: 6, alignItems: "center", margin: 0 }}>
              <input
                type="checkbox"
                checked={policy[key]}
                disabled={me?.role !== "owner"}
                style={{ width: "auto" }}
                onChange={(e) => api<Policy>("/team/policy", { method: "PATCH", json: { [key]: e.target.checked } }).then(setPolicy).catch((x) => setError(x.message))}
              />
              {text}
            </label>
          ))}
          {me?.role !== "owner" && <div className="small muted">Only an owner can change these.</div>}
        </div>
      )}
    </div>
  );
}

type Invite = { id: string; email: string; role: string; expires_at: string; url: string | null };
type Policy = { viewers_can_export: boolean; require_admin_mfa: boolean };
const POLICY_TEXT: [keyof Policy, string][] = [
  ["require_admin_mfa", "Owners and admins must use an authenticator app"],
  ["viewers_can_export", "People with view-only access may export a whole matter"],
];

function Ingestion() {
  const [docs, setDocs] = useState<Doc[]>([]);
  const load = useCallback(() => api<Doc[]>("/admin/ingestion").then(setDocs), []);
  useEffect(() => {
    load();
  }, [load]);
  return (
    <div className="panel" style={{ padding: 0 }}>
      <table>
        <thead><tr><th>Document</th><th>Status</th><th>Attempts</th><th>Error</th><th /></tr></thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.id}>
              <td><Link href={`/matters/${d.matter_id}`}>{d.filename}</Link></td>
              <td>
                <span className={`badge ${d.status === "failed" || d.status === "quarantined" ? "bad" : "warn"}`}>{d.status}</span>
                {d.scan_detail && <div className="small">{d.scan_detail}</div>}
                {d.next_attempt_at && d.status === "queued" && <div className="small muted">next try {new Date(d.next_attempt_at).toLocaleString("en-IN")}</div>}
              </td>
              <td>{d.attempts}</td>
              <td className="small">{d.error}</td>
              <td>{d.status === "failed" && <button className="ghost" onClick={() => api(`/matters/${d.matter_id}/documents/${d.id}/retry`, { method: "POST" }).then(load)}>Retry</button>}</td>
            </tr>
          ))}
          {docs.length === 0 && <tr><td colSpan={5} className="muted">All documents processed.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}

function Audit() {
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [action, setAction] = useState("");
  useEffect(() => {
    api<AuditRow[]>(`/admin/audit${action ? `?action=${encodeURIComponent(action)}` : ""}`).then(setRows);
  }, [action]);
  return (
    <div className="stack">
      <input placeholder="Filter by action prefix, e.g. document. or ai." value={action} onChange={(e) => setAction(e.target.value)} style={{ maxWidth: 360 }} />
      <div className="panel" style={{ padding: 0 }}>
        <table>
          <thead><tr><th>Time</th><th>Action</th><th>Resource</th><th>Outcome</th><th>Detail</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td className="small">{new Date(r.created_at).toLocaleString("en-IN")}</td>
                <td className="mono">{r.action}</td>
                <td className="small">{r.resource_type} <span className="mono muted">{r.resource_id?.slice(0, 10)}</span></td>
                <td><span className={`badge ${r.outcome === "success" ? "ok" : "bad"}`}>{r.outcome}</span></td>
                <td className="mono small" style={{ maxWidth: 380, overflow: "hidden", textOverflow: "ellipsis" }}>{JSON.stringify(r.detail)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const EMPTY_SOURCE = { name: "", owner: "", canonical_url: "", jurisdiction: "", access_method: "manual_upload", terms_reviewed_by: "", terms_review_date: "", commercial_use: "unknown", redistribution: "unknown", attribution: "", notes: "" };

function Corpus({ canEdit }: { canEdit: boolean }) {
  const [sources, setSources] = useState<LegalSource[]>([]);
  const [src, setSrc] = useState(EMPTY_SOURCE);
  const [editId, setEditId] = useState<string | null>(null);
  const [auth, setAuth] = useState({ source_id: "", authority_type: "judgment", title: "", citation: "", court_or_issuer: "", jurisdiction: "", decision_date: "", effective_date: "", publication_date: "", source_url: "", supersedes_id: "" });
  const [file, setFile] = useState<File | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending[]>([]);
  const load = useCallback(() => {
    api<LegalSource[]>("/corpus/sources").then(setSources);
    api<Pending[]>("/corpus/authorities").then((all) => setPending(all.filter((x) => x.status !== "ready")));
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  async function saveSource(e: React.FormEvent) {
    e.preventDefault();
    setMsg(null);
    const body = Object.fromEntries(Object.entries(src).map(([k, v]) => [k, v === "" ? null : v]));
    body.name = src.name;
    try {
      await api(editId ? `/corpus/sources/${editId}` : "/corpus/sources", { method: editId ? "PATCH" : "POST", json: body });
      setSrc(EMPTY_SOURCE);
      setEditId(null);
      load();
    } catch (err) {
      setMsg((err as Error).message);
    }
  }

  async function upload(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    setMsg(null);
    const fd = new FormData();
    fd.append("file", file);
    Object.entries(auth).forEach(([k, v]) => v && fd.append(k, v));
    try {
      const a = await api<{ id: string; version: number }>("/corpus/authorities", { method: "POST", body: fd });
      setMsg(`Received authority ${a.id} (v${a.version}). It can be searched once it has been scanned and read.`);
      load();
      setFile(null);
    } catch (err) {
      setMsg((err as Error).message);
    }
  }

  const s = (k: keyof typeof EMPTY_SOURCE) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setSrc({ ...src, [k]: e.target.value });
  const a = (k: keyof typeof auth) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setAuth({ ...auth, [k]: e.target.value });

  return (
    <div className="stack">
      <div className="notice">
        Public visibility is not permission. Record each source&apos;s terms, permitted commercial use and attribution before ingesting from it;
        ingestion is blocked until terms are reviewed. Obtain advice from qualified counsel on source rights.
      </div>
      {msg && <div className="notice">{msg}</div>}
      {canEdit && <TreatmentReview />}
      {pending.length > 0 && (
        <div className="panel">
          <div className="row"><h3 className="grow" style={{ margin: 0 }}>Not searchable yet</h3><button className="ghost" onClick={load}>Refresh</button></div>
          {pending.map((p) => (
            <div key={p.id} className="small"><span className={`badge ${p.status === "queued" ? "warn" : "bad"}`}>{p.status}</span> {p.title}{p.error && `: ${p.error}`}</div>
          ))}
        </div>
      )}
      <div className="panel" style={{ padding: 0 }}>
        <table>
          <thead><tr><th>Source</th><th>Access</th><th>Terms reviewed</th><th>Commercial use</th><th>Redistribution</th><th /></tr></thead>
          <tbody>
            {sources.map((x) => (
              <tr key={x.id}>
                <td>{x.name}<div className="small">{x.canonical_url && <a href={x.canonical_url} target="_blank" rel="noreferrer noopener">{x.canonical_url}</a>}</div></td>
                <td>{x.access_method.replaceAll("_", " ")}</td>
                <td>{x.terms_review_date ? `${x.terms_review_date} by ${x.terms_reviewed_by ?? "?"}` : <span className="badge warn">not reviewed</span>}</td>
                <td><span className={`badge ${x.commercial_use === "allowed" ? "ok" : x.commercial_use === "restricted" ? "bad" : "warn"}`}>{x.commercial_use}</span></td>
                <td>{x.redistribution}</td>
                <td>{canEdit && <button className="ghost" onClick={() => { setEditId(x.id); setSrc(Object.fromEntries(Object.keys(EMPTY_SOURCE).map((k) => [k, (x as unknown as Record<string, string | null>)[k] ?? ""])) as typeof EMPTY_SOURCE); }}>Edit</button>}</td>
              </tr>
            ))}
            {sources.length === 0 && <tr><td colSpan={6} className="muted">No sources registered.</td></tr>}
          </tbody>
        </table>
      </div>

      {canEdit && (
        <>
          <form className="panel stack" onSubmit={saveSource}>
            <h3 style={{ margin: 0 }}>{editId ? "Update source" : "Register a source"}</h3>
            <div className="grid2">
              <div><label>Name *</label><input value={src.name} onChange={s("name")} required placeholder="India Code" /></div>
              <div><label>Canonical URL</label><input value={src.canonical_url} onChange={s("canonical_url")} placeholder="https://www.indiacode.nic.in/" /></div>
              <div><label>Owner</label><input value={src.owner} onChange={s("owner")} /></div>
              <div><label>Jurisdiction</label><input value={src.jurisdiction} onChange={s("jurisdiction")} /></div>
              <div>
                <label>Access method</label>
                <select value={src.access_method} onChange={s("access_method")}>
                  <option value="manual_upload">Manual upload</option><option value="api">API</option><option value="bulk_download">Bulk download</option><option value="permitted_automated">Permitted automated retrieval</option>
                </select>
              </div>
              <div><label>Terms reviewed by</label><input value={src.terms_reviewed_by} onChange={s("terms_reviewed_by")} /></div>
              <div><label>Terms review date</label><input type="date" value={src.terms_review_date} onChange={s("terms_review_date")} /></div>
              <div>
                <label>Commercial use</label>
                <select value={src.commercial_use} onChange={s("commercial_use")}><option>unknown</option><option>allowed</option><option>restricted</option></select>
              </div>
              <div>
                <label>Redistribution</label>
                <select value={src.redistribution} onChange={s("redistribution")}><option>unknown</option><option>allowed</option><option>restricted</option></select>
              </div>
              <div><label>Attribution required</label><input value={src.attribution} onChange={s("attribution")} /></div>
            </div>
            <div><label>Notes (rate limits, update frequency, contact for permissions)</label><input value={src.notes} onChange={s("notes")} /></div>
            <div className="row"><button>{editId ? "Update" : "Register"}</button>{editId && <button type="button" className="ghost" onClick={() => { setEditId(null); setSrc(EMPTY_SOURCE); }}>Cancel</button>}</div>
          </form>

          <form className="panel stack" onSubmit={upload}>
            <h3 style={{ margin: 0 }}>Add an authority (Act, judgment, rule, notification)</h3>
            <div className="grid2">
              <div>
                <label>Source *</label>
                <select value={auth.source_id} onChange={a("source_id")} required>
                  <option value="">Select…</option>
                  {sources.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
                </select>
              </div>
              <div>
                <label>Type *</label>
                <select value={auth.authority_type} onChange={a("authority_type")}>
                  <option value="judgment">Judgment</option><option value="act">Act</option><option value="rule">Rule</option><option value="notification">Notification</option>
                </select>
              </div>
              <div><label>Title *</label><input value={auth.title} onChange={a("title")} required /></div>
              <div><label>Citation (as officially reported)</label><input value={auth.citation} onChange={a("citation")} /></div>
              <div><label>Court / issuer</label><input value={auth.court_or_issuer} onChange={a("court_or_issuer")} /></div>
              <div><label>Jurisdiction</label><input value={auth.jurisdiction} onChange={a("jurisdiction")} /></div>
              <div><label>Decision date</label><input type="date" value={auth.decision_date} onChange={a("decision_date")} /></div>
              <div><label>Effective / commencement date</label><input type="date" value={auth.effective_date} onChange={a("effective_date")} /></div>
              <div><label>Publication date</label><input type="date" value={auth.publication_date} onChange={a("publication_date")} /></div>
              <div><label>Exact source URL</label><input value={auth.source_url} onChange={a("source_url")} /></div>
              <div><label>Supersedes authority id (new version)</label><input value={auth.supersedes_id} onChange={a("supersedes_id")} /></div>
              <div><label>Official file (PDF/DOCX) *</label><input type="file" accept=".pdf,.docx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} required /></div>
            </div>
            <div className="small muted">Leave unknown metadata blank: unknown is stored as unknown, never guessed.</div>
            <div><button>Ingest</button></div>
          </form>
        </>
      )}
    </div>
  );
}
