"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";
import { api, getToken, setToken, type Me } from "@/lib/api";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);

const PUBLIC = ["/login"];

export default function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const isPublic = PUBLIC.includes(pathname);

  useEffect(() => {
    if (isPublic) return;
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    api<Me>("/auth/me").then(setMe).catch(() => router.replace("/login"));
  }, [isPublic, pathname, router]);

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
          <Link href="/research">Legal research</Link>
          <Link href="/drafts">Drafts</Link>
          {(me.role === "owner" || me.role === "admin" || me.is_platform_admin) && <Link href="/admin">Administration</Link>}
        </nav>
        <Link href="/account" className="muted small">
          {me.name} · {me.tenant_name} · {me.role}
        </Link>
        <button
          className="ghost"
          onClick={() => {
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
