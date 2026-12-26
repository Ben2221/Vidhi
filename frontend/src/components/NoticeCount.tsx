"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api, type Notice } from "@/lib/api";

export default function NoticeCount() {
  const path = usePathname();
  const [n, setN] = useState(0);
  useEffect(() => {
    api<Notice[]>("/notifications?unread=true").then((all) => setN(all.length)).catch(() => undefined); // the page itself reports problems
  }, [path]);
  return <Link href="/notifications">Notifications{n > 0 && <span className="badge warn" style={{ marginLeft: 4 }}>{n}</span>}</Link>;
}
