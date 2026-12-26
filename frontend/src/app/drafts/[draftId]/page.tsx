"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Sources } from "@/components/Grounded";
import JobStatus from "@/components/JobStatus";
import Markdown from "@/components/Markdown";
import Redline from "@/components/Redline";
import { useMe } from "@/components/Shell";
import Loading from "@/components/Loading";
import { api, ApiError, download, inIndia, runJob, type CompareResult, type Draft, type DraftIssue, type DraftVersion, type Job } from "@/lib/api";

export default function DraftPage() {
  const { draftId } = useParams<{ draftId: string }>();
  const router = useRouter();
  const canApprove = !!useMe()?.can_approve;
  const [draft, setDraft] = useState<Draft | null>(null);
  const [content, setContent] = useState("");
  const [title, setTitle] = useState("");
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [issues, setIssues] = useState<DraftIssue[]>([]);
  const [asking, setAsking] = useState(false);
  const [versions, setVersions] = useState<DraftVersion[]>([]);
  const [changes, setChanges] = useState<{ from: number; result: Pick<CompareResult, "changes" | "summary"> } | null>(null);
  const [clean, setClean] = useState<string | null>(null);
  const [reading, setReading] = useState<Job | undefined>();
  const [readingNotice, setReadingNotice] = useState<string | null>(null);

  const show = useCallback((d: Draft) => {
    setDraft(d);
    setContent(d.content);
    setTitle(d.title);
    setEditing(false);
    setAsking(false);
    setChanges(null);
    setClean(null);
    // The draft can still be read and edited if one of these fails.
    api<{ issues: DraftIssue[] }>(`/drafts/${d.id}/issues`).then((r) => setIssues(r.issues)).catch((e) => setError(e.message));
    api<DraftVersion[]>(`/drafts/${d.id}/versions`).then(setVersions).catch((e) => setError(e.message));
  }, []);

  useEffect(() => {
    api<Draft>(`/drafts/${draftId}`).then(show).catch((e) => setError(e.message));
  }, [draftId, show]);

  async function patch(body: object) {
    setError(null);
    try {
      show(await api<Draft>(`/drafts/${draftId}`, { method: "PATCH", json: { ...body, base_version: draft?.version } }));
    } catch (e) {
      if (e instanceof ApiError && e.code === "draft_issues") {
        setIssues((e.detail as { issues: DraftIssue[] }).issues);
        setAsking(true);
      } else setError((e as Error).message);
    }
  }

  async function attempt(work: () => Promise<void>) {
    setError(null);
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const readAgain = () =>
    attempt(async () => {
      setReadingNotice(null);
      try {
        const r = await runJob<{ notice: string | null }>(`/drafts/${draftId}/second-reading`, {}, setReading);
        setReadingNotice(r.notice);
        show(await api<Draft>(`/drafts/${draftId}`));
      } finally {
        setReading(undefined);
      }
    });
  const compareWithNow = (n: number) =>
    attempt(async () => setChanges({ from: n, result: await api(`/drafts/${draftId}/compare?old=${n}&new=${draft?.version}`) }));
  const restore = (n: number) =>
    attempt(async () => {
      const v = await api<{ content: string }>(`/drafts/${draftId}/versions/${n}`);
      if (confirm(`Go back to the text of version ${n}? The present text is kept as version ${draft?.version}.`)) await patch({ content: v.content });
    });

  if (error && !draft) return <div className="error">{error}</div>;
  if (!draft) return <Loading />;
  const approved = draft.status === "approved";
  const side = !editing && (issues.length > 0 || !approved); // what to settle, beside the text

  return (
    <div className="stack">
      {draft.matter_id && <Link href={`/matters/${draft.matter_id}?tab=Drafting`} className="small no-print">← Back to matter</Link>}
      <header className="draft-head no-print">
        {editing ? <input aria-label="Title" value={title} onChange={(e) => setTitle(e.target.value)} /> : <h1>{draft.title}</h1>}
        <div className="row">
        <span className="muted small">version {draft.version}</span>
        <span className={`badge ${approved ? "ok" : "warn"}`}>{approved ? "approved by advocate" : "draft - requires review"}</span>
        </div>
        <div className="actions">
        {editing ? (
          <>
            <button onClick={() => patch({ title, content })}>Save</button>
            <button className="ghost" onClick={() => { setEditing(false); setContent(draft.content); setTitle(draft.title); }}>Cancel</button>
          </>
        ) : (
          <>
            <button className="secondary" onClick={() => { setClean(null); setEditing(true); }}>Edit</button>
            {canApprove && (approved ? (
              <button className="secondary" onClick={() => patch({ status: "draft" })}>Return to draft</button>
            ) : (
              <button onClick={() => confirm("Approve this draft? Confirm you have checked every statement and source.") && patch({ status: "approved" })}>Approve</button>
            ))}
            {approved && (
              <button className="ghost" onClick={() => (clean ? setClean(null) : attempt(async () => setClean((await api<{ content: string }>(`/drafts/${draftId}/clean`)).content)))}>
                {clean ? "Show sources" : "Clean copy"}
              </button>
            )}
            <button className="ghost" onClick={() => attempt(() => download(`/drafts/${draftId}/export.docx${clean ? "?clean=true" : ""}`, `${draft.title}.docx`))}>Download Word</button>
            <button className="ghost" onClick={() => window.print()}>Print or save as PDF</button>
            <button
              className="ghost"
              onClick={() => {
                const url = URL.createObjectURL(new Blob([clean ?? draft.content], { type: "text/markdown" }));
                const a = document.createElement("a");
                a.href = url;
                a.download = `${draft.title}.md`;
                a.click();
                setTimeout(() => URL.revokeObjectURL(url), 60_000);
              }}
            >
              Download .md
            </button>
            {(!approved || canApprove) && (
              <button
                className="ghost danger"
                onClick={() => confirm("Delete this draft and all its versions?") && attempt(async () => {
                  await api(`/drafts/${draftId}`, { method: "DELETE" });
                  router.replace(draft.matter_id ? `/matters/${draft.matter_id}` : "/drafts");
                })}
              >
                Delete
              </button>
            )}
          </>
        )}
        </div>
      </header>
      {error && <div className="error no-print">{error}</div>}

      <div className={`draft ${side ? "with-side" : ""}`}>
      {side && <aside className="draft-side stack no-print">
      {issues.length > 0 && (
        <div className="panel stack" data-testid="issues">
          <strong>{issues.length} point{issues.length === 1 ? "" : "s"} to settle{approved ? ", accepted at approval" : " before approval"}</strong>
          <div className="muted small">Found by rules in the text as it now stands. An empty list would not mean that the draft is right.</div>
          <ul>
            {issues.map((i, n) => <li key={n}>{i.text}{i.where && <span className="muted small">: {i.where}</span>}</li>)}
          </ul>
          {asking && (
            <div className="row">
              <span className="grow">Approve with these points open? Your choice is recorded.</span>
              <button onClick={() => patch({ status: "approved", confirm_issues: true })}>Approve anyway</button>
              <button className="ghost" onClick={() => setAsking(false)}>Not yet</button>
            </div>
          )}
        </div>
      )}

      {!approved && (
        <div className="panel stack small">
          <button className="secondary" disabled={!!reading} onClick={readAgain}>Ask for a second reading</button>
          <div className="muted">
            {readingNotice ??
              (draft.model_review
                ? `Last second reading: ${inIndia(draft.model_review.at)}, version ${draft.model_review.version}, ${draft.model_review.doubts.length} doubt${draft.model_review.doubts.length === 1 ? "" : "s"}. No doubts would not mean that the draft is right.`
                : "A model compares the draft with its sources and raises doubts. It cannot approve anything.")}
          </div>
          {reading && <JobStatus job={reading} />}
        </div>
      )}

      </aside>}

      <div className="panel document">
        {!approved && <div className="print-only"><strong>DRAFT - not approved</strong></div>}
        {editing ? (
          <textarea aria-label="Text" value={content} onChange={(e) => setContent(e.target.value)} style={{ minHeight: 500, fontFamily: "inherit" }} />
        ) : (
          <Markdown source={clean ?? draft.content} />
        )}
      </div>
      </div>

      <div className="no-print stack">
        {versions.length > 1 && (
          <details>
            <summary className="muted">Earlier versions ({versions.length - 1})</summary>
            <table>
              <tbody>
                {versions.filter((v) => v.until).map((v) => (
                  <tr key={v.number}>
                    <td>Version {v.number}{v.status === "approved" && <span className="badge ok">was approved</span>}</td>
                    <td className="muted small">until {new Date(v.until!).toLocaleString("en-IN")}{v.replaced_by && `, changed by ${v.replaced_by}`}</td>
                    <td style={{ textAlign: "right" }}>
                      <button className="ghost" onClick={() => compareWithNow(v.number)}>Compare with now</button>
                      <button className="ghost" onClick={() => restore(v.number)}>Go back to this</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        )}
        {changes && (
          <>
            <div className="row">
              <strong className="grow">Version {changes.from} compared with version {draft.version}</strong>
              <button className="ghost" onClick={() => setChanges(null)}>Close</button>
            </div>
            {changes.result.changes.map((c, i) => <Redline key={i} change={c} />)}
            {changes.result.changes.length === 0 && <div className="panel muted">The texts are the same.</div>}
          </>
        )}
        <Sources sources={draft.sources} matterId={draft.matter_id} />
      </div>
    </div>
  );
}
