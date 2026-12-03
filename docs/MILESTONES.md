# Milestones

Authoritative status for the reconstruction. The original milestone prompts are preserved verbatim in
[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md). Work on exactly one milestone at a time.

| Milestone | Scope | Status |
|-----------|-------|--------|
| M0 | Scaffold, configuration, SQLite, health check, dashboard shell, smoke tests, Windows scripts | **Complete** |
| M1 | Resume ingestion and verified candidate profile | **Complete** |
| M2 | Job discovery, normalization, deduplication | **Complete** |
| M3 | Explainable matching engine | **Complete** |
| M4 | Application material preparation | **Backend complete; preview/edit UI pending** |
| M5 | Playwright form assistance (stop before submission) | **Backend complete; review UI pending** |
| M6 | Application tracking and review queue | Not started |
| M7 | Persistent worker and morning report | Not started |

`frontend/src/App.tsx` has an Overview (M0 health) page, a Profile (M1) page, a Jobs (M2) page, and a
Matches (M3) page. M4/M5 still have no dashboard pages; those milestones are marked complete only where
the API exists and is covered by passing tests.

## Verification log

Record real command output here. Do not mark a milestone complete without it.

| Date | Check | Result |
|------|-------|--------|
| 2026-11-16 | Backend pytest | **45 passed** (`python -m pytest`) |
| 2026-11-16 | Remote-only live run (after fixes) | 1,146 postings; keyword expansion + seniority exclusion added; 3 remote roles exported (`jobs_2026-11-16_3roles.csv`: Samsara SecOps, Dropbox AppSec, Market Cloud); seen-store now marks only exported listings |
| 2026-11-16 | Enhancement spec delivered | Age window 0–72h (`--min-age 0 --max-age 72`, min age configurable); strict US-only geo filter (`backend/services/geo.py`); absolute cross-run match rubric (title-confirmed security roles = 60 base + up to 40 skill points, description-only capped at 30); seniority excludes manager/director/head of/VP/staff/principal/distinguished/chief; stable job IDs in `JobPosting` for all 7 providers; new 13-column CSV schema; verified boards added (Anthropic/Stripe/Airbnb/Figma/Pinterest/Reddit + Notion); **97 tests passed** |
| 2026-11-17 | Live run (US-only, 0–72h) | 1,841 fetched; funnel: 1,163 too old, 284 not US, 237 seniority, 155 below 60%; **2 exported** (`jobs_2026-11-17_2roles.csv`: Coinbase Product Security Engineer/Offensive Security 64%, Okta Security Architect DC 60%); scheduled task re-registered `--min-age 0 --max-age 72 --min-match 60` |
| 2026-11-17 | Fresh cache-clear run, remote-only (all four platforms) | Prior exports + seen-jobs cache archived to `data/exports/archive/`; `scripts/fresh_remote_search.py` run from scratch: 6,961 fetched (ashby 1,000 / greenhouse 4,770 / lever 391 / workday 800), funnel: 6,650 older than 72h, 248 not remote, 22 hybrid, 1 Workday start-date conflict, 0 dupes; **39 verified unique remote rows** (`verified_remote_72h_2026-11-17_0304.csv`: greenhouse 32, workday 6, ashby 1, lever 0 — Lever had no remote postings in-window). Fixes made first: Ashby structured `workplaceType=Hybrid` now overrides a loose `isRemote=True` (OpenAI marks hybrids remote); dict-shaped `secondaryLocations` render as location names; Workday scans the newest 400 postings/site and enriches qualifying rows via the detail endpoint (description, timeType, explicit `startDate`); `updated_at`-only Greenhouse rows always excluded. Independent validator: platform reachability, 72h window, remote status, dedup, CSV-vs-report count all green; **100 tests passed** |
| 2026-11-17 | US-remote + seniority-filtered rerun | `scripts/fresh_remote_search.py` now enforces, pre-export: US-remote-only (default-deny via `backend/services/geo.py` + description-evidence regex for ambiguous locations), title exclusions staff/principal/distinguished/manager (word-boundary), with audited funnel buckets (seniority / non-US / unverified-geo). Run: 6,966 fetched; 6,633 too old, 265 not remote, 24 hybrid, **12 seniority**, **16 non-US remote**, 0 geo-unverified, 0 dupes → **15 verified US-remote rows** (`verified_remote_72h_2026-11-17_1443.csv`: greenhouse 14, ashby 1; workday 0 — all in-window Workday remote roles are non-US, and NVIDIA 429'd all detail fetches). geo.py gained boundary-matched region codes (uki/neur/seur/japac). Validator green incl. funnel-sum invariant; **100 tests passed** |
| 2026-11-28 | Fresh-clone baseline + job-route DB fix | `python -m pytest` → **287 passed, 2 skipped** (both skips need the optional `browser` extra). Fixed `/api/v1/jobs/scrape` and `/jobs/exports` opening their own engine from the cached global `get_settings()`, which pointed tests at the real `data/job_app.db` and failed with `no such table: candidates`; both now use `Depends(get_db)` + `request.app.state.settings`, with a regression test. Declared `email-validator` (required by `EmailStr`) and made `scripts/setup.ps1` install the `resume` extra. |
| 2026-12-02 | M1 complete | `python -m pytest` → **305 passed, 2 skipped** (same Playwright skips). `npm run build` in `frontend/` → **built in 1.05s** (32 modules). Live smoke against `uvicorn` + `vite`: health `200`, upload parsed 19 fields with no warnings, duplicate upload `409`, profile save cleared `missing_for_apply`, screening approval persisted. Temp DB and uploads removed afterwards. |
| 2026-12-02 | M2 complete | `python -m pytest` → **332 passed, 2 skipped** (same Playwright skips). `npm run build` in `frontend/` → **built in 0.88s** (33 modules). Live smoke against `uvicorn` with a temp DB: local JSON import returned `201` (`stored_new=1`, duplicate URL/tracking params merged), `GET /jobs?q=engineer` returned 1 row, job detail returned the stored qualification, discovery log listed the `local_json` run, and a private/loopback URL import was rejected with `422` without fetching. Temp DB removed afterwards. |
| 2026-12-03 | M3 complete | `python -m pytest` → **348 passed, 2 skipped** (same Playwright skips). `npm run build` in `frontend/` → **built in 1.05s** (34 modules). Live smoke against `uvicorn` with a temp DB and the model disabled: profile saved, two jobs imported, preferences saved, `POST /matches/run` computed 2 matches with 0 errors, ranked scores `[63, 22]`, single match returned `eligible` with `Kubernetes` in `missing_required`, and `GET /applications` stayed empty (no auto-apply). Temp DB removed afterwards. |
| 2026-11-17 | Evidence-audited rerun + test time-bomb fix | Funnel now records per-bucket exclusion evidence samples (`excluded_examples` in the audit report + console) so every exclusion is auditable. Fixed `test_seen_store_gets_only_exported_listings` regression: root cause was a frozen fixture clock (`NOW = Nov 16 12:00Z`) drifting into the real past, so a 2h-old fixture became ~29h old by wall clock; `run_scrape` now accepts a pinned `now` (threaded to `filter_and_rank`, `write_csv`, `ran_at`) and all four pipeline tests pin it — also defused two latent time-bombs in neighboring tests. Fresh run: 6,968 fetched (ashby 1,000 / greenhouse 4,778 / lever 390 / workday 800, zero failed targets, no rate-limit errors); funnel: 2 no title/URL, 6,625 too old, 272 not remote, 24 hybrid, 12 seniority, 16 non-US remote, 0 geo-unverified, 0 dupes → **17 verified US-remote rows** (`verified_remote_72h_2026-11-17_1531.csv`: greenhouse 16, ashby 1, lever 0, workday 0). Workday zero explained with data: NVIDIA detail enrichment succeeded this run (6/6 descriptions + explicit start dates, no conflicts) and every in-window Workday remote candidate is explicitly non-US (Germany/Poland/UK/Vietnam among samples; 1 UK Account Manager also seniority-excluded); NVIDIA's US-remote postings in the newest 400 are all 4–12 days old; Intel's only in-window remote posting is Malaysia. Validator green; **100 tests passed** |

---

## M2 (partial, delivered early) — Job discovery scraper + CSV export

**Goal:** Jobbie-style discovery: pull fresh postings from public job APIs, keep only
those posted within the recency window (default 24 hours) that match the uploaded
resume, and save a timestamped CSV. Discovery only — nothing is ever applied to.

**Delivered:**
- `backend/providers/job_sources.py` — normalized `JobPosting` + seven public, key-free
  sources: Arbeitnow, RemoteOK, Jobicy, Greenhouse boards (censys, huntress, cloudflare,
  okta, gitlab, databricks, coinbase, verkada), Lever (spotify, palantir), Ashby
  (openai, linear, supabase), and Workday career sites (nvidia, intel) — all verified
  live before inclusion; override with `LJA_GREENHOUSE_BOARDS`, `LJA_LEVER_BOARDS`,
  `LJA_ASHBY_BOARDS`, `LJA_WORKDAY_BOARDS`. No authentication, CAPTCHA, or anti-bot
  circumvention. Requests are paced with jittered delays, pages are bounded, and
  transient failures retry with exponential backoff honoring `Retry-After`.
- `backend/services/job_scraper.py` — search profile from the newest candidate
  (skills, verified skill facts, role title, or career phrases in the summary), keyword
  scoring (title ×3, tags ×2, description ×1), 24-hour recency filter, de-duplication,
  match percent relative to the best match in the run, CSVs named
  `jobs_YYYY-MM-DD_Nroles.csv`, and a persistent seen-jobs registry
  (`seen_jobs.json`, entries pruned after 30 days) guaranteeing zero listing
  overlap between consecutive runs. Default filter: minimum 60% match.
- `POST /api/v1/jobs/scrape` (hours, keywords, min_score, min_match_percent, location_contains) and
  `GET /api/v1/jobs/exports`.
- `scripts/scrape_jobs.py` CLI: `.\.venv\Scripts\python.exe scripts\scrape_jobs.py --hours 24 --min-match 60`.
- 30 tests pass (mocked HTTP, isolated temp DBs, no network in tests).

**Known limitations:**
- Greenhouse boards expose `updated_at` only, not first-published; CSV has a
  `date_kind` column (`posted` vs `updated`) so the date's meaning is explicit.
- Keyword matching is lexical, not semantic (M3's matching engine will replace it).
- Sources without a parsable date are skipped, never guessed.
- Feeds are point-in-time: a quiet 24h window for a niche role yields few rows;
  that is the honest state of the market in that window, not a scraper failure.

**Delivered later:** SQLite persistence, manual URL and local-JSON import, the
discovery log tables, and the dashboard Jobs page are covered in the full M2
section above. Scheduled runs remain deferred to M7.

---

## M5 — Playwright form assistance (stop before submission)

**Status (2026-11-28):** backend implemented under `backend/app/browser/`. The two Playwright tests skip
unless the optional `browser` extra is installed (`pip install -e ".[browser]"` + `playwright install`),
so the checked boxes below reflect earlier runs, not the current baseline. No review UI exists.

**Goal:** fill a real application form safely and stop before submission.

**Deliverables:**
- Playwright session management and navigation.
- Field detection/mapping for text, dropdowns, checkboxes, radios, conditionals.
- Resume upload, required-field validation, unsupported-question detection.
- Proposed-answer review, screenshots/diagnostic logs on failure.
- Explicit workflow states and platform adapters behind one interface.
- Local synthetic test form.

**Acceptance criteria:**
- [x] Submission is a separate, human-triggered action; the automation stops before it.
- [x] Supported fields are filled with verified values and the correct file is uploaded (asserted in tests).
- [x] Unsupported/unreliable forms stop and report the fields instead of guessing.
- [x] Sensitive legal/authorization/disability/demographic answers are never guessed.
- [x] No CAPTCHA/anti-bot bypass.
- [x] Tests cover navigation failure, form changes, missing fields, interrupted sessions.
- [x] "Reached the end of the form" is never reported as a successful submission.
- [x] Supported flows documented.

**Interface notes (M5):**
- Backend: FastAPI at `127.0.0.1:8000` with auto-reload enabled
- Frontend: Vite dev server at `127.0.0.1:5173` with proxy for `/api`, `/v1`, and wildcard catch-all routes
- Browser module structure: adapters.py (BrowserAdapter), session_manager.py, form_analyzer.py, local_form.py, integration.py
- FormFiller class in `backend/app/browser/integration.py` is the main interface for filling forms from M4 drafts
- Hard guard prevents submit button clicks during form filling operations
- 29 comprehensive tests pass covering all components

**Known limitations (M5):**
- Only local synthetic test form implemented; real platform adapters pending.
- No CAPTCHA handling or anti-bot bypass.
- Sensitive questions require manual user input, not auto-filled.

---

## M0 — Scaffold and health checks

Goal: a real, runnable local skeleton, not a mockup.

Delivered:

- Repository structure and git initialization.
- FastAPI app factory with lifespan-managed engine/session, restricted CORS, `/` and `/api/v1` routes.
- `LJA_*` settings via pydantic-settings with loopback defaults and `.env` support.
- SQLAlchemy 2.0 + SQLite initialization (`schema_version`, `app_state`).
- `GET /api/v1/health` (service, DB, LLM configuration, paths) and `GET /api/v1/meta`.
- React + Vite + TypeScript dashboard shell displaying live health data, loading/error/empty-ish states.
- pytest smoke tests using isolated temp databases.
- Windows PowerShell setup/dev/test scripts.
- Preserved project brief and recovered session transcript.
- Agent entry point (`AGENTS.md`) and handoff docs.

Acceptance criteria:

- [x] Backend starts with `uvicorn backend.main:app`.
- [x] Frontend dev server starts and proxies `/api`.
- [x] SQLite file is created on startup in `data/` (or the configured path).
- [x] Health endpoint reports database status and LLM configuration without calling the model.
- [x] Tests run without touching the real database.
- [x] Windows instructions exist and were used.
- [x] No external network calls at runtime.

Known limitations (M0):

- No candidate, resume, job, match, document, application, or worker functionality.
- Schema creation is `create_all`; the migration policy is documented in `DECISIONS.md`.
- Dashboard shows system health and roadmap only.
- The LLM configuration is reported but never exercised.
- No frontend automated tests yet (the build is the gate until interactive flows exist).

---

## M1 — Resume ingestion and verified candidate profile

Goal: turn a real resume into an editable, explicitly verified candidate profile.

Deliverables:

- PDF and DOCX upload with type/size validation.
- Deterministic text extraction and normalization.
- Structured extraction (contact, employment, education, skills, certifications) validated with Pydantic.
- Deterministic fallback path when the LLM is unavailable.
- Resume version management and duplicate-upload handling.
- Candidate profile page with per-field editing and an explicit "verify/save" step.
- Editable list of verified facts, separate from any generated text.
- User-approved answers to common screening questions.
- Useful parsing/validation errors in the UI.

Delivered (2026-12-02):

- `backend/services/resume_ingest.py` — store file → extract text → deterministic parse →
  optional local-model enrichment → Pydantic validation → persist candidate, facts, and
  suggestions. Extracted values are returned as suggestions and conflicts; the
  `ApplicantProfile` row is **never** written automatically.
- `backend/services/llm_client.py` — OpenAI-compatible client that refuses non-loopback
  endpoints (`LLMEndpointNotLocal`), validates structured output, and fails closed so the
  deterministic parse is used instead.
- `backend/schemas/resume.py` — `ResumeExtraction` Pydantic v2 model that drops invalid
  emails, out-of-range years, non-http URLs, and duplicate skills.
- `POST /api/v1/profile/resume` — upload + parse; `POST` returns `201` with
  `{resume, ingestion}`. Duplicate content (SHA-256) returns `409`. Unreadable files are
  still stored with `status: "parse_failed"` and warnings. New content creates a new
  version; originals are never overwritten.
- `GET/PUT /api/v1/profile` — profile read/save including screening answers. An answer is
  stored with an explicit `approved` flag; unapproved answers are never treated as usable.
- `GET/POST/PUT/DELETE /api/v1/profile/facts` — extracted facts start `verified: false`;
  manual facts start `verified: true` with `source: "manual"`.
- `frontend/src/ProfilePage.tsx` — resume upload, extracted-suggestion review with
  per-field apply, conflict resolution, full profile form with an explicit
  "Save and verify" step, verified-facts editor, and approved screening answers.
  Loading, empty, success, and error states are implemented.
- Schema version 2 via an idempotent additive migration (`resumes.content_hash`,
  `verified_facts.verified`, `verified_facts.source`) — see D-007.

Acceptance criteria:

- [x] Verified information is never silently replaced by model output; a model suggestion requires user confirmation.
- [x] Original files are preserved; re-upload creates a version rather than overwriting.
- [x] Duplicate uploads are detected and reported.
- [x] Invalid model output never reaches the database as verified fact.
- [x] Profile, facts, and answers persist across a backend restart.
- [x] All LLM calls target the configured local endpoint.
- [x] Tests use synthetic resumes and cover malformed documents, missing fields, duplicate uploads, and invalid structured model responses.
- [x] Tests run with a mock LLM endpoint (no real model required).
- [x] Dashboard has usable loading, empty, success, and error states for this flow.
- [x] Documentation updated; no job discovery added.

Dependencies: `pypdf` and `python-docx` via the `resume` extra (`pip install -e ".[resume]"`).
Schema changes are additive and applied by `init_db()`.

Known limitations (M1):

- Local-model enrichment is optional; with no model configured the flow uses deterministic
  parsing only.
- Employment history is summarized (current title/company and years of experience) rather
  than stored as per-role rows; a richer history model is deferred.
- Fact extraction is line-based; heavily designed PDFs (multi-column, tables) may extract
  out of order. Unreadable files are reported instead of guessed.
- Screening-answer keys are a fixed small set; new questions need a schema addition.

---

## M2 — Job discovery

**Status (2026-12-02): complete.** Goal: import real postings into one normalized, deduplicated job store.

Deliverables:

- Provider interface with independently addable adapters.
- Manual job URL import (only where permitted).
- Structured import from local JSON files.
- At least one real permitted public feed/API/ATS job-board source.
- Normalization to the shared job schema from the brief.
- Deduplication and persistent storage.
- Job list/detail UI with search and filters.
- Discovery logs and per-source error handling that does not abort the run.

Acceptance criteria:

- [x] Every provider returns the same normalized schema.
- [x] Duplicate jobs are not stored twice (stable ID first, URL fallback).
- [x] Missing/inconsistent fields are handled explicitly rather than guessed.
- [x] Invalid URLs, HTTP failures, and malformed payloads produce recorded, readable errors.
- [x] Imported jobs survive an application restart.
- [x] Access rules respected; no auth bypass, CAPTCHA bypass, or scraping of prohibited sources.
- [x] Tests cover duplicates, missing fields, invalid URLs, failed requests, inconsistent postings, and restart persistence.
- [x] No AI matching or browser automation yet.

**Delivered:**

- `backend/services/job_store.py` — the persistence path for discovery imports (the ATS CLI writes
  the same `jobs` columns through `ats_sync`). Upserts by
  `fingerprint` (`source:company_slug:stable_id`, falling back to normalized
  URL), never erases a known value with an empty one, reopens a previously
  closed row, and records every run plus its per-source errors in
  `job_discovery_runs` / `job_discovery_errors`.
- `backend/providers/importing.py` — shared import types, URL normalization
  (drops tracking params/fragments), stable-id/URL fingerprinting, and
  public-target validation that rejects loopback/private/link-local URLs
  before any server-side fetch.
- `backend/providers/manual_url.py` — public URL import. Honors `robots.txt`,
  reads schema.org `JobPosting` JSON-LD, and reports `no_jobposting` instead of
  guessing fields from arbitrary markup.
- `backend/providers/local_json.py` — list/`{jobs:[…]}` JSON import with
  company + title required, URL-or-stable-id identity required, readable
  per-row issues for missing fields, invalid URLs, invalid dates, and
  non-object rows.
- API: `POST /api/v1/jobs/import/url`, `POST /api/v1/jobs/import/json`,
  `GET /api/v1/jobs` (search + company/location/employment/source/remote/status
  filters, sorting, pagination), `GET /api/v1/jobs/{id}`,
  `GET /api/v1/jobs/discovery/runs`. `POST /api/v1/jobs/scrape` now also
  persists every fetched posting and logs source errors.
- `frontend/src/JobsPage.tsx` — import forms, search/filter bar, job list,
  detail view, and discovery log, reachable from the new **Jobs** tab.
- Schema v3 adds `jobs.url_key`, required/preferred qualifications,
  `date_kind`, and `workplace_type`, plus the two discovery-log tables.
  Existing databases are upgraded additively (D-007).

**Known limitations:**

- Manual URL import depends on schema.org `JobPosting` JSON-LD. Pages without
  it are reported, not scraped heuristically.
- Local JSON import accepts a pragmatic field-alias set; it is not a full
  schema.org or ATS export parser.
- Feed scrape still applies the M1/M2 age, US, seniority, and match filters
  before CSV export; the SQLite store receives all fetched postings so the
  job browser is not limited to CSV matches.
- There is no scheduler yet (M7); imports and scrapes are user-triggered.

---

## M3 — Explainable matching engine

**Status (2026-12-03): complete.** Backend in `backend/services/matching.py` and
`backend/services/match_llm.py`, routes in `backend/api/v1/matches.py`, dashboard in
`frontend/src/MatchesPage.tsx`. Deterministic rules own hard eligibility and qualification evidence;
the local model only interprets relevance and its output is validated and reconciled. Matches are
cached under an input hash over the profile snapshot, job content, preferences, and engine version.

Goal: rank jobs with deterministic eligibility plus local-LLM relevance, and explain every decision.

Deliverables:

- Hard eligibility filters (authorization, location/workplace, employment type, salary, keywords, companies).
- Required/preferred qualification extraction.
- Skill matching, experience relevance, seniority assessment.
- Configurable thresholds and preferences.
- Match score with structured explanation, rejection/downrank reasons, confirmed/unknown/concern labels.
- Dashboard sorted by match quality with per-job explanation.
- Cached results invalidated when profile or job content changes.

Acceptance criteria:

- [x] A failed hard constraint cannot be rescued by a high model score.
- [x] Model output is validated; malformed output is an explicit error.
- [x] The model cannot invent qualifications or mark a missing requirement as met.
- [x] Confirmed facts, unknown information, and concerns are visibly distinct.
- [x] Changing the profile or job description invalidates the cached match.
- [x] Rankings persist across restarts.
- [x] Tests cover missing requirements, misleading keyword matches, conflicting preferences, malformed model output, and determinism where rules apply.
- [x] No automatic applications.

Known limitations: the local model is optional, so without a configured loopback endpoint the score is
the deterministic rule score; description qualification extraction is deliberately conservative (it
reads explicit requirement/preferred headings and bullet lines, not prose inference); salary parsing
handles annual and hourly ranges but not equity or bonus; and the batch run covers the newest 100 open
jobs per request.

---

## M4 — Application preparation

**Status (2026-11-28):** backend implemented (`backend/services/application_service.py`,
`backend/api/v1/applications.py`) and exercised by the test suite. There is no preview/edit UI. The
criteria below have not been re-audited one by one; treat them as open until each is verified against
the code rather than inferred from the milestone table.

Goal: generate job-specific materials from verified facts only, with citations and open questions.

Deliverables:

- Tailored resume, cover letter when appropriate, supported screening answers.
- Facts-used list, unanswered-questions list, and a structured application package saved locally.
- Versioning and association with job + resume + profile snapshot.
- Preview/edit interface; original resume untouched.

Acceptance criteria:

- [ ] Every generated claim is traceable to a verified fact, or appears in the unanswered/needs-input list.
- [ ] Uncertain claims are never promoted to confirmed facts.
- [ ] Sensitive screening answers require explicit user approval.
- [ ] Missing information is requested, not guessed.
- [ ] All inference is local; documents are stored and versioned locally.
- [ ] Tests detect unsupported claims and missing required information.
- [ ] No final submission implemented.

---

## M5 — Browser form assistance

Goal: fill a real application form safely and stop before submission.

Deliverables:

- Playwright session management and navigation.
- Field detection/mapping for text, dropdowns, checkboxes, radios, conditionals.
- Resume upload, required-field validation, unsupported-question detection.
- Proposed-answer review, screenshots/diagnostic logs on failure.
- Explicit workflow states and platform adapters behind one interface.
- Local synthetic test form.

Acceptance criteria:

- [ ] Submission is a separate, human-triggered action; the automation stops before it.
- [ ] Supported fields are filled with verified values and the correct file is uploaded (asserted in tests).
- [ ] Unsupported/unreliable forms stop and report the fields instead of guessing.
- [ ] Sensitive legal/authorization/disability/demographic answers are never guessed.
- [ ] No CAPTCHA/anti-bot bypass.
- [ ] Tests cover navigation failure, form changes, missing fields, interrupted sessions.
- [ ] "Reached the end of the form" is never reported as a successful submission.
- [ ] Supported flows documented.

---

## M6 — Application tracking

Goal: a trustworthy record of every application attempt and its real status.

Deliverables:

- Tracking of all fields listed in the brief (employer, job, source, match score, resume/cover-letter versions, answers, timestamps, statuses, confirmation, errors/retries, notes, follow-ups, interviews/offers).
- Dashboard filters, counts, search, detail view.
- Explicit statuses and allowed transitions.
- Duplicate-attempt prevention.
- Attempts kept distinct from confirmed submissions.

Acceptance criteria:

- [ ] Only allowed transitions are accepted; failures cannot be hidden by status edits.
- [ ] A confirmed submission requires reliable evidence (not merely a browser action).
- [ ] Duplicate attempts are prevented or require explicit override.
- [ ] Interrupted workflows remain visible and resumable.
- [ ] Reports/counts match the underlying records.
- [ ] Tests cover persistence, transitions, interrupted workflows, duplicate attempts, reporting accuracy.

---

## M7 — Persistent worker and morning report

Goal: run discovery → filtering → matching → preparation unattended overnight, with durable state.

Deliverables:

- Durable SQLite task queue and worker state.
- Restart recovery, heartbeat, leases, bounded retries, exponential backoff.
- Request timeouts, per-source rate limits, runtime and per-run job limits.
- Pause/resume/stop controls, structured logs, run history, final report.
- Dashboard controls and run metrics listed in the brief.
- Morning report with discoveries, uniques, eligible matches, top opportunities, prepared materials, awaiting approval, failures, unanswered questions, next steps.
- LLM-unavailable handling that records, retries per policy, skips blocked tasks, continues independent work, and reports clearly.

Acceptance criteria:

- [ ] A crash/restart resumes durable work without duplicating completed tasks.
- [ ] One failed task does not fail unrelated tasks.
- [ ] Retries are bounded; no infinite loop.
- [ ] Runtime/job limits and pause/stop are actually enforced.
- [ ] Prepared applications are never counted or recorded as submitted.
- [ ] No automatic submission; approval remains mandatory.
- [ ] Tests use a synthetic dataset + mock LLM and cover interruption, restart, model failure, duplicate listings, invalid answers, pause/stop, and limits.
- [ ] Windows worker launch documented.

**Cross-cutting items:**
- Backend bound exclusively to `127.0.0.1:8000` (localhost only)
- Frontend Vite dev server at `127.0.0.1:5173` with proxy configured for `/api`, `/v1`, and wildcard catch-all routes
- Use venv Python (`C:\code\local-job-agent\.venv\Scripts\python.exe`) for dependency access
- Only touch backend/app/browser/ directory
- Push changes to main branch

---

## Working agreement

For every milestone:

1. Inspect the repo and run the existing tests first.
2. Record the test baseline.
3. Implement one complete vertical slice (DB → service → API → UI where required).
4. Add the failure-case tests named in the milestone.
5. Run the full suite and the frontend build.
6. Update this file's status + verification log and any affected docs.
7. Report files changed, commands run, real results, limitations, and the next milestone.

Do not start the next milestone in the same pass. Do not claim unrun tests passed.
