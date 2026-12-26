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
| Document comparison: any two documents in a matter (or a file and its previous version), paragraph-aligned across page breaks, word-level redline, moved paragraphs, material changes flagged (amounts, dates, numbers, "shall"/"may", "not"); saves as a draft report with Word export | Done |
| Drafts: editable, approval workflow (editing an approved draft returns it to draft), Word (.docx) and markdown download | Done |
| List of Dates and Events: the standard litigation synopsis, built without AI from lawyer-approved chronology entries, each row with its source page | Done |
| Case review: whole-file scan for contradictions, missing evidence, likely opposing arguments and questions for the client, every point citation-checked; deterministic checks when offline | Done |
| Court diary per matter: hearings, deadlines and tasks; recording a hearing's outcome closes it, adds it to the chronology and diaries the next date | Done |
| Next dates read from orders ("List for arguments on …", "adjourned to …", "NDOH"), each a suggestion with its source page until a lawyer approves it | Done |
| Deadline calculator: written statement (CPC and commercial), first appeals, review, s. 34 arbitration petitions, SLPs, cheque-dishonour notice and complaint; shows each step, outer limits, s. 12(2) exclusions and weekend warnings | Done |
| Today board across all matters you can open (today, outcome not recorded, overdue, coming up, dates to review), flagging dates on which the court is closed | Done |
| Court holiday list per chambers (admin-managed, CSV import, per court or all courts); the calculator applies Limitation Act s. 4 and gives the reopening date | Done |
| Calendar: one-off .ics download, or a private subscription link per user for Google Calendar / Outlook. The link shows case numbers only unless the user chooses full detail; only its hash is stored; a new link or a password change revokes it | Done |
| Administration: audit log, failed-ingestion view with retry, usage stats, team management | Done |
| Evaluation benchmark: retrieval recall@k, fabricated-citation and "not found" gates, run in CI | Done (sample set; needs a lawyer-reviewed set) |
| Account security: login throttling, password change that signs out other sessions, immediate effect of suspension | Done |
| Malware scanning (ClamAV) before parsing; infected uploads quarantined and blocked from download; scanner outages hold documents in the queue; retries back off exponentially | Done |
| Operations: login throttling shared across instances through Redis (keys hashed; fails open if Redis is down), `/health` and `/ready` (database, schema version, object storage, Redis), Prometheus `/metrics` behind a token, JSON access logs with route templates only, security headers | Done |
| Operations: Alembic migrations, S3/MinIO storage with server-side encryption, Docker Compose stack, Postgres CI | Done |
| Citations: recognised in any pasted text and looked up in the corpus; AI statements that name a citation missing from their sources are flagged | Done |
| Judgments: paragraph references, AI summary with checked quotations, comparison of two to four, later treatment (suggested by rule, confirmed by a corpus administrator) | Done |
| Statutes: one entry per section or rule, with dates in force where recorded | Done |
| Saved conversations about a matter, private to the person who asked, with follow-up questions | Done |
| Evidence: facts stated by each side with their source, links to documents that support or contradict them, a matrix that shows gaps, and comparison of statements; each item reviewed on its own | Done |
| Document drafting: nine built-in templates and firm templates, filled from approved facts and chosen authorities; versions with comparison; checks before approval; Word, clean copy, print to PDF | Done (built-in templates need an advocate's review) |
| Clients and enquiries: intake form, review of what the client said, conflict check by name, intake report, conversion to a matter; parties, notes, activity, responsible person and assigned tasks | Done |
| Court orders: records linked to hearings and tasks, directions read from an order as suggested tasks | Done |
| Court data source: compares the diary with a file of listings, suggests changes and notifies the people on the matter | Built; off by default, and no real court source is connected |
| Assistant: a request becomes a plan of existing workflows that the user can change; it stops for an advocate's review before a document is written; each step shows its sources, model and tokens | Done |
| Second reading of a draft: rules plus a model that may raise doubts but cannot approve | Done (not yet measured with a live model) |
| Retention: how long questions and AI answers are kept, closed matters listed for deletion, matters on hold; erasing a firm or a person | Done |
| Audit log sealed every minute, so that a later change can be found; opening a document or a draft is logged | Done |
| Backup and restore with checksums; alert rules; [runbook](docs/RUNBOOK.md) | Done (restore rehearsed on PostgreSQL; alerts not yet run in Prometheus) |
| Quality report: what people approved, corrected or rejected, and how quotations held up | Done |
| Vector retrieval, SSO, client portal, live court-status feed | Not built yet |

## Architecture

```
frontend/  Next.js 15 + TypeScript (App Router, client components)
backend/   FastAPI modular monolith
  app/
    models.py           system of record (SQLAlchemy): tenants, matters, documents, pages,
                        events, tasks, AI executions, drafts, legal sources/authorities, audit
    deps.py             auth context; tenant filter + matter authorization (runs before retrieval)
    downloads.py        safe download names; keeps quarantined files from leaving
    platform_admin.py   command to confirm or revoke platform admins
    storage.py          content-addressed immutable object store (local FS; swap for S3)
    ingestion/          validation -> extraction/OCR -> classification -> page rows
    chunks.py           divides text into numbered paragraphs, clauses and sections
    indexing.py         builds the search index; rebuilds it in the background after an upgrade
    retrieval.py        keyword retrieval (BM25) with legal synonyms and date matching
    citations.py        recognises and resolves case citations; how judgments treat each other
    ai/provider.py      model-provider abstraction (Anthropic Claude, or offline)
    ai/workflows.py     matter Q&A, chronology, research note: fixed, auditable workflows
    conflicts.py        names shared with existing clients and parties
    ai/intake.py        what a new client said: people, dates, facts, questions, gaps
    templates.py        built-in templates and the fields a template can use
    drafts.py           versions, checks before approval, clean copy
    ai/documents.py     documents written from templates
    ai/evidence.py      facts, evidence links, matrix, statement comparison
    plans.py            plans of several workflows, with a pause for review; built on the job table
    ai/routing.py       proposes which workflows a request needs
    ai/verification.py  second reading of a draft: raises doubts, never certifies
    courtwatch.py       compares the diary with a permitted court data source; notifications
    ai/directions.py    what a court order directs, by whom and by when
    ai/judgments.py     judgment summaries and comparisons
    ai/validation.py    deterministic citation verification
    routers/            HTTP API under /api
    jobs.py             background jobs: start, cancel, resume after a crash; access checked again at run time
    usage.py            records every model call; limits per user (daily) and firm (monthly)
    row_security.py     PostgreSQL row-level security and the restricted database role
    reminders.py        daily e-mail of hearings and deadlines
    audit_seal.py       seals the audit log and checks it
    retention.py        what is kept for how long, and erasing
    backup.py           backup and verified restore
    quality.py          counts for a pilot
    worker.py           standalone worker: documents, authorities, AI jobs, reminders
```

Design choices, following the roadmap:

- **No autonomous agents.** A plan runs only workflows from a fixed list, after a person starts it. Each AI feature is a single structured-output call with a fixed JSON schema, followed by deterministic validation. Every run is stored in `ai_executions`: provider, model, prompt version, retrieved source IDs, output, validation result and lawyer feedback.
- **Documents are untrusted input.** Source text goes inside delimiters that it cannot close. The system prompt tells the model to treat it as evidence only. Retrieval only ever sees the authorized matter, so a prompt injection cannot reach other matters' data.
- **Graceful degradation.** If the AI provider is unavailable or not configured, Q&A returns the most relevant passages, chronology falls back to rule-based date extraction, and research returns ranked passages. Each of these responses says so.
- **Derived indexes.** The search index is computed from the stored pages and can be rebuilt at any time (`indexing.py`).
- **Source rights first.** You can't ingest an authority until its source has a terms-review date and commercial use isn't marked restricted. Superseded versions stay available, and search can include them.

## Running locally

New to Vidhi? Read the [user guide](docs/Vidhi-User-Guide.pdf). It shows how to start it and how to use each page.

Vidhi has three parts. Each runs in its own terminal, and stays open while you work.

| Part | What it does | Address | Needed |
|---|---|---|---|
| Backend | API, database, document reading, AI jobs | http://localhost:8000 | Always |
| Worker | Daily court checks and reminder e-mails | none | For those two |
| Frontend | The website | http://localhost:3000 | Always |

The database is a SQLite file in `backend/data`, so there is no database server to start. To run everything in containers with PostgreSQL instead, see [Docker Compose](#docker-compose-postgresql-redis-clamav-api-worker-web).

### Set up once

You need Python 3.11+ and Node 20+. Run these from the repository folder.

Windows (PowerShell):

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
cd ..\frontend
npm install
```

macOS or Linux:

```bash
cd backend
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
[ -f .env ] || cp .env.example .env
cd ../frontend
npm install
```

Then set `VIDHI_JWT_SECRET` in `backend/.env`. Without it, everyone is signed out each time the backend restarts. This makes a value:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### Start all services

Open three terminals in the repository folder. On macOS or Linux, write `.venv/bin/python` in place of `.venv\Scripts\python`.

Terminal 1, backend. It creates or updates the database when it starts:

```powershell
cd backend
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Terminal 2, worker. Start it once the backend is running:

```powershell
cd backend
.venv\Scripts\python -m app.worker
```

Terminal 3, frontend:

```powershell
cd frontend
npm run dev
```

Open http://localhost:3000 and create a workspace, or load the [demo data](#demo-data-fictional).

- **Check the backend:** http://localhost:8000/ready. The API documentation is at http://localhost:8000/docs.
- **Stop:** press Ctrl+C in each terminal. Your data stays in `backend/data`.
- **After changing `backend/.env`:** restart the backend and the worker.
- **While changing backend code:** add `--reload` to the uvicorn command.
- **Another API address:** copy `frontend/.env.example` to `frontend/.env.local` and change it there.

### Platform admins

Platform admins manage the shared legal corpus and source registry. List their addresses in `VIDHI_PLATFORM_ADMINS`, register each account, then confirm it once on the server:

```bash
python -m app.platform_admin grant admin@example.in      # docker compose exec api python -m app.platform_admin grant ...
```

Listing an address is not enough, because registration does not verify who owns it. The command shows which account and firm registered the address before you confirm. When upgrading an existing deployment, run it once for each current platform admin; until then they lose access to corpus management. `revoke` removes the rights.

### Claude credentials

AI features call Claude (`claude-opus-5-5`) through the official Anthropic SDK. Sign in with `ant auth login`, or set `ANTHROPIC_API_KEY` in the terminals of the backend and the worker before starting them (it is not read from `.env`). If Claude Code warns that its own `/login` is expiring, run `/login` first. Otherwise Claude Code may switch to this sign-in, which sends the conversation to the Console organization and bills it there.

Without credentials, or with `VIDHI_LLM_PROVIDER=offline`, the app runs in extractive mode with no model calls.

The provider enables the server-side refusal fallback (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`). Set `VIDHI_LLM_FALLBACKS=false` if your platform doesn't support it.

### Demo data (fictional)

With the backend running:

```powershell
cd backend
.venv\Scripts\python scripts\seed_demo.py
```

This creates `demo@vidhi-demo.in` / `vidhi-demo-password` and a fictional commercial recovery matter. Its three-page plaint contains a deliberate dispute over a delivery date. All the names in it are invented.

### Separate worker

Set `VIDHI_INLINE_WORKER=false` on the API, then run `python -m app.worker`. It reads documents and authorities, runs AI jobs and sends reminders. You can run several workers: each item is claimed atomically, so it is processed only once.

AI work started from the web application runs as a background job that shows progress, can be cancelled, and survives a page reload. API clients get the same with `?background=true`; without it the request waits for the result.

### AI usage limits

Every model call is recorded with its tokens. By default one user can use 2 million tokens a day and one firm 30 million a month (`VIDHI_AI_USER_DAILY_TOKENS`, `VIDHI_AI_FIRM_MONTHLY_TOKENS`; 0 removes the limit). Admins see usage under Administration.

### Reminders

Users can ask for a daily e-mail of hearings and deadlines on their Account page. It needs `VIDHI_MAIL_BACKEND=smtp`. Treat it as a convenience: it does not replace the court's cause list or the chambers' own diary.

### Court data source

Off by default. Vidhi does not read court websites. There are two ways to connect a source.

**eCourtsIndia** (ecourtsindia.com) is a private company, not the government's eCourts service. It charges per request. Set these in `backend/.env`:

```
VIDHI_COURT_SOURCE=ecourtsindia
VIDHI_ECOURTSINDIA_API_KEY=...
VIDHI_COURT_SOURCE_TERMS_REVIEWED_ON=2026-12-26   # the date someone read its terms of use
```

Test the key with `python -m app.ecourtsindia`, which uses no credit. Adding `--cnr` and a CNR reads one case and uses credit. In the matter, enter the CNR under Overview and switch checking on beside the court orders. Only the CNR is sent. Each check asks for a fresh copy and then reads the case, and the worker checks once a day unless `VIDHI_COURT_SOURCE_INTERVAL_HOURS` says otherwise. In December 2026 the listed price of both together was about 1.65 rupees plus tax on the pay-as-you-go plan.

**A file.** If you hold listings that you are permitted to use, for example from a licensed provider, write them to a JSON file (the format is described in `app/courtwatch.py`) and set `VIDHI_COURT_SOURCE=file` with `VIDHI_COURT_SOURCE_NAME`, `VIDHI_COURT_SOURCE_PATH` and `VIDHI_COURT_SOURCE_TERMS_REVIEWED_ON`, the date someone checked the terms of use. The worker then compares it every few hours with each matter that has this switched on. With either source, differences are suggestions with the source's name and time beside them; the official cause list remains the authority.

### Docker Compose (PostgreSQL, Redis, ClamAV, API, worker, web)

```bash
cp .env.compose.example .env     # set POSTGRES_PASSWORD, VIDHI_APP_DB_PASSWORD, VIDHI_JWT_SECRET
docker compose up --build
```

A one-shot `migrate` service runs `alembic upgrade head` and creates the restricted database role before the API and worker start. Files are kept on a Docker volume shared by the two; set the `VIDHI_S3_*` values to use S3 instead. Earlier versions used MinIO, whose images are no longer on Docker Hub. An existing stack with files in MinIO must copy them to the new location before upgrading.

The Compose file has not been run on this machine (no Docker available). Its parts are tested: migrations, the restricted role and the full suite against PostgreSQL, and the S3 store against a mocked S3.

### Accounts and roles

People join a firm by accepting an invitation (Administration, Team). If the server can send e-mail the link is e-mailed; otherwise the admin gets a link to pass on. Someone who belongs to several firms can switch between them in the header.

Staff can prepare chronologies, drafts and diary entries, but only advocates, reviewers, admins and owners can approve them. Editing an approved draft returns it to draft. View-only users cannot export a whole matter unless an owner allows it under Firm settings.

The web application keeps its session in a cookie that scripts cannot read, and its pages run only their own scripts (content security policy). The browser sends that cookie only within one site, so serve the web application and the API under the same domain, for example `app.example.in` and `api.example.in`, and list the exact address of the web application in `VIDHI_CORS_ORIGINS`; `*` is refused. API clients send the token as `Authorization: Bearer` instead.

Sessions end after two hours without use or twelve hours in total, and signing out ends them on the server. Any user can add an authenticator app; an owner can require it for owners and admins, and `VIDHI_REQUIRE_ADMIN_MFA=true` requires it for every firm.

E-mail is off by default. Set `VIDHI_MAIL_BACKEND=smtp` and the `VIDHI_SMTP_*` settings to use any SMTP service. Without it, an operator can print a password reset link or remove a lost second factor:

```bash
python -m app.accounts reset-link someone@example.in
python -m app.accounts disable-mfa someone@example.in
```

### Keeping and deleting

Under Administration, Retention, an owner chooses after how many days questions and AI answers are cleared, and after how many days a closed matter is listed for deletion. Both are off at first. Vidhi never deletes a client's file by itself: a person opens the matter and deletes it. An admin can put a matter on hold with a reason; until it is released, nobody can delete the matter or anything in it, and its questions and AI answers are not cleared.

Operators can erase a whole firm or a person, back up and restore, and check the audit log. The commands are in the [runbook](docs/RUNBOOK.md).

### What the citation badges mean

"Quote found" means the quotation appears word for word in the cited page. "Check" marks a statement whose date, figure or negation does not match its quotation, or a statement of law that cites only a case document. Neither proves that the quotation supports the statement; an advocate has to read it.

### Replaced documents

Uploading a new file under the same name creates a new version. If most of the words match, answers, research notes, chronologies and case reviews use only the newest version and say which versions were left out. Different files that share a name, such as two called `scan.pdf`, are both used.

### Reading untrusted files

Uploads are parsed in a separate process with a time limit, a page limit and (on Linux) a memory limit, without database, storage or AI credentials in its environment. See the `VIDHI_PARSER_*` settings. This contains crashes and oversized files; it is not a full sandbox.

### OCR

Scanned pages are kept and flagged as low-confidence rather than dropped. To OCR them, install Tesseract and `pip install -e ".[ocr]"`, and set `VIDHI_OCR_LANGUAGES` to the scripts you need (default `eng+hin`; languages that are not installed are skipped). Benchmark Tesseract against real Indian court scans before relying on it, as the roadmap recommends.

### PostgreSQL and migrations

Install the extra with `pip install -e ".[postgres]"`, then set `VIDHI_DATABASE_URL=postgresql+psycopg://user:pass@host:5432/vidhi`.

The schema is managed by Alembic (`backend/migrations`). By default the API applies pending migrations at startup. In production, set `VIDHI_AUTO_MIGRATE=false` and run `alembic upgrade head` as a release step. After changing `models.py`, generate a migration with `alembic revision --autogenerate -m "..."` and review it. A test fails if the models and migrations drift apart.

### Row-level security

On PostgreSQL every table that holds a firm's data has a policy that hides other firms' rows, as a second lock behind the filters in the code. PostgreSQL ignores policies for superusers, so the API and worker must connect as a restricted role. Create it once as the owner, after migrating:

```bash
VIDHI_APP_DB_PASSWORD=... python -m app.row_security create-role vidhi_app
python -m app.row_security check      # with the application's own VIDHI_DATABASE_URL
```

The application logs a warning at startup if the policies do not apply to its role. SQLite has no such feature; use it for development only.

### Word files

A Word file has no fixed pages, so Vidhi divides it into parts and cites "part 3" rather than "page 3".

### S3 storage

Set `VIDHI_STORAGE_BACKEND=s3` and `VIDHI_S3_BUCKET`, plus optionally `VIDHI_S3_PREFIX`, `VIDHI_S3_REGION`, `VIDHI_S3_ENDPOINT_URL` (for MinIO) and `VIDHI_S3_KMS_KEY_ID` (SSE-KMS; otherwise SSE-S3). Credentials come from the standard AWS chain. Install with `pip install -e ".[s3]"`.

## Tests

```bash
cd backend && pytest -q          # no network
VIDHI_TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/vidhi_test pytest -q   # same suite on PostgreSQL (wipes that database; the URL must be a superuser)
cd frontend && npm run typecheck && npm run build
cd frontend && npm run test:e2e   # browser tests; starts its own servers and needs Chrome
cd frontend && npm run guide      # remakes docs/Vidhi-User-Guide.pdf with new pictures of the application
```

The tests cover the functional requirements and release gates:

- **Uploads and provenance:** checksums, original bytes preserved, page-level provenance, deduplication, spoofed-file rejection, and blank pages kept and flagged rather than dropped.
- **Access control:** a sweep that reads the list of routes from the application itself and calls each one as nobody, as another firm, as a colleague without access and as a reader, so a new endpoint is covered without being added by hand; plus matter-level permissions and revocation.
- **Prompt injection:** a stand-in model that obeys instructions hidden in a document cannot reach another matter, approve anything or place active content in a file.
- **Citations:** fabricated quotes and unknown source IDs are flagged, "insufficient evidence" is returned without a model call, and the app degrades cleanly when the provider fails.
- **Chronology:** ordering, source links, lawyer approval surviving re-extraction, unverifiable events discarded, and conflict candidates.
- **Corpus:** terms review is enforced before ingestion, versions are tracked with superseded filtering, and research notes are drafts that need re-approval after edits.
- **Safety and data handling:** prompt-delimiter escaping, export contents, and audit details that never contain document text.

## Advocate review

`python scripts/review_pack.py` (in `backend/`) writes three Word files to `docs/review/` in which an advocate checks the deadline rules, the templates and the test questions. They are read from the code, so make them again after a change. The folder is not committed, because returned copies name the reviewer. Once the deadline rules have been reviewed and corrected, set `RULES_REVIEWED_BY` in `app/diary.py`.

## Evaluation benchmark

```bash
cd backend
python -m app.evals.run evals/sample_benchmark.json                          # offline, no model calls
python -m app.evals.run evals/sample_benchmark.json --provider anthropic --out report.json
```

Each run builds a throw-away workspace, ingests the benchmark documents through the real pipeline, asks every question through the product's Q&A workflow, and reports:

- recall@k: whether the passages a lawyer marked as relevant were retrieved
- citations verified and fabricated
- unsupported statements
- accuracy on questions whose correct answer is "not found in the supplied material"
- required facts that the answer must mention (AI mode only)

The run exits non-zero when a gate fails, and CI runs the offline gates. [backend/evals/sample_benchmark.json](backend/evals/sample_benchmark.json) is a fictional example of the format. Replace it with a set written and reviewed by practising lawyers (roadmap section 9), and re-run it after every model, prompt, parser or index change.

A second set, `evals/yarn_benchmark.json`, has 52 questions on an invented supply dispute. The developers wrote it to compare search methods; no lawyer has reviewed it.

In offline mode, a passage counts as evidence only if it contains enough of the question's distinctive terms (`MIN_COVERAGE` in `retrieval.py`). This lets offline mode say "not found" instead of returning loosely related text. The threshold was tuned on the sample set; re-tune it on the real one.

## Operations

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness: the process answers. Use for restart decisions. |
| `GET /ready` | Readiness: database reachable, schema at the migration head, object storage and Redis reachable. 503 with the failing check named. Use for load-balancer routing. |
| `GET /metrics` | Prometheus text format, only with `Authorization: Bearer $VIDHI_METRICS_TOKEN`; 404 otherwise. Request counts and latency by route template, sign-ins by outcome, AI runs by workflow, documents by ingestion status, stale jobs, rate-limiter backend errors, model-call times, age of the oldest waiting job, age of the oldest unsealed audit event. A separate worker serves its own on `VIDHI_WORKER_METRICS_PORT`. |

Metric labels and log lines carry route templates (`/api/matters/{matter_id}`), never ids, tenant names, e-mail addresses or document text. Set `VIDHI_LOG_FORMAT=json` for log shippers; every line carries the request's correlation id, which is also stored on audit events.

Alert rules are in [ops/prometheus/alerts.yml](ops/prometheus/alerts.yml), and what to do about each is in the [runbook](docs/RUNBOOK.md).

### Load test

`backend/scripts/load_test.py` fills a throwaway installation with invented files and lets a number of people work in it. Measured on 26 December 2026 on one developer laptop that ran everything at once (PostgreSQL 18, API, worker and the test), without a model, on a matter of 1,000 pages (about 350 words each) beside 50 smaller ones. Each person waited one second on average between requests, which is busier than real use:

| | Requests a second | Median, opening a matter | 95%, all requests | 95%, search | Failed |
|---|---|---|---|---|---|
| 20 people, one API process | 18 | 26 ms | 0.3 s | 0.6 s | 0 |
| 80 people, one API process | 30 (its limit) | 0.9 s | 2.5 s | 2.9 s | 0 |
| 80 people, four API processes | 53 | 0.1 s | 0.7 s | 1.4 s | 0 |

Reading the 1,000 pages took 8.4 seconds with one worker. One process is limited by its processor, so more people need more API instances. The test does not cover answers from a model, scanned pages, the malware scanner, S3, or many large firms at once; measure those on the real servers.

## Before production

- Run behind TLS. Use SSE-KMS keys for the bucket and enable bucket versioning and object lock if your retention policy requires it.
- Install Python packages from `backend/requirements.lock` (exact versions with hashes). After changing `pyproject.toml`, regenerate it with the command at the top of the file.
- Store `VIDHI_JWT_SECRET`, `VIDHI_DATA_KEY` and `VIDHI_AUDIT_KEY` in a secrets manager, and set all three from the start: the audit key cannot be changed later without losing the ability to check older entries. Consider OIDC/SSO for larger firms.
- Follow the [runbook](docs/RUNBOOK.md): schedule backups, switch on point-in-time recovery, send logs to another system, load the alert rules, and rehearse a restore on your own servers.
- Run ClamAV (`VIDHI_MALWARE_SCANNER=clamav`, as the compose stack does) and keep its signatures updated. Scanning happens before any parser opens a file. Infected files are quarantined: nothing is extracted, the original cannot be downloaded, and a `document.quarantine` audit event is written. If clamd is down, documents wait in the queue (`vidhi_malware_scanner_errors_total` rises) instead of being opened unscanned. clamd's `StreamMaxLength` must be at least `VIDHI_MAX_UPLOAD_MB`, or large files wait forever with a "no verdict" error; the compose stack sets it (and `MaxFileSize`, `MaxScanSize`) from `VIDHI_MAX_UPLOAD_MB` at start, so set it yourself only when running clamd elsewhere. Quarantined documents are counted on the Administration overview.
- Ingestion retries back off (30 s, 60 s, 120 s ... from `VIDHI_INGESTION_RETRY_BASE_SECONDS`) and stop after `VIDHI_INGESTION_MAX_ATTEMPTS`; failed documents are the dead-letter list in Administration, Ingestion jobs, with a manual retry. The queue is the documents table itself, claimed with a conditional update, so several workers can run safely. Move to a managed queue (SQS, Celery) only if throughput needs it.
- The deadline calculator covers a short list of common periods. Have a practitioner check each rule, and load each court's published holiday list (Administration, Court holidays) before relying on it; without one only Sundays count as closed, and every result says so.
- Calendar subscription links carry their secret in the URL. Vidhi's own access log records only the route template, and the Docker image turns uvicorn's access log off, but your reverse proxy or load balancer must also mask the path of `/api/calendar/feed/` in its logs. Serve the API over HTTPS (`VIDHI_PUBLIC_API_URL`).
- Case review reads up to about 100k tokens of case file per run. Larger matters are reviewed in part, and the skipped documents are named in the result. Splitting reviews across very large files is future work.
- With more than one API instance, set `VIDHI_REDIS_URL` so login throttling is shared; without it each instance counts on its own. Set `FORWARDED_ALLOW_IPS` to the load balancer's address so the per-IP limit sees real client addresses rather than the balancer's. If Redis is unreachable, throttling fails open and `vidhi_ratelimit_backend_errors_total` rises: alert on it. Account-level throttling can also be used to lock a known user out for 15 minutes, so watch for that in audit logs (`auth.login` with outcome `throttled`).
- Build the lawyer-reviewed benchmark (section 9 of the roadmap) and run it after every model, prompt, parser or index change.
- Add embeddings only if the lawyer-reviewed benchmark shows keyword recall falling short, and only with a provider approved for client documents.
- Get legal review of every source in the registry, along with DPDP Act obligations and provider data-handling terms.
