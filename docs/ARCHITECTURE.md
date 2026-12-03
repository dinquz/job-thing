# Architecture

Status: Milestone 0 implemented. Everything marked **planned** does not exist yet.

## Runtime topology

```text
┌──────────────────────────────┐        ┌──────────────────────────────────┐
│ Browser                      │        │ Local machine only               │
│ http://127.0.0.1:5173        │        │                                  │
│  React + Vite (TypeScript)   │        │  FastAPI  http://127.0.0.1:8000  │
│                              │ /api/* │    ├── /api/v1/*                 │
│  fetch('/api/v1/...')  ──────┼───────▶│    ├── services/                 │
└──────────────────────────────┘ proxy  │    ├── providers/                │
                                        │    ├── SQLAlchemy 2.0            │
                                        │    │      └── SQLite data/job_app.db
                                        │    └── LLM client (planned)      │
                                        │             │                    │
                                        │             ▼                    │
                                        │  Local OpenAI-compatible server  │
                                        │  http://127.0.0.1:1234/v1        │
                                        └──────────────────────────────────┘
```

- The frontend dev server proxies `/api` to the backend, so the browser only talks to one origin.
- The backend binds to `127.0.0.1` by default. Do not change this default.
- Candidate data, resumes, generated documents, and application history never leave the machine.
- The only planned external connections are read-only job discovery requests to public feeds/ATS endpoints. Document each one before adding it.

## Component map

The brief requires 14 components. Their homes:

| # | Component | Location | Milestone | Status |
|---|-----------|----------|-----------|--------|
| 1 | Candidate Profile Service | `backend/services/profile_service.py`, `backend/services/resume_ingest.py` | M1 | implemented |
| 2 | Resume Parsing Service | `backend/services/resume_parser.py`, `backend/services/resume_ingest.py` | M1 | implemented |
| 3 | Job Source Connectors | `backend/providers/` | M2 | implemented (feeds, ATS, manual URL, local JSON) |
| 4 | Job Normalization and Deduplication | `backend/services/job_store.py` | M2 | implemented |
| 5 | Job Matching Engine | `backend/services/matching.py`, `backend/services/match_llm.py` | M3 | implemented |
| 6 | LLM Client | `backend/services/llm_client.py` | M1 | implemented (loopback only, optional) |
| 7 | Resume and Cover Letter Generator | `backend/services/documents.py` | M4 | planned |
| 8 | Screening Question Answer Generator | `backend/services/screening.py` | M4 | planned |
| 9 | Application Workflow Manager | `backend/services/applications.py` | M5/M6 | planned |
| 10 | Browser Automation Adapters | `backend/browser/` | M5 | planned |
| 11 | Application Tracking Service | `backend/services/tracking.py` | M6 | planned |
| 12 | Scheduler and Background Worker | `backend/worker/` | M7 | planned |
| 13 | Local Dashboard | `frontend/src/` | all | Overview, Profile, Jobs, Matches |
| 14 | Audit Logging and Error Recovery | `backend/services/audit.py` | all | planned |

Implemented today:

- `backend/main.py` — app factory, lifespan, CORS, router mounting.
- `backend/config/settings.py` — `LJA_*` settings, data/database path resolution.
- `backend/database/` — declarative base, `schema_version`/`app_state` tables, engine/session factory, `init_db()`.
- `backend/api/` — DB dependency, health/meta, profile upload and facts (M1), job scrape/import/list/detail/logs (M2), matches/preferences (M3), applications.
- `backend/services/matching.py` — deterministic eligibility/qualification rules, score, cache hash, persistence, ranking (M3).
- `backend/services/match_llm.py` — validated local-model relevance assessment used only after the deterministic rules pass (M3).
- `frontend/` — React dashboard: Overview (health), Profile (M1), Jobs (M2), and Matches (M3) pages.
- `tests/` — smoke, M1 ingestion/profile, scraper, M2 job-discovery, and M3 matching tests with isolated temporary SQLite databases.

## Planned module layout

Add files as milestones need them; do not create empty stubs for everything up front.

```text
backend/
  api/v1/
    health.py          implemented
    profile.py         implemented: M1 profile, resume upload/versioning, verified facts, answers
    milestone_1.py     implemented: M1 candidate/resume/stat endpoints (compatibility)
    jobs.py            implemented: M2 import, list, detail, filters, discovery logs
    matches.py         implemented: M3 preferences, run, per-job compute, ranked list
    documents.py       M4: generate, preview, edit, approve
    applications.py    M5/M6: workflow, review queue, status transitions
    worker.py          M7: start/pause/resume/stop, status, run history
  services/
    llm_client.py      implemented: loopback-only OpenAI-compatible client, validated output
    resume_parser.py   implemented: PDF/DOCX/text extraction and normalization
    resume_ingest.py   implemented: parse → suggest → persist, duplicate detection
    profile_service.py implemented: profile/facts persistence, no silent overwrite
    job_store.py       implemented: normalized upsert, dedupe, filters, discovery runs
    matching.py        implemented: deterministic filters/evidence + validated LLM relevance
    match_llm.py       implemented: strict local-model match-assessment schema
    documents.py       resume/cover-letter generation with fact citation
    screening.py       approved answers only; explicit unknowns
    applications.py    state machine and duplicate prevention
    tracking.py        timeline, stats, follow-ups
    audit.py           structured activity/error log
  providers/
    job_sources.py     implemented: normalized JobPosting + public feeds
    importing.py       implemented: import interface, URL normalization, fingerprints
    manual_url.py      implemented: single posting by URL (respects robots.txt)
    local_json.py      implemented: local structured listings
    ats/               implemented: one module per permitted ATS source
  browser/
    base.py            adapter interface (inspect, map, fill, validate, screenshot)
    local_form.py      M5: local synthetic test form
  worker/
    queue.py           durable task queue with leases/attempts/backoff
    runner.py          run loop, heartbeat, limits, pause/stop
    report.py          morning report generation
  schemas/             Pydantic request/response/LLM-output models
```

## Data model plan

Current tables (schema version 4):

- `schema_version` — one row, schema version integer.
- `app_state` — key/value durable state used by tests and small flags.
- `candidates` — current candidate snapshot (contact, role, experience, education).
- `resumes` — uploaded files with path, size, MIME type, and `content_hash` (SHA-256).
- `verified_facts` — extracted/manual facts with `verified` and `source`.
- `screening_answers` — stored answers with an explicit `approved` flag.
- `applicant_profile` — the user-edited profile that drives form filling.
- `jobs` — normalized postings keyed by `fingerprint` (stable source id first,
  normalized `url_key` fallback), with open/closed tracking and source metadata.
- `job_discovery_runs` / `job_discovery_errors` — one row per import/scrape and
  its readable per-source failures, so an empty job list is explainable.
- `match_preferences` — singleton (id 1) thresholds and hard filters: minimum score, remote/workplace,
  locations, employment types, required/excluded keywords, included/excluded companies, minimum salary,
  seniority ceiling.
- `job_matches` — one row per job (unique `job_id`), with status/eligibility/recommended flags, rule and
  model scores, structured reasons, confirmed/missing/unknown qualifications, concerns, relevant
  experience, seniority, model metadata, `input_hash`, and `engine_version`. The input hash covers the
  profile snapshot, job content, preferences, and engine version, so any change invalidates the cache.
- `application_attempts`, `resume_parsing_status` — earlier groundwork.

Schema changes are additive: `init_db()` applies idempotent `ALTER TABLE` steps for older databases
(see D-007) and then updates the version row.

Planned tables (final names may be refined per milestone; document changes):

| Milestone | Tables |
|-----------|--------|
| M2 | **delivered:** `jobs` (+ `url_key`, qualifications, date/workplace fields), `job_discovery_runs`, `job_discovery_errors` |
| M3 | **delivered:** `match_preferences`, `job_matches` (scores, explanations, filter failures, cache keys) |
| M4 | `generated_documents`, `application_packages`, `package_answers`, `package_unknowns` |
| M5 | `application_attempts`, `form_field_mappings`, `browser_diagnostics` |
| M6 | `application_status_events`, `follow_ups` |
| M7 | `worker_tasks`, `worker_runs`, `worker_events`, `worker_reports` |

Rules:

- Verified candidate facts are stored separately from generated content. Generated text must reference fact IDs.
- Never delete or overwrite the original resume. New uploads create new versions.
- Job deduplication uses stable source IDs first, then normalized URLs, then identifying field tuples.
- Match results store the profile/job content hash used to compute them; invalidate on change.
- Application status changes go through explicit allowed transitions and are recorded as events.
- Store timestamps as timezone-aware UTC.

## API conventions

- All application routes live under `/api/v1`.
- Request/response bodies use Pydantic v2 schemas from `backend/schemas/`.
- Route handlers stay thin: validate input, call a service, map the result.
- Use `422` for validation, `404` for unknown records, `409` for conflicts/duplicate state transitions, `502` for upstream fetch/LLM failures.
- Errors include a human-readable `detail`. Do not leak secrets, cookies, tokens, or full document contents.
- The health endpoint never calls the LLM; it reports configuration only.

## LLM client rules (from M1 onward)

- OpenAI-compatible chat completions over HTTP to `LJA_LLM_BASE_URL`.
- The base URL must resolve to a loopback host (`127.0.0.1`, `localhost`, `::1`); anything else
  raises `LLMEndpointNotLocal` before a request is made.
- Use `httpx`; no vendor SDK.
- Pydantic-validate every structured response. A schema failure is a normal, reported error; the
  deterministic parser is used and the UI shows a warning, never a fabricated fact.
- Timeouts, one bounded retry policy, and clear diagnostics when the server is down or the model is not loaded.
- Never log prompts containing candidate data by default.
- Prefer deterministic logic for hard constraints, deduplication, thresholds, and anything that must be reproducible.
- Cache LLM results keyed by model + prompt version + input hash.

## Worker design notes (M7)

- SQLite-backed task table with states such as `queued`, `leased`, `running`, `succeeded`, `failed`, `dead_letter`, `paused`.
- Lease expiry + heartbeat allows recovery after a crash. Claim tasks in a transaction.
- Bounded attempts per task with exponential backoff and a visible next-attempt time.
- Per-source rate limits and global runtime/job-count limits.
- Pause/stop sets a durable flag checked between tasks; in-flight steps must have timeouts.
- One failed task never aborts the run. Record, continue, and summarize.
- The worker may prepare and queue applications; it must never submit them.

## Safety boundaries

These are enforced in code, not just documentation:

1. Bind to loopback; reject non-local defaults.
2. No external candidate data. The LLM base URL must be local unless the user explicitly changes it (and docs warn).
3. No fabrication: generated content must be traceable to verified facts; unknown information is surfaced as a question.
4. No automatic submission. Filling and submitting are separate actions behind an explicit review screen.
5. No CAPTCHA, login, access-control, or anti-bot circumvention. Stop and report instead.
6. Sensitive screening answers (authorization, sponsorship, criminal history, disability, demographics, legal declarations) come only from user-approved stored answers.
7. Never log secrets. `.env`, cookies, tokens, and uploads stay out of git.
8. Honest status reporting: a prepared application is not a submitted application.

## Testing strategy

- `pytest` with `TestClient` and a temp SQLite file per test (see `tests/conftest.py`).
- Synthetic resumes, jobs, and candidate data only.
- A mock OpenAI-compatible server for LLM tests; test malformed/partial outputs.
- Persistence tests reopen the database instead of relying on the same session.
- Frontend: `npm run build` must pass for UI changes; add component tests when interactive flows appear.
- Browser automation (M5): local synthetic form, assertions on actual field values and uploaded filename.
- Never point tests at `data/job_app.db`.

## Non-goals for the first version

- Unattended application submission.
- Multi-user accounts or remote access.
- Scraping authenticated job boards.
- Automated CAPTCHA solving.
- Cloud LLM fallback.

## ATS ingestion (`jobpuller`)

Added alongside the existing scraper; the original `job_sources.py` flow is
unchanged.

- `backend/providers/ats/` - one module per ATS, registered in `PROVIDERS`
  keyed by ATS name. Tier 1: greenhouse, lever, ashby, smartrecruiters,
  workable, workday, recruitee, bamboohr, breezy, teamtailor, personio,
  oracle_orc. Tier 2: jazzhr, icims, jobvite, pinpoint, rippling, paylocity,
  adp, successfactors, plus generic `jsonld` and `rss` fallbacks.
- `backend/providers/ats/http.py` - shared polite client: 20s timeout, three
  retries, `Retry-After` support, 1 req/sec/host pacing, and a 6-hour raw
  response cache (`LJA_ATS_CACHE_TTL_HOURS`; `--no-cache` bypasses it).
- `backend/providers/ats/discovery.py` - URL/host matching, bounded HTML
  scanning, and robots.txt checks. Discovery reports `not_found` instead of
  inventing an endpoint.
- `backend/database/models.py` - normalized `jobs` table keyed by
  `fingerprint = sha1("{ats}:{company_slug}:{ats_job_id}")`, with
  `is_open`/`first_seen_at`/`last_seen_at`/`closed_at` for honest diffs.
- `backend/services/ats_sync.py` - per-company fetch isolation, upsert, stale
  marking, JSONL output, and `RUN_REPORT.md` rendering.
- `backend/cli.py` + `scripts/jobpuller.py` - `sync --all|--company`,
  `discover <url>`, `report`. Also exposed as the `jobpuller` console script.
- `companies.yaml` / `filters.yaml` - watched boards and title filters.
- `out/` - per-run `new.jsonl`, `closed.jsonl`, `jobs-{date}.jsonl` (gitignored).
