"use client";

import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import Highlight from "@/components/Highlight";
import { api, download } from "@/lib/api";

type Authority = {
  id: string;
  title: string;
  citation: string | null;
  authority_type: string;
  court_or_issuer: string | null;
  decision_date: string | null;
  effective_date: string | null;
  publication_date: string | null;
  source_url: string | null;
  retrieved_at: string | null;
  sha256: string;
  version: number;
  is_current: boolean;
};

type Detail = {
  authority: Authority;
  source: { name: string; attribution: string | null; canonical_url: string | null } | null;
  related_versions: Authority[];
  passages: { id: string; locator: string; page_number: number; text: string }[];
};

function AuthorityView() {
  const { authorityId } = useParams<{ authorityId: string }>();
  const q = useSearchParams().get("q") ?? "";
  const [d, setD] = useState<Detail | null>(null);

  useEffect(() => {
    api<Detail>(`/corpus/authorities/${authorityId}`).then(setD);
  }, [authorityId]);
  useEffect(() => {
    document.querySelector("mark")?.scrollIntoView({ block: "center" });
  }, [d]);

  if (!d) return <div className="muted">Loading…</div>;
  const a = d.authority;
  return (
    <div className="stack">
      <div className="row">
        <div className="grow">
          <h1>{a.title}</h1>
          <div className="muted">
            <span className="mono">{a.citation ?? "citation unknown"}</span> · {a.court_or_issuer ?? "issuer unknown"} · {a.authority_type}
          </div>
        </div>
        <button className="secondary" onClick={() => download(`/corpus/authorities/${a.id}/original`, `${a.title}.pdf`, true)}>Official copy as ingested</button>
      </div>
      <div className="panel small grid2">
        <div>Decision date: {a.decision_date ?? "unknown"}</div>
        <div>Effective date: {a.effective_date ?? "unknown"}</div>
        <div>Publication date: {a.publication_date ?? "unknown"}</div>
        <div>Retrieved: {a.retrieved_at ? new Date(a.retrieved_at).toLocaleString() : "unknown"}</div>
        <div>Version {a.version} {a.is_current ? <span className="badge ok">current</span> : <span className="badge warn">superseded</span>}</div>
        <div>Source: {d.source?.name}{a.source_url && <> · <a href={a.source_url} target="_blank" rel="noreferrer noopener">source URL</a></>}</div>
        {d.source?.attribution && <div>Attribution: {d.source.attribution}</div>}
        <div className="mono">SHA-256 {a.sha256.slice(0, 24)}…</div>
      </div>
      {d.related_versions.length > 0 && (
        <div className="notice">
          Other versions:{" "}
          {d.related_versions.map((v) => (
            <a key={v.id} href={`/research/authorities/${v.id}`} style={{ marginRight: 8 }}>
              v{v.version} ({v.is_current ? "current" : "superseded"})
            </a>
          ))}
        </div>
      )}
      <div className="pagetext">
        {d.passages.map((p) => (
          <div key={p.id} style={{ marginBottom: 14 }}>
            <span className="mono muted">[{p.locator}]</span> <Highlight text={p.text} query={q} />
          </div>
        ))}
      </div>
    </div>
  );
}

export default function AuthorityPage() {
  return (
    <Suspense fallback={<div className="muted">Loading…</div>}>
      <AuthorityView />
    </Suspense>
  );
}
