"use client";

import Link from "next/link";
import { useState } from "react";
import PublicPage, { useLinkToken } from "@/components/PublicPage";
import { api } from "@/lib/api";

export default function VerifyPage() {
  const token = useLinkToken();
  const [state, setState] = useState<"ask" | "done">("ask");
  const [error, setError] = useState<string | null>(null);

  // A button, not an automatic call: mail scanners open links and would use up the token.
  return (
    <PublicPage title="Confirm your e-mail address">
      {state === "done" ? (
        <>
          <div className="notice">Your address is confirmed.</div>
          <Link href="/matters">Open Vidhi</Link>
        </>
      ) : (
        <>
          {error && <div className="error">{error}</div>}
          <button
            disabled={!token}
            onClick={() => api("/auth/verify", { method: "POST", json: { token } }).then(() => setState("done")).catch((e) => setError(e.message))}
          >
            Confirm this address
          </button>
          {token === "" && <div className="error">This link is incomplete. Open it again from the e-mail.</div>}
        </>
      )}
    </PublicPage>
  );
}
