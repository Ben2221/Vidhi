"use client";

import { useEffect, useState } from "react";
import CalendarFeed from "@/components/CalendarFeed";
import Reminders from "@/components/Reminders";
import SecurityPanel from "@/components/SecurityPanel";
import { useMe } from "@/components/Shell";
import { api, setToken, type Me } from "@/lib/api";

export default function AccountPage() {
  const shellMe = useMe();
  const [fresh, setFresh] = useState<Me | null>(null);
  const me = fresh ?? shellMe;
  const [needs, setNeeds] = useState<string | null>(null);
  useEffect(() => setNeeds(new URLSearchParams(window.location.search).get("needs")), []);
  const [form, setForm] = useState({ current_password: "", new_password: "", confirm: "" });
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (form.new_password !== form.confirm) return setMsg({ ok: false, text: "New passwords do not match" });
    setBusy(true);
    setMsg(null);
    try {
      const r = await api<{ access_token: string }>("/auth/password", {
        method: "POST",
        json: { current_password: form.current_password, new_password: form.new_password },
      });
      setToken(r.access_token);
      setForm({ current_password: "", new_password: "", confirm: "" });
      setMsg({ ok: true, text: "Password changed. You have been signed out everywhere else." });
    } catch (err) {
      setMsg({ ok: false, text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  return (
    <div className="stack" style={{ maxWidth: 560 }}>
      <h1>Account</h1>
      {needs === "mfa_setup" && !me?.mfa_enabled && <div className="notice">Your firm requires owners and admins to use an authenticator app. Set it up below to continue.</div>}
      {needs === "verify_email" && !me?.email_verified && <div className="notice">Confirm your e-mail address to continue.</div>}
      <div className="panel small">
        <div>{me?.name}</div>
        <div className="muted">{me?.email}</div>
        <div className="muted">{me?.tenant_name} · {me?.role}</div>
      </div>
      <form className="panel stack" onSubmit={submit}>
        <h3 style={{ margin: 0 }}>Change password</h3>
        <div>
          <label>Current password</label>
          <input type="password" value={form.current_password} onChange={set("current_password")} required autoComplete="current-password" />
        </div>
        <div>
          <label>New password (at least 10 characters)</label>
          <input type="password" value={form.new_password} onChange={set("new_password")} required minLength={10} autoComplete="new-password" />
        </div>
        <div>
          <label>Confirm new password</label>
          <input type="password" value={form.confirm} onChange={set("confirm")} required minLength={10} autoComplete="new-password" />
        </div>
        {msg && <div className={msg.ok ? "notice" : "error"}>{msg.text}</div>}
        <div>
          <button disabled={busy}>Change password</button>
        </div>
      </form>
      {me && <SecurityPanel me={me} onChange={() => api<Me>("/auth/me").then(setFresh)} />}
      {needs === null && (
        <>
          <Reminders />
          <CalendarFeed />
        </>
      )}
    </div>
  );
}
