# AGENTS.md — Start here

You are working in the root of this repository (clone it anywhere; the docs use the repo root, not a fixed path), a local-first AI job search and application management system.

This repository was reconstructed from a lost chat session. The previous session produced a lot of code in chat but **never wrote it to disk** (its only write attempt failed). Do not assume any code in `docs/ORIGINAL_SESSION.md` exists or works. Treat it as an untrusted design reference only.

## Read order

1. This file.
2. `docs/MILESTONES.md` — current status and the next milestone.
3. `docs/PROJECT_BRIEF.md` — the original requirements (verbatim, authoritative).
4. `docs/ARCHITECTURE.md` — component boundaries and invariants.
5. `docs/DECISIONS.md` — decisions already made.
6. `docs/ORIGINAL_SESSION.md` — optional; untrusted, never-executed chat output.

There is no `docs/NEXT_TASK.md`; `docs/MILESTONES.md` is the source of truth for what is next.

## Current state

Last verified 2026-12-03: `python -m pytest` → **348 passed, 2 skipped**
(the skips are Playwright tests; the optional `browser` extra is not installed). `npm run build`
in `frontend/` passes.

- **M0** — complete: app factory, settings, SQLite init, health endpoint, dashboard shell, smoke tests, scripts.
- **M1** — complete: resume upload/parsing (PDF/DOCX/TXT/MD), duplicate detection, editable facts,
  approved screening answers, restart persistence, and a dashboard Profile page. Logic lives in
  `backend/services/resume_ingest.py`, `resume_parser.py`, `llm_client.py`, `profile_service.py`;
  routes in `backend/api/v1/profile.py` and `milestone_1.py`; UI in `frontend/src/ProfilePage.tsx`.
  Extracted values are suggestions and are never written to the profile automatically.
- **M2** — complete: `backend/providers/job_sources.py` (feeds), `backend/providers/ats/` (ATS adapters),
  `backend/providers/importing.py`, `backend/providers/manual_url.py`, `backend/providers/local_json.py`,
  and `backend/services/job_store.py` (normalized upsert, dedupe, filters, discovery logs). Routes:
  `POST /api/v1/jobs/scrape`, `POST /api/v1/jobs/import/url`, `POST /api/v1/jobs/import/json`,
  `GET /api/v1/jobs`, `GET /api/v1/jobs/{id}`, `GET /api/v1/jobs/discovery/runs`. UI in
  `frontend/src/JobsPage.tsx`. Jobs persist in SQLite; the CSV export remains for the feed scrape.
- **M3** — complete: `backend/services/matching.py` (deterministic eligibility filters, qualification
  evidence, skill/seniority scoring, cache invalidation, persistence) and `backend/services/match_llm.py`
  (validated local-model relevance). Routes in `backend/api/v1/matches.py`; UI in
  `frontend/src/MatchesPage.tsx`. Hard rules own eligibility; the model cannot rescue a failed
  constraint or invent evidence. Matches persist in `job_matches`; preferences in `match_preferences`.
- **M4** — backend only: `backend/services/application_service.py` generates materials from verified facts.
  No preview/edit UI.
- **M5** — backend only: Playwright session, form analysis, and fill-without-submit live in
  `backend/app/browser/`. No review UI. Tests skip without the `browser` extra.
- **M6 / M7** — not started. No worker, queue, scheduler, or morning report.

Do not describe M4/M5 as fully done while their UI is missing, and do not claim M6/M7 exist.

Update `docs/MILESTONES.md` when a milestone is actually complete and verified.

## Commands (Windows PowerShell)

```powershell
# One-time setup
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1

# Backend only
powershell -ExecutionPolicy Bypass -File .\scripts\dev-backend.ps1

# Frontend only
powershell -ExecutionPolicy Bypass -File .\scripts\dev-frontend.ps1

# Both in separate windows
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1

# Backend tests
powershell -ExecutionPolicy Bypass -File .\scripts\test.ps1

# Frontend production build
Push-Location frontend; cmd /c npm run build; Pop-Location
```

Manual equivalents:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
cmd /c "cd frontend && npm run dev"
.\.venv\Scripts\python.exe -m pytest
```

The backend is at `http://127.0.0.1:8000`, docs at `/docs`, and the frontend at `http://127.0.0.1:5173`.

> `npm.ps1` is blocked by the machine's execution policy. Use `cmd /c npm ...` or the provided scripts.

## Repository map

```text
backend/main.py                 FastAPI app factory; lifespan creates SQLite schema
backend/config/settings.py      Pydantic settings, LJA_* environment variables
backend/database/base.py        SQLAlchemy DeclarativeBase
backend/database/models.py      ORM models: schema_version, app_state, candidates, resumes,
                                verified_facts, screening_answers, applicant_profile, jobs,
                                job_discovery_runs, job_discovery_errors,
                                match_preferences, job_matches,
                                application_attempts, resume_parsing_status
backend/database/session.py     Engine/session creation and init_db()
backend/api/deps.py             FastAPI dependencies (DB session)
backend/api/v1/health.py        /api/v1/health and /api/v1/meta
backend/api/v1/profile.py       Candidate profile, resumes, screening answers (M1)
backend/api/v1/milestone_1.py   Resume upload/profile response schemas (M1)
backend/api/v1/jobs.py          M2 import/list/detail/logs + scrape/export routes
backend/api/v1/matches.py       M3 preferences, run, per-job compute, ranked list
backend/api/v1/applications.py  Application attempt endpoints (M4/M6 groundwork)
backend/api/v1/router.py        v1 router aggregation
backend/cli.py                  `jobpuller sync|discover|report` ATS ingestion CLI
backend/schemas/                Pydantic API schemas (add per milestone)
backend/services/               profile_service, resume_parser, resume_ingest, llm_client,
                                job_scraper, job_store, matching, match_llm, search_policy, geo,
                                application_service, ats_sync, form_mapping, browser_autofill
backend/providers/job_sources.py  Normalized JobPosting + public job feeds
backend/providers/importing.py  Import interface, URL normalization, fingerprinting
backend/providers/manual_url.py   Manual public-URL import (robots.txt + JSON-LD)
backend/providers/local_json.py   Local structured JSON import
backend/providers/ats/          Per-ATS adapters (greenhouse, lever, ashby, workday, ...)
backend/app/browser/            Playwright form assistance (M5); never submits
frontend/src/                   React dashboard: Overview (health) + Profile (M1) + Jobs (M2) + Matches (M3)
tests/                          Backend tests with isolated temp DBs
docs/                           Brief, architecture, milestones, decisions, recovered session
scripts/                        Windows setup/run/test helpers, scrape/apply CLIs
data/                           Local runtime DB/uploads/exports (gitignored)
```

## Non-negotiable safety invariants

Every change must preserve these:

1. **Local-first.** Bind to `127.0.0.1` by default. Do not add public-network defaults.
2. **No external candidate data.** Never send resumes or candidate data to a cloud LLM or external service. The LLM client must point at the configured local endpoint.
3. **No fabrication.** Never invent employment history, education, certifications, metrics, or skills. Distinguish verified facts, generated text, unknown information, and concerns.
4. **Human approval before submission.** Filling a form and submitting it are separate actions. No automatic submission in the first version.
5. **No circumvention.** Do not bypass CAPTCHAs, authentication, access controls, rate limits, or anti-bot protections.
6. **Sensitive questions.** Never guess legal declarations, work authorization, sponsorship, criminal history, disability, demographic, or similar answers. Require user-approved answers.
7. **No secret leakage.** Never log passwords, cookies, tokens, API keys, or full candidate documents. Keep `.env` out of git.
8. **Honest reporting.** Do not claim tests passed unless you ran them. Do not claim an application was submitted without reliable evidence.

## Milestone workflow

Work one milestone at a time. Do not implement multiple milestones in one pass.

For each milestone:

1. Inspect the repository and run the existing tests first.
2. Read the milestone text in `docs/PROJECT_BRIEF.md` and the corresponding section in `docs/MILESTONES.md`.
3. Write down the intended vertical slice and data model changes before coding.
4. Implement the smallest complete vertical slice (backend + API + UI where the milestone requires it).
5. Add tests, including failure cases named in the milestone.
6. Run the full test suite and the frontend build.
7. Update `docs/MILESTONES.md`, `docs/ARCHITECTURE.md` if boundaries changed, and `README.md` if commands changed.
8. Report: files changed, commands run, actual test output, known limitations, next milestone.

Never overwrite a working component without reading it first. If a migration is needed, add one; do not delete user data.

## Testing rules

- Backend tests use `pytest` and an isolated temporary SQLite database.
- Never point tests at `data/job_app.db`.
- Use synthetic candidates, resumes, jobs, and a mock LLM endpoint.
- Test persistence across restart/reopen where the milestone requires it.
- Test malformed input, failed HTTP requests, duplicate records, and model-output validation failures.
- Run `pytest` from the repo root with the project venv.
- Run the frontend build for UI changes.

## Code conventions

- Python 3.11+ syntax; type hints on public functions.
- Pydantic v2 models for API and LLM structured output.
- SQLAlchemy 2.0 typed mappings.
- Keep FastAPI route handlers thin; put logic in `backend/services/`.
- Keep job source and platform integrations behind interfaces in `backend/providers/`.
- No business logic in React components beyond presentation and simple local state.
- Prefer explicit errors over silent fallbacks.
- Do not add dependencies unless the current milestone needs them.

## Data and configuration

- Settings use the `LJA_` environment prefix and an optional `.env`.
- Database defaults to `<repo>/data/job_app.db`.
- Override with `LJA_DATABASE_URL` or `LJA_DATA_DIR`.
- Uploads go under `data/uploads/`; generated documents under `data/generated/`.
- Never commit the database, uploads, generated documents, or `.env`.

## Definition of done for a milestone

A milestone is done only when:

- The acceptance criteria in `docs/MILESTONES.md` are met.
- The feature is reachable through the API and/or dashboard (not just dead code).
- Tests cover the happy path and the milestone's named failure cases.
- `pytest` passes locally.
- The frontend builds if the UI changed.
- Documentation and status are updated.
- Known limitations are stated explicitly.
