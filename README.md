# Vidhi

Vidhi is a case intelligence workspace for Indian advocates and litigation chambers. A lawyer creates a matter, uploads the case file, asks questions that are answered only from those documents, reviews a chronology where each event links to its source page, researches a curated set of official legal materials, and drafts a research note that stays marked as a draft until a lawyer approves it.

This repository implements the MVP described in [docs/Legal_Intelligence_OS_Product_and_Scaling_Roadmap.pdf](docs/Legal_Intelligence_OS_Product_and_Scaling_Roadmap.pdf), sections 8, 16 and 17. It is a modular monolith with a separate ingestion worker.

> Vidhi is software for legal professionals. AI output is a draft for review, not legal advice. Before commercial launch, get advice from qualified Indian counsel on source licensing, data protection (DPDP Act), and professional conduct.

## Core principle

Every factual statement points to an uploaded document and page. Every legal proposition points to an identified authority and passage. The system checks this itself, without relying on the model:

- The model sees only the passages that were retrieved for an authorized matter, labelled `S1…Sn`.
- Each citation must use a label that was actually supplied, and its quote must appear word for word in that passage. Matching ignores case and whitespace.
- Fact or law statements without a verified citation are flagged as unsupported in the UI, in stored records and in exported drafts.
- Chronology events whose quote is not found on the cited page are discarded and counted.
- Source text, model analysis and lawyer-approved content are shown and stored separately.

## What's built

| Module | Status |
|---|---|
| Matter workspace: profile, parties, court, case number, status, tags, search, archive, delete, export (zip) | Done |
| Tenancy and permissions: organizations, roles (owner, admin, advocate, staff, reviewer), per-matter access (view, edit, owner) with expiry | Done |
| Document intelligence: PDF/DOCX upload, magic-byte validation, SHA-256, immutable storage, per-page text with provenance, OCR fallback, low-confidence flags, rule-based classification and case-number/court detection, deduplication, retries | Done (OCR is optional, see below) |
| Case assistant: matter-scoped Q&A with verified file/page citations, conflicts, missing evidence, "not found" answers, feedback capture | Done |
| Chronology: AI or rule-based extraction, source quote and page for every event, lawyer review (approve, edit, reject), manual events, candidate conflict flags | Done |
| Legal research: source registry with rights fields, ingestion of authorities with versioning, passage search with filters, research notes with citation validation | Done |
| Drafts: editable markdown, approval workflow (editing an approved draft returns it to draft), download | Done |
| Tasks and hearings: manual entry, completion, overdue flags | Done |
| Administration: audit log, failed-ingestion view with retry, usage stats, team management | Done |
| Hybrid (vector) retrieval, SSO, client portal, court-status feeds, drafting templates | Not built yet (later roadmap phases) |

## Architecture

```
frontend/  Next.js 15 + TypeScript (App Router, client components)
backend/   FastAPI modular monolith
  app/
    models.py           system of record (SQLAlchemy): tenants, matters, documents, pages,
                        events, tasks, AI executions, drafts, legal sources/authorities, audit
    deps.py             auth context; tenant filter + matter authorization (runs before retrieval)
    storage.py          content-addressed immutable object store (local FS; swap for S3)
    ingestion/          validation -> extraction/OCR -> classification -> page rows
    retrieval.py        BM25 lexical retrieval over page passages and authority passages
    ai/provider.py      model-provider abstraction (Anthropic Claude, or offline)
    ai/workflows.py     matter Q&A, chronology, research note: fixed, auditable workflows
    ai/validation.py    deterministic citation verification
    routers/            HTTP API under /api
    worker.py           standalone ingestion worker
```

Design choices, following the roadmap:

- **No autonomous agents.** Each AI feature is a single structured-output call with a fixed JSON schema, followed by deterministic validation. Every run is stored in `ai_executions`: provider, model, prompt version, retrieved source IDs, output, validation result and lawyer feedback.
- **Documents are untrusted input.** Source text goes inside delimiters that it cannot close. The system prompt tells the model to treat it as evidence only. Retrieval only ever sees the authorized matter, so a prompt injection cannot reach other matters' data.
- **Graceful degradation.** If the AI provider is unavailable or not configured, Q&A returns the most relevant passages, chronology falls back to rule-based date extraction, and research returns ranked passages. Each of these responses says so.
- **Derived indexes.** The lexical index is computed from `document_pages` and `authority_passages`, so it can be replaced with PostgreSQL FTS or pgvector hybrid search without schema changes.
- **Source rights first.** You can't ingest an authority until its source has a terms-review date and commercial use isn't marked restricted. Superseded versions stay available, and search can include them.

## Running locally

Requirements: Python 3.11+ and Node 20+.

### Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # then set VIDHI_JWT_SECRET and VIDHI_PLATFORM_ADMINS
uvicorn app.main:app --reload --port 8000
```

API docs: http://localhost:8000/docs

### Claude credentials

AI features call Claude (`claude-opus-5-5`) through the official Anthropic SDK. Sign in with `ant auth login`, or set `ANTHROPIC_API_KEY`. If Claude Code warns that its own `/login` is expiring, run `/login` first. Otherwise Claude Code may switch to this sign-in, which sends the conversation to the Console organization and bills it there.

Without credentials, or with `VIDHI_LLM_PROVIDER=offline`, the app runs in extractive mode with no model calls.

The provider enables the server-side refusal fallback (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`). Set `VIDHI_LLM_FALLBACKS=false` if your platform doesn't support it.

### Frontend

```bash
cd frontend
npm install
cp .env.example .env.local   # NEXT_PUBLIC_API_URL=http://localhost:8000/api
npm run dev
```

Open http://localhost:3000 and create a workspace.

### Demo data (fictional)

With the API running:

```bash
cd backend
python scripts/seed_demo.py
```

This creates `demo@vidhi-demo.in` / `vidhi-demo-password` and a fictional commercial recovery matter. Its three-page plaint contains a deliberate dispute over a delivery date. All the names in it are invented.

### Separate ingestion worker

Set `VIDHI_INLINE_WORKER=false` on the API, then run `python -m app.worker`.

### OCR

Scanned pages are kept and flagged as low-confidence rather than dropped. To OCR them, install Tesseract and `pip install -e ".[ocr]"`. Benchmark Tesseract against real Indian court scans before relying on it, as the roadmap recommends.

### PostgreSQL

Install the extra with `pip install -e ".[postgres]"`, then set `VIDHI_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/vidhi`. Tables are created on startup. Add Alembic migrations before the first production deployment.

## Tests

```bash
cd backend && pytest -q          # 20 tests, no network
cd frontend && npm run typecheck && npm run build
```

The tests cover the functional requirements and release gates:

- **Uploads and provenance:** checksums, original bytes preserved, page-level provenance, deduplication, spoofed-file rejection, and blank pages kept and flagged rather than dropped.
- **Access control:** a cross-tenant matrix where every endpoint returns 404 to another tenant, plus matter-level permissions and revocation.
- **Citations:** fabricated quotes and unknown source IDs are flagged, "insufficient evidence" is returned without a model call, and the app degrades cleanly when the provider fails.
- **Chronology:** ordering, source links, lawyer approval surviving re-extraction, unverifiable events discarded, and conflict candidates.
- **Corpus:** terms review is enforced before ingestion, versions are tracked with superseded filtering, and research notes are drafts that need re-approval after edits.
- **Safety and data handling:** prompt-delimiter escaping, export contents, and audit details that never contain document text.

## Before production

- Use PostgreSQL with Alembic migrations, S3 (or another object store) with server-side encryption and KMS keys, and TLS everywhere.
- Store `VIDHI_JWT_SECRET` in a secrets manager. Consider OIDC/SSO and refresh tokens with short-lived access tokens.
- Move ingestion to a managed queue (Celery, SQS or similar) with a dead-letter queue. Add malware scanning to uploads.
- Build the lawyer-reviewed benchmark (section 9 of the roadmap) and run it after every model, prompt, parser or index change.
- Add hybrid retrieval (PostgreSQL FTS + pgvector) once the benchmark shows lexical recall falling short.
- Get legal review of every source in the registry, along with DPDP Act obligations and provider data-handling terms.
