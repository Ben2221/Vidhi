"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import IntakeFields, { EMPTY_FORM, toEditing, toForm } from "@/components/IntakeFields";
import Empty from "@/components/Empty";
import { api, type Intake } from "@/lib/api";

const TONE: Record<string, string> = { open: "warn", approved: "ok", converted: "", declined: "bad" };

export default function IntakePage() {
  const router = useRouter();
  const [rows, setRows] = useState<Intake[]>([]);
  const [form, setForm] = useState(toEditing(EMPTY_FORM));
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Intake[]>("/intakes").then(setRows).catch((e) => setError(e.message));
  }, []);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      router.push(`/intake/${(await api<Intake>("/intakes", { method: "POST", json: { form: toForm(form) } })).id}`);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <div className="stack">
      <div className="row">
        <div className="grow">
          <h1>Enquiries</h1>
          <div className="muted">New clients, before there is a matter. Seen only by the person who took the enquiry, the person it is given to, and owners and admins.</div>
        </div>
        <button onClick={() => setAdding(!adding)}>{adding ? "Cancel" : "New enquiry"}</button>
      </div>
      {error && <div className="error">{error}</div>}
      {adding && (
        <form className="panel stack" onSubmit={create}>
          <IntakeFields form={form} onChange={setForm} />
          <div><button>Save enquiry</button></div>
        </form>
      )}
      <div className="panel">
        {rows.length === 0 && <Empty title="No enquiries yet"><p>Record what a new client says before there is a matter. Vidhi then checks the names for conflicts.</p></Empty>}
        {rows.length > 0 && (
          <table>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td><Link href={`/intake/${r.id}`}>{r.form.client_name}</Link></td>
                  <td>{r.form.other_parties.map((p) => p.name).join(", ")}</td>
                  <td><span className={`badge ${TONE[r.status]}`}>{r.status}</span></td>
                  <td className="muted small">{new Date(r.updated_at).toLocaleString("en-IN")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
