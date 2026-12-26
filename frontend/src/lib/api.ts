export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api";

// The session is in a cookie that scripts cannot read. This only marks that there is one, and changes with every sign-in.
const MARK = "vidhi.signed-in";

export function signedIn(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(MARK);
}

export function setSignedIn(yes: boolean) {
  window.localStorage.removeItem("vidhi.token"); // earlier versions kept the session itself here
  if (yes) window.localStorage.setItem(MARK, crypto.randomUUID?.() ?? String(Math.random()));
  else window.localStorage.removeItem(MARK);
}

export class ApiError extends Error {
  constructor(public status: number, message: string, public code: string | null = null, public detail: unknown = null) {
    super(message);
  }
}

function detail(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (d && typeof d === "object" && "message" in d) return String((d as { message: unknown }).message);
    if (Array.isArray(d)) return d.map((x) => (x as { msg?: string }).msg ?? JSON.stringify(x)).join("; ");
  }
  return fallback;
}

export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-Vidhi-Session", "cookie");
  const mark = signedIn();
  let body = init.body;
  if (init.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(init.json);
  }
  const res = await fetch(`${API_URL}${path}`, { ...init, headers, body, credentials: "include" });
  // A late answer to a request from before signing out must not reload the page the user is on now.
  if (res.status === 401 && mark && signedIn() === mark && !path.startsWith("/auth/")) {
    setSignedIn(false);
    window.location.href = "/login";
  }
  if (!res.ok) {
    let parsed: unknown = null;
    try {
      parsed = await res.json();
    } catch {
      /* not json */
    }
    const code = (parsed as { detail?: { code?: string } } | null)?.detail?.code ?? null;
    if ((code === "mfa_setup" || code === "verify_email") && window.location.pathname !== "/account") {
      window.location.href = `/account?needs=${code}`;
    }
    throw new ApiError(res.status, detail(parsed, `${res.status} ${res.statusText}`), code, (parsed as { detail?: unknown } | null)?.detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export type Job<T = unknown> = {
  id: string;
  kind: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress_done: number;
  progress_total: number;
  result: T | null;
  error: string | null;
};

export class JobCancelled extends Error {}

/** Follow a background job until it ends, and return its result. */
export async function follow<T>(job: Job<T>, onUpdate?: (j: Job<T>) => void): Promise<T> {
  for (let wait = 700; ; wait = Math.min(wait * 1.3, 4000)) {
    onUpdate?.(job);
    if (job.status === "succeeded" && job.result) return job.result;
    if (job.status === "succeeded") throw new Error("This result has expired. Open the saved draft, or run it again.");
    if (job.status === "cancelled") throw new JobCancelled("Stopped.");
    if (job.status === "failed") throw new Error(job.error ?? "Something went wrong. Try again.");
    await new Promise((r) => setTimeout(r, wait));
    try {
      job = await api<Job<T>>(`/jobs/${job.id}`);
    } catch (e) {
      // A dropped connection is not a failed job: keep asking.
      if (e instanceof ApiError) throw e;
    }
  }
}

/** Start work in the background and wait for its result, reporting progress. */
export async function runJob<T>(path: string, json: unknown, onUpdate?: (j: Job<T>) => void): Promise<T> {
  const job = await api<Job<T>>(`${path}?background=true`, { method: "POST", json: json ?? {} });
  return follow(job, onUpdate);
}

/** Download an authenticated binary (original document, export zip, calendar). */
export async function download(path: string, filename: string, open = false) {
  const res = await fetch(`${API_URL}${path}`, { credentials: "include" });
  if (!res.ok) throw new ApiError(res.status, `Download failed (${res.status})`);
  const url = URL.createObjectURL(await res.blob());
  if (open) {
    window.open(url, "_blank", "noopener");
  } else {
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
  }
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

// ---- types -----------------------------------------------------------------------------

export type Me = {
  id: string;
  email: string;
  name: string;
  tenant_id: string;
  tenant_name: string;
  role: string;
  is_platform_admin: boolean;
  can_approve: boolean;
  email_verified: boolean;
  mfa_enabled: boolean;
  email_available: boolean;
};

export type Party = { id?: string; name: string; role: string; client_id: string | null };

export type Matter = {
  id: string;
  title: string;
  court: string | null;
  jurisdiction: string | null;
  case_number: string | null;
  cnr: string | null;
  practice_area: string | null;
  description: string | null;
  status: string;
  parties: Party[];
  lead_id: string | null;
  tags: string[];
  created_at: string;
  updated_at: string;
  closed_at: string | null;
  hold_reason: string | null;
  permission: string | null;
  document_count: number | null;
};

export type Doc = {
  id: string;
  matter_id: string;
  filename: string;
  size_bytes: number;
  sha256: string;
  doc_type: string;
  doc_type_confirmed: boolean;
  status: string;
  error: string | null;
  attempts: number;
  page_count: number;
  low_confidence_pages: number;
  parser_version: string | null;
  extracted_metadata: { case_numbers?: string[]; courts?: string[] };
  version: number;
  created_at: string;
  scan_status: "pending" | "clean" | "infected" | "skipped";
  scan_detail: string | null;
  next_attempt_at: string | null;
};

/** Word files have no fixed pages; Vidhi splits them into parts of its own. */
export const hasPages = (filename?: string | null) => !(filename ?? "").toLowerCase().endsWith(".docx");

export function place(filename?: string | null, start?: number | null, end?: number | null): string {
  const many = end != null && end !== start;
  const number = many ? `${start}-${end}` : `${start ?? "?"}`;
  return hasPages(filename) ? `${many ? "pages" : "page"} ${number}` : `${many ? "parts" : "part"} ${number}`;
}

export type Page = {
  page_number: number;
  text: string;
  extraction_method: string;
  confidence: number;
  low_confidence: boolean;
};

export type Citation = {
  source_id: string;
  quote: string;
  verified?: boolean;
  problem?: string;
  document_id?: string;
  filename?: string;
  page_number?: number;
  authority_id?: string;
  citation?: string;
  title?: string;
  locator?: string;
  source_url?: string;
};

export type Statement = { text: string; kind: string; supported?: boolean | null; checks?: string[]; citations: Citation[] };

export type Source = {
  label: string;
  kind: string;
  text: string;
  score: number;
  document_id?: string;
  filename?: string;
  page_number?: number;
  low_confidence?: boolean;
  superseded?: boolean;
  authority_id?: string;
  title?: string;
  citation?: string;
  court_or_issuer?: string;
  locator?: string;
  source_url?: string;
  decision_date?: string;
  version?: number;
  provision_heading?: string;
  treatment_warning?: TreatmentWarning;
};

export type TreatmentWarning = { id: string; treatment: string; status: string; text: string; by_id: string; by_title: string };

export type CheckedCitation = {
  written: string;
  citation: string;
  found: boolean;
  authority: { id: string; title: string; citation: string | null } | null;
  warning: TreatmentWarning | null;
};

export type Conversation = { id: string; title: string; created_at: string; updated_at: string };

export type Validation = {
  citations_total: number;
  citations_verified: number;
  citations_unknown_source: number;
  unsupported_statements: number;
  statements_to_check?: number;
  passed: boolean;
};

export type Answer = {
  execution_id: string;
  status: string;
  statements: Statement[];
  conflicts: Statement[];
  missing_evidence: string[];
  uncertainty: string;
  sources: Source[];
  validation: Validation;
  provider: string;
  degraded: boolean;
  notice: string | null;
  disclaimer: string;
};

export type MatterEvent = {
  id: string;
  event_date: string | null;
  date_text: string;
  description: string;
  actors: string[];
  amounts: string[];
  document_id: string | null;
  document_name: string | null;
  page_number: number | null;
  source_quote: string | null;
  origin: string;
  review_status: string;
  conflict_note: string | null;
};

export type Task = {
  id: string;
  matter_id: string;
  kind: "task" | "hearing" | "deadline";
  title: string;
  due_date: string | null;
  status: string;
  notes: string | null;
  origin: "manual" | "order_scan" | "calculator" | "direction" | "court_source";
  order_id: string | null;
  source_name: string | null;
  source_as_of: string | null;
  review_status: "suggested" | "approved" | "rejected";
  document_id: string | null;
  document_name: string | null;
  page_number: number | null;
  source_quote: string | null;
  owner_id: string | null;
  owner_name: string | null;
  basis: string | null;
  outcome: string | null;
  completed_at: string | null;
};

export type BoardItem = Task & { matter_title: string; case_number: string | null; court: string | null; closed_note: string | null };

export type Board = {
  today: string;
  horizon: string;
  awaiting_outcome: BoardItem[];
  overdue: BoardItem[];
  due_today: BoardItem[];
  upcoming: BoardItem[];
  to_review: BoardItem[];
};

export type LimitationRule = { key: string; label: string; authority: string; trigger: string; limitation_act: boolean; note: string | null };

export type DeadlineResult = {
  rule: string;
  label: string;
  authority: string;
  trigger_date: string;
  excluded_days: number;
  due_date: string;
  outer_date: string | null;
  reopens_on: string | null;
  steps: string[];
  warnings: string[];
  disclaimer: string;
  task?: Task;
};

export type Draft = {
  id: string;
  matter_id: string | null;
  kind: string;
  title: string;
  content: string;
  sources: Source[];
  status: string;
  version: number;
  model_review: { version: number; at: string; doubts: unknown[]; notice: string | null } | null;
  created_at: string;
  updated_at: string;
};

export type CompareUnit = { text: string; page: number; end_page: number };
export type CompareChange = {
  kind: "changed" | "added" | "removed" | "moved";
  old: CompareUnit | null;
  new: CompareUnit | null;
  segments: { op: "equal" | "insert" | "delete"; text: string }[];
  material: string[];
};
export type CompareResult = {
  old: { id: string; filename: string; version: number; label: string };
  new: { id: string; filename: string; version: number; label: string };
  summary: { changed: number; added: number; removed: number; moved: number; unchanged: number; material: number };
  ocr_note: string | null;
  changes: CompareChange[];
  draft_id?: string;
};

export type Fact = {
  id: string;
  text: string;
  kind: string;
  side: string;
  document_id: string | null;
  document_name: string | null;
  page_number: number | null;
  source_quote: string | null;
  origin: string;
  review_status: string;
  checks: string[];
};

export type EvidenceLink = {
  id: string;
  fact_id: string;
  document_id: string;
  page_number: number;
  quote: string;
  relation: "supports" | "contradicts" | "mentions";
  explanation: string | null;
  origin: string;
  review_status: string;
};

export type Matrix = {
  documents: { id: string; filename: string; doc_type: string }[];
  rows: { fact: Fact; links: EvidenceLink[]; state: string; gap: boolean }[];
};

export type Finding = {
  id: string;
  kind: "inconsistency" | "missing";
  text: string;
  citations: { document_id: string; filename: string; page_number: number; quote: string }[];
  checks: string[];
  origin: string;
  review_status: string;
  note: string | null;
};

export type Template = { id: string | null; kind: string; name: string; body: string; asks: string[]; built_in: boolean };
export type DraftIssue = { kind: string; text: string; where: string };
export type DraftVersion = { number: number; title: string; status: string; until: string | null; replaced_by: string | null };

export type Client = { id: string; name: string; kind: string; email: string | null; phone: string | null; address: string | null; notes: string | null };
export type Note = { id: string; author_id: string; author_name: string | null; text: string; created_at: string };
export type Access = { user_id: string; email: string; name: string; permission: string; expires_at: string | null };

export type IntakeForm = {
  client_name: string;
  client_kind: string;
  client_role: string;
  email: string | null;
  phone: string | null;
  address: string | null;
  other_parties: Party[];
  title: string | null;
  court: string | null;
  practice_area: string | null;
  description: string;
  documents_mentioned: string;
  client_wants: string;
};
export type IntakeItem = {
  id: string;
  kind: "person" | "event" | "fact" | "issue" | "missing";
  text: string;
  quote: string | null;
  date_text: string | null;
  event_date: string | null;
  origin: string;
  status: string;
  checks: string[];
};
export type Intake = {
  id: string;
  status: "open" | "approved" | "declined" | "converted";
  client_id: string | null;
  matter_id: string | null;
  assigned_to: string | null;
  form: IntakeForm;
  summary: string | null;
  items: IntakeItem[];
  report: string;
  created_at: string;
  updated_at: string;
};
export type ConflictMatch = { name: string; match: string; adverse: boolean; relation: string; found: string | null; matter_id: string | null; matter_title: string | null };

/** "Name - role", one to a line. Links to clients are kept for names that did not change. */
export function parseParties(text: string, before: Party[] = []): Party[] {
  return text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean)
    .map((l) => {
      const at = l.lastIndexOf(" - ");
      const name = (at < 0 ? l : l.slice(0, at)).trim();
      return { name, role: at < 0 ? "" : l.slice(at + 3).trim(), client_id: before.find((p) => p.name === name)?.client_id ?? null };
    });
}
export const writeParties = (parties: Party[]) => parties.map((p) => (p.role ? `${p.name} - ${p.role}` : p.name)).join("\n");
export const todayInIndia = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });

export type CourtOrder = {
  id: string;
  title: string;
  order_date: string | null;
  date_confirmed: boolean;
  document_id: string | null;
  document_name: string | null;
  hearing_id: string | null;
  judge: string | null;
  notes: string | null;
  origin: "manual" | "document" | "court_source";
  source_name: string | null;
  source_as_of: string | null;
};
export type PlanStep = {
  id: string;
  kind: string;
  why: string;
  params: { question?: string; focus?: string; document_kind?: string; template_id?: string | null; acting_for?: string };
  status: string;
  result: Record<string, unknown>;
  error: string | null;
  note: string | null;
  decided_by_name: string | null;
  finished_at: string | null;
  answer: Answer | null;
  usage: { calls: number; input_tokens: number; output_tokens: number; records: { id: string; workflow: string; provider: string; model: string; prompt_version: string; source_ids: string[] }[] };
};
export type Plan = {
  id: string;
  matter_id: string;
  request: string;
  status: string;
  notice: string | null;
  not_possible: string[];
  created_at: string;
  created_by: string;
  created_by_name: string | null;
  review: { counts: Record<string, { suggested: number; approved: number }>; authorities: { id: string; title: string; citation: string | null; warning: string | null }[] } | null;
  steps: PlanStep[];
};
export type CourtWatch = {
  available: boolean;
  source: string | null;
  enabled: boolean;
  ready: boolean;
  by_cnr: boolean;
  last_tried_at: string | null;
  last_ok_at: string | null;
  last_error: string | null;
  found: boolean | null;
  as_of: string | null;
  listing: { next_date?: string | null; purpose?: string | null; status?: string | null };
};
export type Notice = { id: string; matter_id: string; matter_title: string | null; kind: string; text: string; read_at: string | null; created_at: string };
/** A date for reading, "4 Feb 2027", from a date or a time. */
export const day = (iso: string | null | undefined) =>
  iso ? new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "";
export const inIndia = (iso: string) => new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" });
