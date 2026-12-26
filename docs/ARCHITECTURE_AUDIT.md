# Vidhi architecture audit

Audited on 26 December 2026 at commit `ba07ad3`. Findings describe that commit; fixes made since are marked below. The development sequence that follows from this audit is in [IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md).

## Summary

Vidhi is a working, tested product, not a prototype. Matter management, document processing, source-cited questions and answers, chronology and the court diary all work end to end. All 75 backend tests pass on both SQLite and PostgreSQL.

Of the seven target modules, two are largely built (case management, case intelligence), four are partly built (legal research, evidence, drafting, CourtWatch) and one has not been started (client intake).

Three things should be settled before real client files go in:

1. **Defects that affect ordinary Indian matters.** Files and matters with Hindi names cannot be downloaded or exported. Text in Tamil, Bengali, Kannada and other non-Devanagari scripts cannot be searched. The deadline calculator gives 90 days for a High Court appeal without mentioning that commercial appeals have a shorter period.
2. **The "verified" label promises more than it checks.** The code confirms that a quotation exists in the source. It does not confirm that the quotation supports the statement. A statement that contradicts its own quotation currently passes.
3. **Access-control gaps.** Anyone can claim an unregistered platform-admin address, quarantined malware is included in matter exports, and tenant isolation depends on application code alone.

None of these needs a redesign. They are listed with evidence in [Defects](#4-defects).

## How this audit was done

- Read the backend application code (models, routers, AI workflows, retrieval, ingestion, operations), the main frontend screens, and the deployment files.
- Ran the full test suite, the evaluation benchmark, the type check and a production build.
- Wrote throwaway probes, outside the repository, to reproduce suspected defects.

Findings are marked **Reproduced** (a probe showed the behaviour) or **By reading** (seen in the code, not exercised).

Not covered: the Docker Compose stack was not started, no live AI calls were made, OCR was not exercised (Tesseract is not installed on the audit machine), and the interface was read rather than used in a browser.

### Test results

| Check | Result |
|---|---|
| Backend tests, SQLite | 75 passed |
| Backend tests, PostgreSQL 18 (CI uses 16) | 75 passed |
| Evaluation benchmark, offline mode | All 4 gates passed (7 questions on one fictional document) |
| Frontend type check | Passed |
| Frontend production build | Passed, 11 pages |
| Frontend tests | None exist |
| `npm audit` (production) | 1 high, 1 moderate, both from the PostCSS copy inside Next.js 15; the offered fix is a major upgrade to Next.js 16 |
| `pip-audit` | 1 advisory: Pillow 13.0.0 (CVE-2026-137940), no fixed version listed |

The benchmark result says little about quality. It covers seven questions, and offline mode does not call a model, so it does not measure generated answers.

## 1. Current architecture

```
Next.js 15 + TypeScript (client components, bearer token in localStorage)
        |  REST /api
FastAPI modular monolith
  deps.py          authentication, tenant filter, matter permission (before retrieval)
  routers/         auth, matters, documents, workspace, diary, compare, research, admin
  ai/              provider abstraction, workflows, drafting, citation validation
  retrieval.py     BM25 computed in Python on each request
  diary.py         deadline rules, next-date extraction, iCalendar
  ingestion/       validation, malware scan, extraction or OCR, classification
        |                      |                       |
PostgreSQL or SQLite     Local disk or S3/MinIO     Redis (login throttling only)
        |
Ingestion worker (python -m app.worker), polling the documents table
```

| Area | How it works |
|---|---|
| Tenancy | `Tenant`, `User`, `Membership` with five roles, and `MatterAccess` (view, edit, owner, optional expiry). Firm owners and admins see every matter. |
| Authorisation | `load_matter` in [deps.py](../backend/app/deps.py) filters by tenant, then checks matter permission. A matter in another firm returns 404. |
| Documents | Content-addressed and never overwritten. Text is stored per page, with extraction method and confidence. |
| Jobs | The `documents` table is the queue, claimed with a conditional update. Retries back off, and stale jobs are recovered. |
| AI | One structured-output call per workflow, then deterministic validation, then an `AIExecution` record. If the provider is unavailable, the workflow returns passages instead of failing. |
| Legal corpus | Shared across firms. Each source needs a terms review before anything is ingested from it. |
| Schema | 16 tables, five Alembic migrations, and a test that migrations match the models. |

### Components to reuse

These are sound and should be extended rather than replaced:

- `load_matter` and `accessible_matter_ids`: the single route to matter data.
- `build_pack` and `validate_statements`: the evidence pack and citation check that every new AI feature should use.
- `_record` and `AIExecution`: run history. This can grow into the AI run and approval records the roadmap needs.
- `Task` with `origin` and `review_status`: already implements "suggested until a lawyer approves", which intake and evidence need too.
- The ingestion queue pattern (claim, backoff, stale recovery): suitable for long AI jobs.
- `LegalSource` rights fields and authority versioning.
- [compare.py](../backend/app/compare.py) and [diary.py](../backend/app/diary.py): deterministic and well tested.
- [evals/run.py](../backend/app/evals/run.py): runs questions through the real product workflow.

## 2. Existing features against the seven modules

### Module 1: Case management - largely built

| Capability | Status |
|---|---|
| Create, update, archive, search matters | Implemented |
| Court, case number, status, tags, matter permissions with expiry | Implemented |
| Documents, important dates | Implemented |
| Clients | Not implemented; there is no client record |
| Parties | Partial: stored as JSON on the matter, set at creation, not editable in the interface |
| Assigning advocates | Partial: access can be shared, but there is no lead or assigned advocate |
| Case notes | Partial: one description field, no dated or attributed notes |
| Activity history | Partial: firm-wide audit log for admins, nothing at matter level |
| Filters | Partial: text and status only, no paging |

### Module 2: Client intake - not started

There is no client model, intake form or conversion to a matter. Date and fact extraction can be reused.

### Module 3: Case intelligence - largely built

| Capability | Status |
|---|---|
| Questions over documents, with file, page and quotation | Implemented |
| Chronology with review, manual entries, conflict flags | Implemented, with a regeneration defect (D5) |
| Whole-file review: overview, contradictions, missing evidence, opposing arguments, client questions | Implemented |
| Comparing two documents | Implemented |
| Separating facts from inference | Implemented, needs improvement (D1) |
| Extracting parties, amounts, obligations | Partial: names and amounts on chronology events only |
| Saved conversations | Partial: runs are stored, but the Ask tab starts empty each time and follow-up questions have no context |
| Paragraph references | Not implemented for case documents; page only |

### Module 4: Legal research - partly built

| Capability | Status |
|---|---|
| Source registry with rights review, versioning, passage search, filters | Implemented |
| Research notes with citation check | Implemented, needs improvement (D1) |
| Statutory versions | Partial: whole documents are versioned, with no section model and no search as at a date (D8) |
| Citation verification | Partial: checks the quotation against the corpus, but does not resolve citation strings |
| Vector or hybrid search, reranking, query expansion | Not implemented |
| Judgment summaries, case comparison, precedent links, overruled flags | Not implemented |
| Connectors to India Code, eCourts and court sites | Not implemented; authorities are uploaded one at a time |

The repository ships no legal corpus, so research has nothing to search until material is loaded.

### Module 5: Evidence intelligence - partly built

Contradiction and missing-evidence checks exist inside the case review, and document types are classified by rule. There are no evidence items, no fact-to-evidence links, no matrix, no witness comparison and no evidence screen. Findings are saved as draft text, so they cannot be reviewed one by one.

### Module 6: Drafting - partly built

| Capability | Status |
|---|---|
| List of dates, case review, research note, comparison report | Implemented |
| Editing, approval, Word export | Implemented |
| Notices, replies, petitions, written statements, affidavits, applications | Not implemented |
| Templates | Not implemented |
| Draft versions | Not implemented; each save overwrites the last |
| Re-checking citations after a lawyer edits a draft | Not implemented |
| PDF export | Not implemented |

### Module 7: CourtWatch - partly built

| Capability | Status |
|---|---|
| Hearings, outcomes, next date, tasks, overdue items, daily board | Implemented |
| Next dates read from uploaded orders, held for approval | Implemented |
| Deadline calculator, court holidays | Implemented; one legal rule needs attention (D6) |
| Calendar download and subscription | Implemented |
| Court orders as records | Not implemented; orders are ordinary documents |
| Reminders | Not implemented; nothing is sent, and users must open the board or subscribe to the calendar |
| Court data feeds | Not implemented |

The `origin` field on tasks already separates manually entered dates from extracted ones. An "externally verified" origin will be needed for feeds.

### Shared platform

| Capability | Status |
|---|---|
| Roles, matter access, login throttling, suspension, password change | Implemented |
| Malware scan and quarantine | Implemented, with an export gap (D3) |
| Health, readiness, metrics, structured logs, migrations, CI | Implemented |
| Multi-factor authentication, password reset, email verification, invitations, single sign-on | Not implemented |
| Database row-level security | Not implemented |
| Usage limits, AI budgets, billing | Not implemented |
| Retention policy, tested backup and restore | Not implemented |
| Tracing | Not implemented |
| Agents and supervisor | Not implemented, by design; see section 6 |

## 3. Technical debt

| # | Issue | Why it matters |
|---|---|---|
| T1 | Fixed. **AI work runs inside the HTTP request.** Chronology calls the model in sequence for each part of each document. | Large files will hit proxy timeouts, and progress cannot be shown or cancelled. |
| T2 | Fixed. **Chronology holds a database transaction open during model calls.** It deletes old suggestions first and commits at the end. | On SQLite this blocks other writers; on PostgreSQL it holds row locks and a connection. By reading. |
| T3 | Fixed. **Search loads and scores every passage on each request.** Scoring alone took 0.45 s for 500 passages and 2.3 s for 3,000 on the audit machine. | Acceptable for one matter, not for a legal corpus shared by all firms. |
| T4 | Fixed. **Upload handlers block the event loop.** `upload` and `add_authority` are `async` but do synchronous database, storage and parsing work. | One large file delays every other request on that instance. By reading. |
| T5 | Fixed. **Python dependencies are not locked.** Only minimum versions are given; Compose uses `latest` MinIO images, which have since been removed from Docker Hub; Compose now uses a volume. | Builds are not repeatable. |
| T6 | Fixed. **No linting, frontend tests or dependency scanning in CI.** | Regressions in the interface go unnoticed. |
| T7 | Fixed. **Uneven records.** Chronology stores token usage for its first call only. Creating a task logs an audit event with no task id (reproduced). | Cost and audit figures are incomplete. |
| T8 | Fixed. **Matter list makes extra queries per matter; exports are built in memory.** | Slow for large firms and large files. |
| T9 | Fixed. **Word documents get invented page numbers** (about 3,000 characters each), and table text is moved to the end. | A citation to "page 4" of a Word file will not match the lawyer's copy, and nothing in the interface says so. |

## 4. Defects

Ordered by priority within each group.

### Trust and legal accuracy

**D1. "Verified" means only that the quotation exists.** **Fixed after the audit.** Reproduced. Location: [validation.py](../backend/app/ai/validation.py)

- "The goods were never delivered", citing "The goods were delivered on 2 June 2021", is marked supported and the run passes.
- An `analysis` statement with an invented quotation still leaves the run marked as passed. The individual citation is flagged, but the overall badge is green.
- A statement of law that cites a case document, rather than a legal authority, passes.
- `conflicts` and `missing_evidence` in answers carry no citations at all.

Fix: fail the run on any citation that does not check out; require statements of law to cite an authority; add checks that dates, amounts and negation match the quotation; relabel the badge "quotation found" until support is assessed.

**D6. High Court appeal deadline omits commercial matters.** **Fixed after the audit.** Reproduced. Location: [diary.py](../backend/app/diary.py)
The calculator returns 90 days for a first appeal to the High Court and says nothing about commercial disputes. Section 13 of the Commercial Courts Act, 2015 sets 60 days for those appeals. A lawyer relying on the result could file late. A practising advocate should confirm this and review every rule before the calculator is used on live matters.

**D7. Both versions of a replaced document are used as evidence.** **Fixed after the audit.** Reproduced. Location: [retrieval.py](../backend/app/retrieval.py)
When a newer `agreement.pdf` is uploaded, questions draw on both versions, and the model is not told which is current.

**D8. A future amendment replaces the law in force.** **Fixed after the audit.** Reproduced. Location: [research.py](../backend/app/routers/research.py)
Loading a version effective in 2030 immediately hides the current text. Separately, any "decided from" or "decided to" filter removes every Act, because Acts have an effective date and no decision date.

### Failures in ordinary use

**D2. Hindi names break downloads.** **Fixed after the audit.** Reproduced. Locations: [documents.py](../backend/app/routers/documents.py), [matters.py](../backend/app/routers/matters.py), [research.py](../backend/app/routers/research.py)
Downloading a file named `वादपत्र.pdf`, exporting a matter titled `राम बनाम श्याम`, and exporting its draft to Word all fail with `UnicodeEncodeError`. The cause is non-Latin text in the `Content-Disposition` header.

**D4. Most Indian scripts are invisible to search.** **Fixed after the audit.** Reproduced. Locations: [retrieval.py](../backend/app/retrieval.py), [extract.py](../backend/app/ingestion/extract.py)
Only Latin and Devanagari characters are recognised. Tamil, Bengali and Kannada samples produced no search terms, and their pages would be treated as blank scans. OCR runs in English only.

**D5. Regenerating a chronology undoes review work.** **Fixed after the audit.** Reproduced. Location: [workflows.py](../backend/app/ai/workflows.py)
Approved events reappear as duplicate suggestions, and rejected events come back.

**D9. Password-protected PDFs are retried and then fail with a technical error.** **Fixed after the audit.** Reproduced. The user sees `FileNotDecryptedError` rather than an instruction to upload an unlocked copy.

### Security defects

**S1. Unregistered platform-admin addresses can be claimed.** **Fixed after the audit.** Rights now also need confirmation on the server with `python -m app.platform_admin grant`. Reproduced (the test suite obtains its admin this way). Locations: [deps.py](../backend/app/deps.py), [auth.py](../backend/app/routers/auth.py)
Platform admin rights follow from the email address in `VIDHI_PLATFORM_ADMINS`. Registration is open and does not verify email, so whoever registers a listed address first controls the shared legal corpus. Deployments on the audited commit should register those accounts before being exposed.

**D3. Matter export includes quarantined malware.** **Fixed after the audit.** Reproduced. Direct download is refused with 403, but the export archive contains the infected file.

The remaining security findings are in the next section.

## 5. Security concerns

What is already good: permission checks run before retrieval; cross-firm and matter-level tests exist; passwords use salted PBKDF2; changing a password ends other sessions; originals are private; logs avoid identifiers and content; drafts render without raw HTML; no secrets were found in the repository.

| # | Concern | Severity | Evidence |
|---|---|---|---|
| S1 | Unregistered platform-admin addresses can be claimed | High | Reproduced; fixed |
| S2 | Quarantined files leave through export (D3) | High | Reproduced; fixed |
| S3 | Tenant isolation relies on every query being written correctly; there is no row-level security behind it | High | By reading; fixed |
| S4 | No multi-factor authentication or password reset; 12-hour token in `localStorage`, and signing out does not revoke it | High | By reading; fixed, except that the token is still in `localStorage` |
| S5 | No limit on AI use per user or firm | High | By reading; fixed |
| S6 | A small Word file can expand enormously: a 199 KB file holding 200 MB passed validation. Parsing has no time or memory limit | Medium | Reproduced; fixed |
| S7 | Filenames and authority titles are placed unescaped in the prompt, so a crafted filename can forge a source entry. Page text is escaped | Medium | Reproduced; fixed |
| S8 | Approval is not consistently restricted: staff can approve chronology events, though not drafts. Renaming an approved draft keeps its approval | Medium | Reproduced; fixed |
| S9 | View-only users can add research drafts to a matter and export the whole file | Medium | Reproduced; fixed |
| S10 | An admin can add another firm's user without consent and sees that person's name. Sign-in always opens the oldest membership, with no way to switch | Medium | Reproduced; fixed |
| S11 | The only owner can demote themselves, leaving a firm without one | Medium | Reproduced; fixed |
| S12 | Authority uploads are not scanned for malware and are parsed inside the API process | Medium | By reading; fixed |
| S13 | Sign-in timing reveals registered emails (about 740 ms against 30 ms). Registration also confirms them and is not throttled | Low | Reproduced; fixed |
| S14 | The audit log can be altered by the application's database user, and viewing a document is not logged | Low | By reading |
| S15 | No content security policy on the web application | Low | By reading |

Before live client material is used, the founder also needs to settle matters code cannot: the AI provider's retention and training terms, data location, privacy notice, customer terms, retention periods, and advice from Indian counsel on data protection and professional duties.

## 6. Architecture decisions

The product brief and the earlier Nyaya AI blueprint suggest some technology the code does not use. "Vidhi" remains the product name throughout. Recommendations:

| Suggestion | Recommendation | Reason |
|---|---|---|
| LangGraph | Not now | Current workflows are one call followed by validation. Reconsider when a workflow must pause for approval and resume. |
| Celery | Not now | The database queue already handles claims, retries and recovery. Extend it to AI jobs. |
| Eight specialist agents | Keep them as typed workflows; add a router last | Easier to test, cheaper to run, and gives the same separation of responsibility. |
| pgvector and hybrid search | Adopt in Phase 2, after a benchmark exists | Without one there is no way to show that it helps. |
| PostgreSQL full-text search | Adopt first | Removes T3 and suits exact citations. Production then requires PostgreSQL. |
| Row-level security | Adopt before the pilot | Limits the damage from one missed filter. |
| Tailwind and shadcn/ui | Not needed | The existing styles work, and changing them delivers nothing to advocates. |
| Microservices | No | Nothing in the current load calls for them. |

## 7. Missing capabilities, by value to advocates

1. Evidence matrix linking each allegation to its supporting and contradicting documents.
2. Drafting of notices, replies, applications and affidavits from approved facts.
3. A usable legal corpus, with section-level statutes and dated versions.
4. Reminders before hearings and deadlines.
5. Client records and intake.
6. Saved conversations with follow-up questions.
7. Search and OCR in Indian languages.

## 8. Highest-priority improvements

1. Fix the remaining defects (D1, D4, D6 to D9) and S6 with a regression test for each.
2. Have an advocate review the deadline rules, and withhold any rule not yet confirmed.
3. Tighten roles and approval (S8 to S11).
4. Move AI work to background jobs, with usage limits (T1, T2, S5).
5. Add row-level security (S3), then multi-factor authentication and password reset (S4).
6. Start the lawyer-reviewed benchmark, which every later retrieval and AI change depends on.
