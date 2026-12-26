"use client";

import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import NavLink from "@/components/NavLink";
import { api, type Notice } from "@/lib/api";

export default function NoticeCount() {
  const path = usePathname();
  const [n, setN] = useState(0);
  useEffect(() => {
    api<Notice[]>("/notifications?unread=true").then((all) => setN(all.length)).catch(() => undefined); // the page itself reports problems
  }, [path]);
  return <NavLink href="/notifications" icon="notifications">Notifications{n > 0 && <span className="badge warn">{n}</span>}</NavLink>;
}
