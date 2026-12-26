"use client";

import Link from "next/link";
import { useState } from "react";
import PublicPage, { useLinkToken } from "@/components/PublicPage";
import { api, setSignedIn } from "@/lib/api";

export default function ResetPage() {
  const token = useLinkToken();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<string>) {
    setBusy(true);
    setError(null);
    try {
      setDone(await fn());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const ask = () => api<{ message: string }>("/auth/password/forgot", { method: "POST", json: { email } }).then((r) => r.message);
  const reset = async () => {
    await api("/auth/password/reset", { method: "POST", json: { token, new_password: password } });
    setSignedIn(false);
    return "Your password is changed and every session has ended.";
  };

  if (token === null) return null;
  return (
    <PublicPage title={token ? "Choose a new password" : "Reset your password"}>
      {done ? (
        <div className="notice">{done}</div>
      ) : (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            run(token ? reset : ask);
          }}
        >
          {token ? (
            <div>
              <label htmlFor="new-password">New password (at least 10 characters)</label>
              <input id="new-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={10} autoComplete="new-password" />
            </div>
          ) : (
            <div>
              <label htmlFor="email">E-mail</label>
              <input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="username" />
            </div>
          )}
          {error && <div className="error">{error}</div>}
          <button disabled={busy}>{token ? "Change password" : "Send reset link"}</button>
        </form>
      )}
      <Link href="/login">Back to sign in</Link>
    </PublicPage>
  );
}
