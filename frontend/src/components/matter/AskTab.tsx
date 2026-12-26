"use client";

import { useCallback, useEffect, useState } from "react";
import { Sources, Statements, ValidationBadge } from "@/components/Grounded";
import JobStatus from "@/components/JobStatus";
import { api, runJob, type Answer, type Conversation, type Job } from "@/lib/api";

type Turn = { question: string; job?: Job; answer?: Answer; error?: string; feedback?: string };

const STATUS_LABEL: Record<string, string> = {
  answered: "Answered from documents",
  partial: "Partially answered",
  insufficient_evidence: "Not found in the supplied documents",
};

export default function AskTab({ matterId }: { matterId: string }) {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [older, setOlder] = useState(false);
  const [saved, setSaved] = useState<Conversation[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const base = `/matters/${matterId}/conversations`;
  const loadSaved = useCallback(() => {
    api<Conversation[]>(`/matters/${matterId}/conversations`).then(setSaved).catch(() => undefined);
  }, [matterId]);
  useEffect(loadSaved, [loadSaved]);

  async function open(id: string | null) {
    setError(null);
    setCurrent(id);
    if (!id) return setTurns([]);
    try {
      const c = await api<{ turns: { question: string; answer: Answer; feedback: string }[] }>(`${base}/${id}`);
      setTurns(c.turns.map((t) => ({ ...t, feedback: t.feedback === "unreviewed" ? undefined : t.feedback })).reverse());
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function remove() {
    if (!current || !confirm("Delete this conversation?")) return;
    await api(`${base}/${current}`, { method: "DELETE" });
    await open(null);
    loadSaved();
  }

  async function ask(e: React.FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (q.length < 3) return;
    setBusy(true);
    setQuestion("");
    setTurns((t) => [{ question: q }, ...t]);
    try {
      let conversation = current;
      if (!conversation) {
        conversation = (await api<Conversation>(base, { method: "POST", json: { title: q.slice(0, 120) } })).id;
        setCurrent(conversation);
        loadSaved();
      }
      const answer = await runJob<Answer>(`/matters/${matterId}/ask`, { question: q, include_older_versions: older, conversation_id: conversation }, (job) =>
        setTurns((t) => t.map((x, i) => (i === 0 ? { ...x, job } : x))),
      );
      setTurns((t) => t.map((x, i) => (i === 0 ? { ...x, answer } : x)));
    } catch (err) {
      setTurns((t) => t.map((x, i) => (i === 0 ? { ...x, error: (err as Error).message } : x)));
    } finally {
      setBusy(false);
    }
  }

  async function feedback(i: number, review_status: "accepted" | "rejected") {
    const a = turns[i].answer;
    if (!a) return;
    await api(`/ai-executions/${a.execution_id}/feedback`, { method: "POST", json: { review_status } });
    setTurns((t) => t.map((x, j) => (j === i ? { ...x, feedback: review_status } : x)));
  }

  return (
    <div className="stack">
      {(saved.length > 0 || current) && (
        <div className="row">
          <label htmlFor="conversation" style={{ margin: 0 }}>Conversation (only you can see it)</label>
          <select id="conversation" value={current ?? ""} disabled={busy} onChange={(e) => open(e.target.value || null)} style={{ width: 340 }}>
            <option value="">New conversation</option>
            {saved.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
          </select>
          {current && <button className="ghost" disabled={busy} onClick={remove}>Delete</button>}
        </div>
      )}
      {error && <div className="error">{error}</div>}
      <form className="panel stack" onSubmit={ask}>
        <label>Ask about this matter's documents. Answers use only these documents and cite file and page. A follow-up question can refer to the one before.</label>
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="e.g. When was the legal notice issued and what amount was demanded?"
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) ask(e);
          }}
        />
        <div className="row">
          <button disabled={busy}>{busy ? "Searching documents…" : "Ask"}</button>
          <span className="muted small grow">Ctrl+Enter to send</span>
          <label style={{ display: "flex", gap: 6, alignItems: "center", margin: 0 }}>
            <input type="checkbox" checked={older} onChange={(e) => setOlder(e.target.checked)} style={{ width: "auto" }} />
            Include older versions of replaced documents
          </label>
        </div>
      </form>

      {turns.map((t, i) => (
        <div key={i} className="panel stack">
          <div>
            <strong>Q:</strong> {t.question}
          </div>
          {t.error && <div className="error">{t.error}</div>}
          {!t.answer && !t.error && <JobStatus job={t.job} />}
          {t.answer && (
            <>
              <div className="row">
                <span className={`badge ${t.answer.status === "answered" ? "ok" : "warn"}`}>{STATUS_LABEL[t.answer.status] ?? t.answer.status}</span>
                <ValidationBadge v={t.answer.validation} />
                <span className="muted small">via {t.answer.provider}</span>
              </div>
              {t.answer.notice && <div className="notice">{t.answer.notice}</div>}
              <Statements statements={t.answer.statements} matterId={matterId} />
              {t.answer.conflicts.length > 0 && (
                <div>
                  <h3>Conflicting statements in the sources</h3>
                  <Statements statements={t.answer.conflicts} matterId={matterId} />
                </div>
              )}
              {t.answer.missing_evidence.length > 0 && (
                <div>
                  <h3>Missing or needed evidence</h3>
                  <ul>{t.answer.missing_evidence.map((c, j) => <li key={j}>{c}</li>)}</ul>
                </div>
              )}
              {t.answer.uncertainty && <div className="muted"><strong>Limitations:</strong> {t.answer.uncertainty}</div>}
              <Sources sources={t.answer.sources} matterId={matterId} />
              <div className="row">
                <span className="disclaimer grow">{t.answer.disclaimer}</span>
                {t.feedback ? (
                  <span className="badge">{t.feedback}</span>
                ) : (
                  <>
                    <button className="secondary" onClick={() => feedback(i, "accepted")}>Useful</button>
                    <button className="secondary" onClick={() => feedback(i, "rejected")}>Wrong / unhelpful</button>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      ))}
    </div>
  );
}
