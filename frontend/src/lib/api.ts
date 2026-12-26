export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api";

const TOKEN_KEY = "vidhi.token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  constructor(public status: number, message: string, public code: string | null = null) {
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
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let body = init.body;
  if (init.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(init.json);
  }
  const res = await fetch(`${API_URL}${path}`, { ...init, headers, body });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    setToken(null);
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
    throw new ApiError(res.status, detail(parsed, `${res.status} ${res.statusText}`), code);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** Download an authenticated binary (original document, export zip, calendar). */
export async function download(path: string, filename: string, open = false) {
  const res = await fetch(`${API_URL}${path}`, { headers: { Authorization: `Bearer ${getToken() ?? ""}` } });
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

export type Matter = {
  id: string;
  title: string;
  court: string | null;
  jurisdiction: string | null;
  case_number: string | null;
  practice_area: string | null;
  description: string | null;
  status: string;
  parties: { name: string; role: string }[];
  tags: string[];
  created_at: string;
  updated_at: string;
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
};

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
  origin: "manual" | "order_scan" | "calculator";
  review_status: "suggested" | "approved" | "rejected";
  document_id: string | null;
  page_number: number | null;
  source_quote: string | null;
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
