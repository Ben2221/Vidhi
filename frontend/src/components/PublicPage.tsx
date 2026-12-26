"use client";

import { useEffect, useState } from "react";

export default function PublicPage({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="sheet">
      <div>
        <div className="brand">Vidhi</div>
        <div className="panel stack" style={{ marginTop: 20 }}>
          <h2>{title}</h2>
          {children}
        </div>
      </div>
    </main>
  );
}

/** The one-time token after "#" in an e-mailed link. null while loading, "" when missing. */
export function useLinkToken(): string | null {
  const [token, setToken] = useState<string | null>(null);
  useEffect(() => setToken(new URLSearchParams(window.location.hash.slice(1)).get("token") ?? ""), []);
  return token;
}
