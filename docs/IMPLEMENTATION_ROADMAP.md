# Vidhi implementation roadmap

This plan follows from the [architecture audit](ARCHITECTURE_AUDIT.md) of 26 December 2026. Codes such as D1, S3 and T1 refer to findings there.

## Approach

- Extend the existing application. No rewrite, and no change of framework.
- Finish each phase to its exit criteria before starting the next.
- Every AI output cites its source, is checked by code, and stays a suggestion until a lawyer approves it.
- Every schema change ships as an Alembic migration that preserves existing data.
- Every fix ships with a test that fails without it.

The phases match the product brief, with three changes to the order:

| Change | Reason |
|---|---|
| Background AI jobs, usage limits and row-level security move from Phases 7 and 8 into Phase 1 | Every later AI feature needs the first two, and row-level security is much cheaper to add while there are 16 tables. |
| The evaluation set starts in Phase 1 | Phase 2 cannot show that retrieval improved without it. |
| Reminders move from Phase 6 to Phase 1 | They are small, need no court integration, and prevent missed dates. |

Sizes are relative: S is a contained change, M touches several modules, L needs new tables, screens and evaluation.

## Phase 1: Stabilisation

### 1A. Correctness and safety fixes

Do these first. They are independent, so each can be its own commit.

| Work | Findings | Size | Main files |
|---|---|---|---|
| Done: encode download filenames correctly (RFC 5987) in one shared helper | D2 | S | `routers/documents.py`, `matters.py`, `research.py` |
| Done: leave quarantined and unscanned files out of exports, and list them in the manifest | D3, S2 | S | `routers/matters.py` |
| Done: stop regeneration from duplicating approved events or reviving rejected ones | D5 | S | `ai/workflows.py` |
| Done: tighten citation validation, and rename the badge | D1 | M | `ai/validation.py`, `components/Grounded.tsx` |
| Done: escape filenames, titles and focus text in prompts | S7 | S | `ai/workflows.py`, `ai/drafting.py` |
| Done: require operator confirmation before granting platform admin rights | S1 | S | `deps.py`, `routers/auth.py` |
| Done: limit expanded size, page count and parse time; reject locked PDFs with a clear message | S6, D9 | M | `ingestion/extract.py`, `pipeline.py` |
| Done: recognise all major Indian scripts in search and extraction | D4 | M | `retrieval.py`, `ingestion/extract.py` |
| Done: warn about commercial appeals, and record who reviewed each deadline rule and when | D6 | S | `diary.py`, `components/matter/TasksTab.tsx` |
| Done: use the latest document version by default, and label older ones | D7 | S | `retrieval.py`, `ai/workflows.py` |
| Done: select the statute version in force on a date; fix date filters for Acts | D8 | M | `routers/research.py`, `retrieval.py` |

### 1B. Roles and accounts

| Work | Findings | Size |
|---|---|---|
| Done: one policy for who may approve events, dates and drafts; any edit to an approved draft returns it to draft | S8 | S |
| Done: require edit access to add drafts; decide whether viewers may export | S9 | S |
| Done: invitations that the invited person accepts; firm switcher; always keep one owner | S10, S11 | M |
| Done: password reset and email verification (needs an email provider) | S4 | M |
| Done: multi-factor authentication for owners and admins; shorter sessions with revocation | S4 | M |
| Done: equal-time sign-in failures; throttle registration | S13 | S |

### 1C. Foundations for later phases

| Work | Findings | Size |
|---|---|---|
| Done: `jobs` table and worker support: queued, running, awaiting review, completed, failed, cancelled. Endpoints return a job id | T1, T2 | L |
| Done: usage recording for every model call, with firm and user limits | S5, T7 | M |
| Done: PostgreSQL row-level security, with tests that use a restricted database role | S3 | M |
| Done: move authority ingestion to the worker, with malware scanning | S12, T4 | M |
| Done: email reminders for hearings and deadlines | - | M |
| Done: lock Python dependencies; add linting, dependency scanning and basic browser tests to CI | T5, T6 | S |
| Partly done: evaluation set. 52 questions on an invented file exist; a lawyer has not reviewed them, and real, permitted files are still needed | - | M |

**Exit criteria:** every D and S finding rated high or medium is closed with a test, or accepted in writing; the suite passes on PostgreSQL; an advocate has reviewed all deadline rules; the Compose stack has been started and used end to end; the evaluation set runs with the live model.

## Phase 2: Retrieval and legal research

1. Done: search terms are stored with each passage, and an inverted index in PostgreSQL picks candidates from the shared corpus (T3). On 60,000 synthetic passages most searches took 0.2 to 0.4 s, and one made only of very common words 2 s.
2. Done: judgments are divided by numbered paragraph, Acts by section or rule, and case documents by paragraph or clause, each with a stable reference.
3. Done: provisions with their own dates in force. A corpus administrator records them and must give the source; "not recorded" is shown as such.
4. Not built: embeddings in pgvector. They need an embedding provider approved for client documents, and the lawyer-reviewed evaluation set to show that they help.
5. Built, off by default: query expansion and reranking by the model (`VIDHI_QUERY_EXPANSION`, `VIDHI_RERANK`). Neither has been run against the live model. Legal synonyms, date matching and better stemming are always on; they raised recall at 8 from 0.875 to 0.958 on the synthetic benchmark (`evals/yarn_benchmark.json`). Some of these rules were written after looking at that benchmark's misses, so expect a smaller gain on real files.
6. Done: neutral, SCC, SCC OnLine, AIR, SCR, SCALE, JT and CriLJ citations are recognised and resolved to the corpus, or marked as not found. A citation in an AI answer that is not in its sources is flagged.
7. Done: links between judgments are suggested by rule from words such as "overruled", and shown as unchecked until a corpus administrator confirms them.
8. Done: judgment summaries, comparison of judgments, saved conversations and follow-up questions.

**Needs a decision first:** which practice area and courts to cover, and which sources may be used commercially.

**Exit criteria:** measured improvement over the Phase 1 baseline; no fabricated citations in the evaluation set; the interface states what the corpus covers and when it was updated.

## Phase 3: Evidence intelligence

1. Done: tables for facts, evidence items and the links between them (supports, contradicts, mentions), each with document, page, quotation and review status.
2. Done: fact extraction as a background job. Without a model, numbered paragraphs of pleadings are listed as they stand.
3. Done: evidence matrix: allegations down the side, documents across, gaps visible.
4. Done: statement comparison across any one to eight documents. Without a model, only similar events with different dates and documents that are mentioned but not on file are listed.
5. Done: each fact, link and finding is reviewed on its own, and only approved ones reach the exported matrix. Running the extraction again keeps every decision.

Findings are worded as possible inconsistencies. Vidhi never concludes fraud, perjury or misconduct: the prompt forbids it, and a check marks words such as "forged" or "lied" unless the quoted document uses them.

**Exit criteria:** precision and recall of contradiction flags measured on advocate-labelled files; every cell in the matrix opens its source page. The second is met. The first is not: it needs files labelled by an advocate, and no run with the live model has been made.

## Phase 4: Drafting

1. Done: draft versions, with comparison between any two (reusing `compare.py`). An edit made on an outdated copy is refused.
2. Done: templates per firm, with nine built-in ones to copy (notice, reply, plaint or petition, written statement, affidavit, application, submissions, memorandum, brief). The built-in templates give structure only, name no provision, and have not been reviewed by an advocate.
3. Done: generation from approved facts, approved events, the advocate's instructions and the authorities they choose. Missing details become visible "[TO FILL: ...]" marks.
4. Done: checks repeated after each edit and before approval: open placeholders, citations, quotations, dates and figures against the cited source. Approving with open points needs a second confirmation, which is recorded.
5. Done: formatted Word output, and a clean copy once approved. PDF is made with the browser's print dialog, which sets every Indian script correctly and needs no extra library; there is no PDF from the API.

**Exit criteria:** no unsupported fact enters a draft unmarked; advocates report that editing takes less time than drafting from scratch. The first is met by the checks above, within what rules can detect. The second needs pilot advocates, and generation has not been run with the live model.

## Phase 5: Client intake

1. Done: client records linked to matters; parties moved from JSON to a table, with existing data migrated. Matters also have a responsible person, notes, an activity list and assigned tasks.
2. Done: intake form completed by chamber staff ("Enquiries"). A client-facing form comes later, after a security review.
3. Done: extraction of dates, people, events, possible issues and missing information, all for review. Without a model only dates and gaps in the form are found.
4. Done: conflict check against existing clients and parties, run again at approval. It compares spellings only, and hides which matter matched from people who cannot open it. A possible conflict needs a written note before approval.
5. Done: conversion of an approved intake into a matter without retyping. Files are uploaded to the matter afterwards.

**Exit criteria:** an approved intake produces a complete matter; nothing in the report reads as legal advice.

## Phase 6: CourtWatch

1. Done: court orders as records, linked to hearings, directions and tasks.
2. Done: directions extracted from orders as suggested tasks, each with its quotation. Without a model a rule finds them.
3. Done: dates taken from a source show its name and the time it was produced, and stay suggestions until a person confirms them.
4. Partly done: an adapter that reads a JSON file which the operator obtains lawfully. It is off by default and will not start without a source name and the date its terms were checked. A second adapter (`app/ecourtsindia.py`) reads the paid API of eCourtsIndia, a private company, by CNR. It is also off by default. Vidhi does not collect data from court websites.
5. Done: notifications in the application and in the daily e-mail when a listing changes. A source that fails, is out of date or does not list the case is shown as such.

**Needs a decision first:** a lawful and reliable court data source. If there is none, the manual workflow and uploaded orders remain the product.

**Exit criteria:** missed-update rate measured against official listings (not possible until a real source exists); no feed is described as real time unless it is.

## Phase 7: AI orchestration

By this point each specialist exists as a typed workflow running as a job. This phase adds:

1. Done: a request made in the assistant is turned into proposed steps. The model sees the request, never a document, and can only pick from a fixed list. Code sets the order and rejects dates, amounts and citations that the model adds. Without a model, words in the request choose the steps.
2. Done: plans of up to six chosen steps, which the person can change before starting. Each step is an ordinary job with that person's access.
3. Done: a plan that prepares facts, dates or research stops before a document is written, until an advocate has reviewed them and chosen the authorities.
4. Done: every draft in a plan is checked by the rules and by a second reading. A doubt has to quote the draft, joins the points to settle before approval, and cannot remove one. It can also be asked for on any draft.

**Decision: extend the job table.** The plans are short lists without loops or branches. The job table already has retries, cancellation, limits per firm, access checks at run time and a record of each run, so LangGraph would add a second place where state lives and give nothing in return. Reconsider if plans need branches or loops.

**Exit criteria:** every step is recorded with inputs, sources, cost (in tokens) and approver; no workflow can reach data its user cannot. Both are met and tested in `backend/tests/test_plans.py`. How well the model chooses steps and raises doubts has not been measured with a live model.

## Phase 8: Production readiness

1. **Not done:** an independent security test. What exists is our own: `test_isolation_sweep.py` calls every route as nobody, as another firm, as a colleague without access and as a reader, and `test_prompt_injection.py` runs a stand-in model that obeys instructions hidden in a document. The people who wrote the code also wrote these tests, so they do not replace an outside tester.
2. Done: a load test (`backend/scripts/load_test.py`), with results in the README. It covers one large matter. The search of the shared corpus was measured in Phase 2 on 60,000 synthetic passages.
3. Done: backup and a restore that checks every file and the audit log, rehearsed on PostgreSQL by the test suite. **Not done:** point-in-time recovery, which depends on the chosen database host; the runbook says what to switch on.
4. Done: one correlation id leads from a request through its jobs to model calls and audit events; alert rules; `docs/RUNBOOK.md`. No tracing product was added, since one id in the logs answers the same questions for a single application. **Not done:** the alerts have not run in a real Prometheus.
5. Done: retention settings, matters on hold, erasing a firm or a person, a sealed audit log and logged viewing (S14). Also the session cookie and content security policy (S15).
6. **Not done:** a pilot with 5 to 10 advocates, measuring time saved, corrections, citation errors and willingness to pay. Administration, Quality counts corrections and quotation errors; time saved, missed facts and willingness to pay must be asked.

**Decisions.** The audit log is sealed in batches by the worker rather than chained at every write, because a chain at every write would make all requests of all firms wait for each other. Client files are never deleted by a timer, because a wrong setting would destroy a case file.

A small pilot using synthetic or fully anonymised files can start after Phase 1. Live client files should wait for the security test, restore rehearsal, provider terms and counsel's review.

## Decisions needed from the founder

| Decision | Needed before |
|---|---|
| An advocate to review deadline rules and evaluation questions | Phase 1 exit |
| Whether view-only users may export a matter | 1B |
| Email provider | 1B password reset, 1C reminders |
| AI usage limits per user and firm | 1C |
| Pilot practice area and courts | Phase 2 |
| Rights to use each legal source commercially | Phase 2 |
| Data region and AI provider terms | Live client files |

## Next step

1A is done. Regression tests are in `backend/tests/test_phase1_fixes.py` and `test_phase1_grounding.py`. The deadline table still needs an advocate: every computed date says it has not been reviewed, and `RULES_REVIEWED_BY` in `diary.py` records the review once it happens.

1B is done; tests are in `backend/tests/test_accounts.py`. Defaults chosen until the founder decides otherwise: view-only users cannot export (an owner can allow it), and no e-mail provider is configured (any SMTP service works). Sessions moved from `localStorage` to a cookie in Phase 8.

1C is built; tests are in `test_jobs.py`, `test_row_security.py` and `frontend/e2e`. Default limits (2 million tokens per user per day, 30 million per firm per month) are placeholders for the founder to set.

Still open from the exit criteria of Phase 1, because they need people or services this work did not have: an advocate's review of the deadline rules and evaluation questions, a run of the evaluation set with the live model, and a first start of the Compose stack.

Phases 2 to 8 are built as far as code can take them. Each phase above says what is missing. What remains needs people or accounts outside this repository, in this order:

1. Start the Compose stack once on a machine with Docker, and let CI run.
2. An advocate reviews the deadline rules, the nine templates and the evaluation questions, and labels a few files for contradictions.
3. Choose the database host, data region, AI provider terms and e-mail provider. Then run the evaluation set with the live model and set the usage limits.
4. An outside security test, and a restore rehearsed on the chosen host.
5. The pilot, first with synthetic or anonymised files.
6. Counsel's review of each legal source, and a licensed source of court data before CourtWatch is switched on.
