"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type State = { detail: "off" | "minimal" | "full"; available: boolean };

export default function Reminders() {
  const [s, setS] = useState<State | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<State>("/reminders").then(setS);
  }, []);
  if (!s) return null;
  return (
    <div className="panel stack">
      <h3 style={{ margin: 0 }}>Daily diary e-mail</h3>
      <div className="small muted">
        Sent each morning from 7 a.m. when something is due today, in the next seven days, or overdue. It covers what is in your Vidhi diary, not
        court cause lists.
      </div>
      <select
        aria-label="Daily diary e-mail"
        value={s.detail}
        disabled={!s.available && s.detail === "off"}
        onChange={(e) => api<State>("/reminders", { method: "PUT", json: { detail: e.target.value } }).then(setS).catch((x) => setError(x.message))}
      >
        <option value="off">Off</option>
        <option value="minimal">Case numbers only, no client names</option>
        <option value="full">With matter names</option>
      </select>
      {!s.available && <div className="small muted">Needs outgoing e-mail on this server and a confirmed address.</div>}
      {error && <div className="error">{error}</div>}
    </div>
  );
}
