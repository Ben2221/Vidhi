"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type Me } from "@/lib/api";

type Session = { id: string; client: string; created_at: string; last_seen_at: string; current: boolean };

export default function SecurityPanel({ me, onChange }: { me: Me; onChange: () => void }) {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null);
  const [recovery, setRecovery] = useState<string[] | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(() => api<Session[]>("/auth/sessions").then(setSessions), []);
  useEffect(() => {
    load();
  }, [load]);

  async function run(fn: () => Promise<string | void>) {
    setMsg(null);
    try {
      const text = await fn();
      if (text) setMsg({ ok: true, text });
      setPassword("");
      setCode("");
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    }
  }

  const start = () => run(async () => setSetup(await api("/auth/mfa/setup", { method: "POST", json: { password } })));
  const enable = () =>
    run(async () => {
      const r = await api<{ recovery_codes: string[] }>("/auth/mfa/enable", { method: "POST", json: { code } });
      setSetup(null);
      setRecovery(r.recovery_codes);
      onChange();
      load();
    });
  const disable = () =>
    run(async () => {
      await api("/auth/mfa/disable", { method: "POST", json: { password, code } });
      setRecovery(null);
      onChange();
      return "The authenticator app is no longer needed to sign in.";
    });

  return (
    <>
      {me.email_available && !me.email_verified && (
        <div className="panel row">
          <span className="grow">Your e-mail address is not confirmed.</span>
          <button className="secondary" onClick={() => run(async () => (await api<{ message: string }>("/auth/verify/send", { method: "POST" })).message)}>
            Send confirmation link
          </button>
        </div>
      )}
      <form
        className="panel stack"
        onSubmit={(e) => {
          e.preventDefault();
          if (me.mfa_enabled) disable();
          else if (setup) enable();
          else start();
        }}
      >
        <div className="row">
          <h3 className="grow" style={{ margin: 0 }}>Authenticator app</h3>
          <span className={`badge ${me.mfa_enabled ? "ok" : "warn"}`}>{me.mfa_enabled ? "on" : "off"}</span>
        </div>
        {recovery && (
          <div className="notice">
            <strong>Save these recovery codes now. They are shown once, and each works once if you lose your phone.</strong>
            <div className="mono" style={{ columns: 2, marginTop: 8 }}>{recovery.map((c) => <div key={c}>{c}</div>)}</div>
          </div>
        )}
        {setup ? (
          <>
            <div>In your authenticator app choose &quot;enter a setup key&quot; and type this key (time based):</div>
            <div className="mono" style={{ overflowWrap: "anywhere" }}>{setup.secret.match(/.{1,4}/g)?.join(" ")}</div>
            <div className="small">On your phone, you can <a href={setup.uri}>open the app directly</a> instead.</div>
          </>
        ) : (
          <div>
            <label htmlFor="mfa-password">Your password</label>
            <input id="mfa-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" />
          </div>
        )}
        {(setup || me.mfa_enabled) && (
          <div>
            <label htmlFor="mfa-code">{me.mfa_enabled ? "Current code, or a recovery code" : "Code shown by the app"}</label>
            <input id="mfa-code" value={code} onChange={(e) => setCode(e.target.value)} required autoComplete="one-time-code" />
          </div>
        )}
        {msg && <div className={msg.ok ? "notice" : "error"}>{msg.text}</div>}
        <div>
          <button className={me.mfa_enabled ? "secondary" : ""}>{me.mfa_enabled ? "Switch off" : setup ? "Confirm code" : "Set up"}</button>
        </div>
      </form>
      <div className="panel stack">
        <div className="row">
          <h3 className="grow" style={{ margin: 0 }}>Where you are signed in</h3>
          {sessions.length > 1 && (
            <button className="secondary" onClick={() => run(async () => { await api("/auth/sessions", { method: "DELETE" }); load(); return "Every other session has ended."; })}>
              Sign out everywhere else
            </button>
          )}
        </div>
        {sessions.map((s) => (
          <div key={s.id} className="small">
            {s.current && <span className="badge ok" style={{ marginRight: 6 }}>this one</span>}
            {s.client || "Unknown browser"}
            <div className="muted">Last used {new Date(s.last_seen_at).toLocaleString("en-IN")}</div>
          </div>
        ))}
      </div>
    </>
  );
}
