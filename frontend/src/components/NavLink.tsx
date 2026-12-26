"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const ICONS = {
  today: "M3 4.5h12v10.5H3zM3 8h12M6 2.5v3.5M12 2.5v3.5M6 11h3",
  matters: "M2.5 14.5v-11h4.5l1.5 2h7v9zM2.5 8h13",
  enquiries: "M2.5 3.5h13v8.5H8l-3 3v-3H2.5zM6 7h6M6 9.3h3.5",
  clients: "M9 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6M3 15.5c.6-2.7 2.9-4 6-4s5.4 1.3 6 4",
  research: "M9 4.5C7.5 3.3 5 3 2.5 3v10.5c2.5 0 5 .3 6.5 1.5 1.5-1.2 4-1.5 6.5-1.5V3C13 3 10.5 3.3 9 4.5zM9 4.5V15",
  drafts: "M4 2.5h7l3 3v10H4zM6.5 7H11M6.5 9.5H11.5M6.5 12H9",
  notifications: "M4 12.5V8a5 5 0 0 1 10 0v4.5l1 1H3zM7.5 15.5h3",
  administration: "M3 5h7M13 5h2M3 9h2M8 9h7M3 13h6M12 13h3M11.5 3.5v3M6.5 7.5v3M10.5 11.5v3",
};

/** One entry of the main navigation. It is marked while its page, or a page below it, is open. */
export default function NavLink({ href, icon, children }: { href: string; icon: keyof typeof ICONS; children: React.ReactNode }) {
  const path = usePathname();
  return (
    <Link href={href} aria-current={path === href || path.startsWith(`${href}/`) ? "page" : undefined}>
      <svg width="18" height="18" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" strokeLinecap="round" aria-hidden="true">
        <path d={ICONS[icon]} />
      </svg>
      {children}
    </Link>
  );
}
