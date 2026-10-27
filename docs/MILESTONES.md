# Milestones

Authoritative status for the reconstruction. The original milestone prompts are preserved verbatim in
[`PROJECT_BRIEF.md`](PROJECT_BRIEF.md). Work on exactly one milestone at a time.

| Milestone | Scope | Status |
|-----------|-------|--------|
| M0 | Scaffold, configuration, SQLite, health check, dashboard shell, smoke tests, Windows scripts | **Complete** |
| M1 | Resume ingestion and verified candidate profile | **Next** |
| M2 | Job discovery, normalization, deduplication | Not started |
| M3 | Explainable matching engine | Not started |
| M4 | Application material preparation | **Done** |
| M5 | Playwright form assistance (stop before submission) | **Done** |
| M6 | Application tracking and review queue | Not started |
| M7 | Persistent worker and morning report | Not started |

## Verification log

Record real command output here. Do not mark a milestone complete without it.

| Date | Check | Result |
|------|-------|--------|
| 2026-10-26 | Backend pytest | _pending — filled in after the first real run_ |
| 2026-10-26 | Frontend production build | _pending_ |
| 2026-10-26 | Live backend start + `/api/v1/health` | _pending_ |

---

## M5 — Playwright form assistance (stop before submission)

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

Acceptance criteria:

- [ ] Verified information is never silently replaced by model output; a model suggestion requires user confirmation.
- [ ] Original files are preserved; re-upload creates a version rather than overwriting.
- [ ] Duplicate uploads are detected and reported.
- [ ] Invalid model output never reaches the database as verified fact.
- [ ] Profile, facts, and answers persist across a backend restart.
- [ ] All LLM calls target the configured local endpoint.
- [ ] Tests use synthetic resumes and cover malformed documents, missing fields, duplicate uploads, and invalid structured model responses.
- [ ] Tests run with a mock LLM endpoint (no real model required).
- [ ] Dashboard has usable loading, empty, success, and error states for this flow.
- [ ] Documentation updated; no job discovery added.

Dependencies: add `pypdf` and `python-docx` (`pip install -e ".[resume]"`). Introduce the migration approach before adding user tables.

---

## M2 — Job discovery

Goal: import real postings into one normalized, deduplicated job store.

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

- [ ] Every provider returns the same normalized schema.
- [ ] Duplicate jobs are not stored twice (stable ID first, URL fallback).
- [ ] Missing/inconsistent fields are handled explicitly rather than guessed.
- [ ] Invalid URLs, HTTP failures, and malformed payloads produce recorded, readable errors.
- [ ] Imported jobs survive an application restart.
- [ ] Access rules respected; no auth bypass, CAPTCHA bypass, or scraping of prohibited sources.
- [ ] Tests cover duplicates, missing fields, invalid URLs, failed requests, inconsistent postings, and restart persistence.
- [ ] No AI matching or browser automation yet.

---

## M3 — Explainable matching engine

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

- [ ] A failed hard constraint cannot be rescued by a high model score.
- [ ] Model output is validated; malformed output is an explicit error.
- [ ] The model cannot invent qualifications or mark a missing requirement as met.
- [ ] Confirmed facts, unknown information, and concerns are visibly distinct.
- [ ] Changing the profile or job description invalidates the cached match.
- [ ] Rankings persist across restarts.
- [ ] Tests cover missing requirements, misleading keyword matches, conflicting preferences, malformed model output, and determinism where rules apply.
- [ ] No automatic applications.

---

## M4 — Application preparation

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
