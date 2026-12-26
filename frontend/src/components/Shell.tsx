"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";
import Loading from "@/components/Loading";
import NavLink from "@/components/NavLink";
import NoticeCount from "@/components/NoticeCount";
import { api, setSignedIn, signedIn, type Me } from "@/lib/api";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);

type Firm = { tenant_id: string; name: string; current: boolean };

const PUBLIC = ["/login", "/reset", "/verify", "/invite"];

export default function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [firms, setFirms] = useState<Firm[]>([]);
  const [menu, setMenu] = useState(false); // only on a small screen
  const isPublic = PUBLIC.includes(pathname);

  useEffect(() => {
    if (isPublic) return;
    if (!signedIn()) {
      router.replace("/login");
      return;
    }
    api<Me>("/auth/me").then(setMe).catch(() => router.replace("/login"));
  }, [isPublic, pathname, router]);

  useEffect(() => setMenu(false), [pathname]);

  useEffect(() => {
    if (me) api<Firm[]>("/auth/firms").then(setFirms).catch(() => setFirms([]));
  }, [me?.tenant_id]); // eslint-disable-line react-hooks/exhaustive-deps

  async function switchFirm(tenant_id: string) {
    await api("/auth/switch", { method: "POST", json: { tenant_id } });
    setSignedIn(true);
    window.location.href = "/matters"; // a full load, so nothing from the previous firm stays on screen
  }

  if (isPublic) return <>{children}</>;
  if (!me) return <main className="page"><Loading /></main>;

  return (
    <MeContext.Provider value={me}>
      <a href="#content" className="skip">Skip to content</a>
      <div className="app">
        <header className="sidebar">
          <Link href="/matters" className="brand">Vidhi</Link>
          <button className="secondary menu-button" aria-expanded={menu} aria-controls="menu" onClick={() => setMenu(!menu)}>Menu</button>
          <div id="menu" className={`sidebar-body ${menu ? "open" : ""}`}>
            <nav aria-label="Main">
              <ul>
                <li><NavLink href="/board" icon="today">Today</NavLink></li>
                <li><NavLink href="/matters" icon="matters">Matters</NavLink></li>
                <li><NavLink href="/intake" icon="enquiries">Enquiries</NavLink></li>
                <li><NavLink href="/clients" icon="clients">Clients</NavLink></li>
              </ul>
              <ul>
                <li><NavLink href="/research" icon="research">Legal research</NavLink></li>
                <li><NavLink href="/drafts" icon="drafts">Drafts</NavLink></li>
              </ul>
              <ul>
                <li><NoticeCount /></li>
                {(me.role === "owner" || me.role === "admin" || me.is_platform_admin) && <li><NavLink href="/admin" icon="administration">Administration</NavLink></li>}
              </ul>
            </nav>
            <div className="sidebar-foot">
              {firms.length > 1 && (
                <select aria-label="Firm" value={me.tenant_id} onChange={(e) => switchFirm(e.target.value)}>
                  {firms.map((f) => <option key={f.tenant_id} value={f.tenant_id}>{f.name}</option>)}
                </select>
              )}
              <Link href="/account" title="Your account and password">
                {me.name}
                <span>{me.tenant_name}, {me.role}</span>
              </Link>
              <button
                className="ghost"
                onClick={async () => {
                  await api("/auth/logout", { method: "POST" }).catch(() => undefined);
                  setSignedIn(false);
                  router.replace("/login");
                }}
              >
                Sign out
              </button>
            </div>
          </div>
        </header>
        <main id="content" tabIndex={-1} className="page">{children}</main>
      </div>
    </MeContext.Provider>
  );
}
