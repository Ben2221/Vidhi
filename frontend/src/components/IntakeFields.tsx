"use client";

import { parseParties, writeParties, type IntakeForm } from "@/lib/api";

export const EMPTY_FORM: IntakeForm = {
  client_name: "", client_kind: "person", client_role: "", email: null, phone: null, address: null, other_parties: [], title: null, court: null,
  practice_area: null, description: "", documents_mentioned: "", client_wants: "",
};

/** The other parties stay as typed until the form is sent, so that a line can be edited freely. */
export type Editing = Omit<IntakeForm, "other_parties"> & { others: string };
export const toEditing = ({ other_parties, ...rest }: IntakeForm): Editing => ({ ...rest, others: writeParties(other_parties) });
export function toForm({ others, ...rest }: Editing, before: IntakeForm = EMPTY_FORM): IntakeForm {
  const blank = (v: string | null) => v?.trim() || null;
  return {
    ...rest, email: blank(rest.email), phone: blank(rest.phone), address: blank(rest.address), title: blank(rest.title), court: blank(rest.court),
    practice_area: blank(rest.practice_area), other_parties: parseParties(others, before.other_parties),
  };
}

export default function IntakeFields({ form, onChange }: { form: Editing; onChange: (f: Editing) => void }) {
  const set = (k: keyof Editing) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => onChange({ ...form, [k]: e.target.value });
  const line = (k: keyof Editing, label: string, extra: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <label>{label}<input value={form[k] ?? ""} onChange={set(k)} {...extra} /></label>
  );
  return (
    <>
      <div className="grid2">
        {line("client_name", "Client's name", { required: true })}
        <label>Kind
          <select value={form.client_kind} onChange={set("client_kind")}><option value="person">Person</option><option value="organisation">Organisation</option></select>
        </label>
        {line("client_role", "Role in the dispute", { placeholder: "e.g. Plaintiff, or leave empty" })}
        {line("phone", "Telephone")}
        {line("email", "E-mail", { type: "email" })}
        {line("address", "Address")}
      </div>
      <label>Other parties (one per line, &quot;Name - role&quot;)
        <textarea value={form.others} onChange={set("others")} placeholder="Zenith Supplies - Defendant" />
      </label>
      <label>What the client said, in their words
        <textarea value={form.description} onChange={set("description")} style={{ minHeight: 180 }} />
      </label>
      <div className="grid2">
        <label>Documents the client mentioned<textarea value={form.documents_mentioned} onChange={set("documents_mentioned")} /></label>
        <label>What the client wants<textarea value={form.client_wants} onChange={set("client_wants")} /></label>
        {line("title", "Title for the matter", { placeholder: "Left empty: client v. first other party" })}
        {line("court", "Court, if known")}
        {line("practice_area", "Practice area")}
      </div>
    </>
  );
}
