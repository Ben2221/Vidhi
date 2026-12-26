"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError, setToken } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [form, setForm] = useState({ organization: "", name: "", email: "", password: "", code: "" });
  const [needCode, setNeedCode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const body = mode === "login" ? { email: form.email, password: form.password, code: form.code || null } : form;
      const res = await api<{ access_token: string }>(`/auth/${mode}`, { method: "POST", json: body });
      setToken(res.access_token);
      router.replace("/matters");
    } catch (err) {
      if (err instanceof ApiError && err.code === "mfa_required") setNeedCode(true);
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ maxWidth: 400, margin: "10vh auto", padding: 24 }}>
      <div className="brand" style={{ fontSize: 28, marginBottom: 4 }}>
        VIDHI<span>.</span>
      </div>
      <p className="muted" style={{ marginTop: 0 }}>
        Case intelligence workspace for advocates and chambers.
      </p>
      <form className="panel stack" onSubmit={submit}>
        {mode === "register" && (
          <>
            <div>
              <label>Chambers / firm name</label>
              <input value={form.organization} onChange={set("organization")} required minLength={2} />
            </div>
            <div>
              <label>Your name</label>
              <input value={form.name} onChange={set("name")} required />
            </div>
          </>
        )}
        <div>
          <label>E-mail</label>
          <input type="email" value={form.email} onChange={set("email")} required autoComplete="username" />
        </div>
        <div>
          <label>Password {mode === "register" && <span className="muted">(at least 10 characters)</span>}</label>
          <input
            type="password"
            value={form.password}
            onChange={set("password")}
            required
            minLength={mode === "register" ? 10 : 1}
            autoComplete={mode === "login" ? "current-password" : "new-password"}
          />
        </div>
        {needCode && mode === "login" && (
          <div>
            <label htmlFor="code">Authenticator code, or a recovery code</label>
            <input id="code" value={form.code} onChange={set("code")} required autoComplete="one-time-code" autoFocus />
          </div>
        )}
        {error && <div className="error">{error}</div>}
        <button disabled={busy}>{mode === "login" ? "Sign in" : "Create workspace"}</button>
        <button type="button" className="ghost" onClick={() => setMode(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "New chambers? Create a workspace" : "Have an account? Sign in"}
        </button>
        {mode === "login" && <Link href="/reset" className="small">Forgotten your password?</Link>}
      </form>
      <p className="disclaimer" style={{ marginTop: 16 }}>
        Professional software for legal practitioners. AI output is a draft for review and is not legal advice.
      </p>
    </div>
  );
}
