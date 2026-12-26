"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import PublicPage, { useLinkToken } from "@/components/PublicPage";
import { api, ApiError, getToken, setToken } from "@/lib/api";

type Invite = { firm: string; email: string; role: string; has_account: boolean };

export default function InvitePage() {
  const token = useLinkToken();
  const router = useRouter();
  const [inv, setInv] = useState<Invite | null>(null);
  const [form, setForm] = useState({ name: "", password: "", code: "" });
  const [signIn, setSignIn] = useState(false);
  const [needCode, setNeedCode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (token === null) return;
    if (!token) return setError("This link is incomplete. Copy the whole link.");
    api<Invite>("/auth/invitations/lookup", { method: "POST", json: { token } })
      .then((i) => {
        setInv(i);
        setSignIn(i.has_account && !getToken());
      })
      .catch((e) => setError(e.message));
  }, [token]);

  async function accept(e: React.FormEvent) {
    e.preventDefault();
    if (!inv) return;
    setBusy(true);
    setError(null);
    try {
      if (signIn) {
        const s = await api<{ access_token: string }>("/auth/login", { method: "POST", json: { email: inv.email, password: form.password, code: form.code || null } });
        setToken(s.access_token);
      }
      const body = inv.has_account ? { token } : { token, name: form.name, password: form.password };
      const r = await api<{ access_token: string }>("/auth/invitations/accept", { method: "POST", json: body });
      setToken(r.access_token);
      router.replace("/matters");
    } catch (err) {
      if (err instanceof ApiError && err.code === "mfa_required") setNeedCode(true);
      if (err instanceof ApiError && err.code === "sign_in") setSignIn(true);
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <PublicPage title={inv ? `Join ${inv.firm}` : "Invitation"}>
      {inv && (
        <form className="stack" onSubmit={accept}>
          <div className="muted">
            You are invited as {inv.role}, using {inv.email}.{signIn && " Sign in to that account to accept."}
          </div>
          {!inv.has_account && (
            <div>
              <label htmlFor="name">Your name</label>
              <input id="name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
            </div>
          )}
          {(!inv.has_account || signIn) && (
            <div>
              <label htmlFor="password">{signIn ? "Password" : "Choose a password (at least 10 characters)"}</label>
              <input id="password" type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required minLength={signIn ? 1 : 10} autoComplete={signIn ? "current-password" : "new-password"} />
            </div>
          )}
          {needCode && (
            <div>
              <label htmlFor="code">Authenticator code</label>
              <input id="code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} required autoComplete="one-time-code" />
            </div>
          )}
          <button disabled={busy}>Accept invitation</button>
        </form>
      )}
      {error && <div className="error">{error}</div>}
    </PublicPage>
  );
}
