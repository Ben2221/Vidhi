"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useMe } from "@/components/Shell";
import Empty from "@/components/Empty";
import Loading from "@/components/Loading";
import { api, ApiError, day, download, type Board, type BoardItem } from "@/lib/api";

const SECTIONS: { key: keyof Pick<Board, "due_today" | "awaiting_outcome" | "overdue" | "upcoming" | "to_review">; title: string; hint: string; tone: string }[] = [
  { key: "due_today", title: "Today", hint: "Hearings, deadlines and tasks dated today.", tone: "" },
  { key: "awaiting_outcome", title: "Outcome not recorded", hint: "Hearing dates that have passed. Record what happened and the next date.", tone: "warn" },
  { key: "overdue", title: "Overdue", hint: "Deadlines and tasks past their date and still open.", tone: "bad" },
  { key: "upcoming", title: "Coming up", hint: "", tone: "" },
  { key: "to_review", title: "Dates to review", hint: "Read from orders. Not in the diary or calendar until a lawyer approves them.", tone: "warn" },
];

function fmt(d: string | null) {
  if (!d) return "";
  return new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

/** "in 3 days", so that nobody has to count. */
function away(d: string | null, today: string) {
  if (!d) return "";
  const n = Math.round((Date.parse(d) - Date.parse(today)) / 86_400_000);
  if (n === 0) return "today";
  if (n === 1) return "tomorrow";
  return n > 0 ? `in ${n} days` : `${-n} day${n === -1 ? "" : "s"} ago`;
}

export default function BoardPage() {
  const [days, setDays] = useState(14);
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mine, setMine] = useState(false);
  const me = useMe()?.id;

  useEffect(() => {
    api<Board>(`/board?days=${days}`).then(setBoard).catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [days]);

  const rows = (key: (typeof SECTIONS)[number]["key"]) => (board?.[key] ?? []).filter((it) => !mine || it.owner_id === me);
  const empty = board && SECTIONS.every((s) => rows(s.key).length === 0);

  return (
    <div className="stack">
      <div className="row">
        <div className="grow">
          <h1>Today</h1>
          <div className="muted">{board ? fmt(board.today) : ""} · every matter you can open</div>
        </div>
        <label className="row" style={{ margin: 0, gap: 6 }}>
          <input type="checkbox" style={{ width: "auto" }} checked={mine} onChange={(e) => setMine(e.target.checked)} />
          Assigned to me
        </label>
        <select aria-label="Period" value={days} onChange={(e) => setDays(Number(e.target.value))} style={{ width: 160 }}>
          <option value={7}>Next 7 days</option>
          <option value={14}>Next 14 days</option>
          <option value={30}>Next 30 days</option>
          <option value={90}>Next 90 days</option>
        </select>
        <button className="secondary" onClick={() => download("/calendar.ics?days=180", "vidhi-diary.ics").catch((e) => setError(String(e)))}>
          Download calendar (.ics)
        </button>
      </div>
      <div className="disclaimer">
        The calendar file holds approved dates for the next six months. Import it into Outlook or Google Calendar; download again after changes.
      </div>
      {error && <div className="error">{error}</div>}
      {!board && !error && <Loading />}
      {empty && (
        <div className="panel">
          <Empty title="Nothing due in this period"><p>Add hearings and deadlines from a matter&apos;s Diary tab, or look further ahead.</p></Empty>
        </div>
      )}
      {board &&
        SECTIONS.filter((s) => rows(s.key).length > 0).map((s) => (
          <div key={s.key} className="panel" style={{ padding: 0 }}>
            <div className="section-head">
              <h2>
                {s.title} {s.tone && <span className={`badge ${s.tone}`}>{rows(s.key).length}</span>}
              </h2>
              {s.hint && <div className="small muted">{s.hint}</div>}
            </div>
            <table className="diary">
              <tbody>
                {rows(s.key).map((it: BoardItem) => (
                  <tr key={it.id}>
                    <td>
                      <strong>{day(it.due_date) || "No date"}</strong>
                      <div className="small muted">{away(it.due_date, board.today)}</div>
                      {it.closed_note && <div><span className="badge bad">court closed: {it.closed_note}</span></div>}
                    </td>
                    <td>
                      <span className={`badge ${it.kind === "deadline" ? "bad" : it.kind === "task" ? "ok" : ""}`}>{it.kind}</span>
                    </td>
                    <td>
                      {it.title}
                      {it.owner_name && <div className="small muted">Assigned to {it.owner_name}</div>}
                      {it.source_quote && <div className="quote">{it.source_quote}</div>}
                    </td>
                    <td>
                      <Link href={`/matters/${it.matter_id}?tab=Diary`}>{it.matter_title}</Link>
                      <div className="small muted">{[it.case_number, it.court].filter(Boolean).join(" · ")}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </div>
  );
}
