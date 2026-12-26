"use client";

import { useEffect, useState } from "react";

export default function PublicPage({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div style={{ maxWidth: 420, margin: "10vh auto", padding: 24 }}>
      <div className="brand" style={{ fontSize: 28, marginBottom: 12 }}>
        VIDHI<span>.</span>
      </div>
      <div className="panel stack">
        <h2 style={{ margin: 0 }}>{title}</h2>
        {children}
      </div>
    </div>
  );
}

/** The one-time token after "#" in an e-mailed link. null while loading, "" when missing. */
export function useLinkToken(): string | null {
  const [token, setToken] = useState<string | null>(null);
  useEffect(() => setToken(new URLSearchParams(window.location.hash.slice(1)).get("token") ?? ""), []);
  return token;
}
