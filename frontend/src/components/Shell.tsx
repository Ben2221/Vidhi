"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";
import NoticeCount from "@/components/NoticeCount";
import { api, getToken, setToken, type Me } from "@/lib/api";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);

type Firm = { tenant_id: string; name: string; current: boolean };

const PUBLIC = ["/login", "/reset", "/verify", "/invite"];

export default function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [firms, setFirms] = useState<Firm[]>([]);
  const isPublic = PUBLIC.includes(pathname);

  useEffect(() => {
    if (isPublic) return;
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    api<Me>("/auth/me").then(setMe).catch(() => router.replace("/login"));
  }, [isPublic, pathname, router]);

  useEffect(() => {
    if (me) api<Firm[]>("/auth/firms").then(setFirms).catch(() => setFirms([]));
  }, [me?.tenant_id]); // eslint-disable-line react-hooks/exhaustive-deps

  async function switchFirm(tenant_id: string) {
    const r = await api<{ access_token: string }>("/auth/switch", { method: "POST", json: { tenant_id } });
    setToken(r.access_token);
    window.location.href = "/matters"; // a full load, so nothing from the previous firm stays on screen
  }

  if (isPublic) return <>{children}</>;
  if (!me) return <div className="page muted">Loading…</div>;

  return (
    <MeContext.Provider value={me}>
      <header className="topbar">
        <Link href="/matters" className="brand">
          VIDHI<span>.</span>
        </Link>
        <nav>
          <Link href="/board">Today</Link>
          <Link href="/matters">Matters</Link>
          <Link href="/intake">Enquiries</Link>
          <Link href="/clients">Clients</Link>
          <Link href="/research">Legal research</Link>
          <Link href="/drafts">Drafts</Link>
          <NoticeCount />
          {(me.role === "owner" || me.role === "admin" || me.is_platform_admin) && <Link href="/admin">Administration</Link>}
        </nav>
        {firms.length > 1 && (
          <select aria-label="Firm" value={me.tenant_id} onChange={(e) => switchFirm(e.target.value)} style={{ width: 180 }}>
            {firms.map((f) => <option key={f.tenant_id} value={f.tenant_id}>{f.name}</option>)}
          </select>
        )}
        <Link href="/account" className="muted small">
          {me.name} · {me.tenant_name} · {me.role}
        </Link>
        <button
          className="ghost"
          onClick={async () => {
            await api("/auth/logout", { method: "POST" }).catch(() => undefined);
            setToken(null);
            router.replace("/login");
          }}
        >
          Sign out
        </button>
      </header>
      <main className="page">{children}</main>
    </MeContext.Provider>
  );
}
