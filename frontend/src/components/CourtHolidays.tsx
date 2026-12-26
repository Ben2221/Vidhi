"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";

type Holiday = { id: string; court: string; holiday_date: string; description: string };
type ImportResult = { added: number; skipped_duplicates: number; errors: { line: number; error: string }[] };

export default function CourtHolidays() {
  const [year, setYear] = useState(new Date().getFullYear());
  const [rows, setRows] = useState<Holiday[]>([]);
  const [form, setForm] = useState({ holiday_date: "", description: "", court: "" });
  const [csv, setCsv] = useState("");
  const [csvCourt, setCsvCourt] = useState("");
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api<Holiday[]>(`/court-holidays?year=${year}`).then(setRows), [year]);
  useEffect(() => {
    load();
  }, [load]);

  async function run(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    }
  }

  return (
    <div className="stack">
      <div className="disclaimer">
        The deadline calculator and the Today board treat these days, and every Sunday, as closed. Leave the court blank for a holiday that applies to every court. The court name must match the court written on the matter.
      </div>
      {error && <div className="error">{error}</div>}
      <form
        className="panel row"
        onSubmit={(e) => {
          e.preventDefault();
          run(() => api("/court-holidays", { method: "POST", json: form })).then(() => setForm({ ...form, holiday_date: "", description: "" }));
        }}
      >
        <input type="date" value={form.holiday_date} onChange={(e) => setForm({ ...form, holiday_date: e.target.value })} required style={{ width: 160 }} />
        <input className="grow" placeholder="Description, e.g. Holi" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} required />
        <input placeholder="Court (blank = all courts)" value={form.court} onChange={(e) => setForm({ ...form, court: e.target.value })} style={{ width: 240 }} />
        <button>Add</button>
      </form>
      <details className="panel">
        <summary>Import a list</summary>
        <div className="stack" style={{ marginTop: 8 }}>
          <div className="small muted">One holiday per line: date, description[, court]. Dates as 26.01.2027 or 2027-01-26. Copy from the court&apos;s published holiday list.</div>
          <textarea value={csv} onChange={(e) => setCsv(e.target.value)} placeholder={"26.01.2027, Republic Day\n14.03.2027, Holi, Delhi High Court"} style={{ minHeight: 140 }} />
          <div className="row">
            <input placeholder="Court for lines that name none (blank = all courts)" value={csvCourt} onChange={(e) => setCsvCourt(e.target.value)} className="grow" />
            <button
              type="button"
              disabled={!csv.trim()}
              onClick={() => run(async () => setResult(await api<ImportResult>("/court-holidays/import", { method: "POST", json: { csv, court: csvCourt } })))}
            >
              Import
            </button>
          </div>
          {result && (
            <div className="notice">
              Added {result.added}, already listed {result.skipped_duplicates}.
              {result.errors.map((e) => (
                <div key={e.line} className="small">Line {e.line}: {e.error}</div>
              ))}
            </div>
          )}
        </div>
      </details>
      <div className="panel" style={{ padding: 0 }}>
        <div className="row" style={{ padding: "12px 16px 0" }}>
          <h3 style={{ margin: 0 }} className="grow">Holidays in {year}</h3>
          <button className="ghost" onClick={() => setYear(year - 1)}>← {year - 1}</button>
          <button className="ghost" onClick={() => setYear(year + 1)}>{year + 1} →</button>
        </div>
        <table>
          <tbody>
            {rows.map((h) => (
              <tr key={h.id}>
                <td style={{ width: 160 }}>{new Date(`${h.holiday_date}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric" })}</td>
                <td>{h.description}</td>
                <td className="muted">{h.court || "All courts"}</td>
                <td style={{ width: 80 }}>
                  <button className="ghost danger" onClick={() => run(() => api(`/court-holidays/${h.id}`, { method: "DELETE" }))}>Remove</button>
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td className="muted">No holidays entered for {year}. Only Sundays are treated as closed.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
