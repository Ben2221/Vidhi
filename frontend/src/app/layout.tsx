import type { Metadata } from "next";
import Shell from "@/components/Shell";
import "./globals.css";

export const metadata: Metadata = {
  title: "Vidhi - Case Intelligence Workspace",
  description: "Source-grounded case-file intelligence and legal research for Indian advocates.",
};

// Every page is rendered per request, so that its scripts carry the nonce set in middleware.ts.
export const dynamic = "force-dynamic";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Shell>{children}</Shell>
      </body>
    </html>
  );
}
