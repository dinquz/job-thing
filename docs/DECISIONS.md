# Decisions

Short records of choices that constrain later work. Add a new entry when you change one; do not silently diverge.

## D-001 — Repository location and name

Project lives at `C:\code\local-job-agent`. The lost session started in `C:\Windows\System32` and never wrote files. `C:\code` is the user's projects directory. Keep the name from the original plan.

## D-002 — `AGENTS.md` is the agent entry point

`AGENTS.md` is the single "start here" file: read order, current state, commands, invariants, workflow. It must stay short enough to be useful and current enough to be trusted. Status details live in `docs/MILESTONES.md`.

## D-003 — Preserve the original brief and session as docs

`docs/PROJECT_BRIEF.md` contains the brief and all seven milestone prompts verbatim. `docs/ORIGINAL_SESSION.md` is the recovered transcript and is explicitly untrusted: its code was never written to disk or executed. Never copy code from the transcript without adapting and testing it.

## D-004 — Configuration uses the `LJA_` prefix

All environment variables use `LJA_` (for example `LJA_LLM_BASE_URL`) via pydantic-settings, with an optional repo-root `.env`. `.env` is gitignored; `.env.example` is committed.

## D-005 — SQLite lives under `<repo>/data`

Default database: `data/job_app.db`. Uploads: `data/uploads/`. Generated documents: `data/generated/`. Override with `LJA_DATABASE_URL` or `LJA_DATA_DIR`. All runtime data is gitignored. Tests always use a temp directory.

## D-006 — SQLAlchemy 2.0 typed mappings, synchronous

Use SQLAlchemy 2.0 `Mapped[...]`/`mapped_column` with the synchronous session API. The workload is local and small; async DB access adds complexity without benefit. FastAPI route handlers may stay `def` and run in the threadpool.

## D-007 — Schema creation and migrations

M0 uses `Base.metadata.create_all()` plus a `schema_version` row. Policy:

- Additive table/column changes may use `create_all` during early milestones.
- Destructive or data-transforming changes require an explicit, idempotent migration function (or Alembic if schema complexity justifies the dependency), a schema version bump, and a test.
- Never delete user data to "fix" a schema mismatch.
- Do not adopt Alembic preemptively; add it when the first non-additive change appears.

## D-008 — App factory + lifespan for testability

`create_app(settings)` accepts explicit settings and owns engine/session creation in its lifespan. Tests pass a temp SQLite path. Avoid module-level database state in new code.

## D-009 — React + TypeScript + Vite, no UI framework yet

Keep the dependency surface small. Plain CSS in `frontend/src/styles.css`. Add a component library only if a milestone's UI complexity genuinely requires it, and document why. TypeScript is strict; `npm run build` must pass.

## D-010 — Vite proxy instead of permissive CORS

The dev server proxies `/api` to `127.0.0.1:8000`. Backend CORS allows only `LJA_FRONTEND_ORIGIN`. Do not replace this with `allow_origins=["*"]`.

## D-011 — Loopback-only defaults

`LJA_HOST` defaults to `127.0.0.1`; the dev scripts bind to `127.0.0.1`. Do not add a public bind option without an explicit security review and a warning in the UI/docs.

## D-012 — Local OpenAI-compatible LLM over plain HTTP

Use `httpx` against `LJA_LLM_BASE_URL` (default `http://127.0.0.1:1234/v1`). No vendor SDK, no cloud fallback. The model identifier is configurable and may be empty; the UI must show "not configured" rather than pretending a model exists. Detect connection failures and report actionable diagnostics (server down, model not loaded, timeout, invalid JSON).

## D-013 — Validate every structured model output

LLM responses that feed later steps must parse into Pydantic models. Invalid/partial output is an explicit, reported failure. Deterministic logic handles hard constraints and anything that must be reproducible. Cache results by model + prompt version + input hash.

## D-014 — Verified facts are separate from generated content

Store candidate facts with provenance and a verified flag. Generated resumes/letters/answers reference fact IDs. Nothing model-generated becomes verified without user confirmation. Missing information becomes a question, never a guess.

## D-015 — Human approval before submission; no auto-submit

Filling a form and submitting it are separate actions. The first version never submits automatically. A review screen shows employer, title, destination URL, resume, answers, and materials. Status is `submitted` only with reliable evidence; otherwise `pending verification`/`failed`.

## D-016 — No circumvention, no sensitive guessing

No CAPTCHA, authentication, access-control, or anti-bot bypass. Sensitive screening answers (work authorization, sponsorship, criminal history, disability, demographics, legal declarations) come only from explicit user-approved answers. If a form is not understood reliably, stop and report.

## D-017 — Tests never touch real data

`tests/conftest.py` creates a temp SQLite database per test. Never point pytest at `data/job_app.db`. Use synthetic resumes/jobs and a mock LLM endpoint. Persistence requirements are tested by reopening the database/application.

## D-018 — Windows scripts invoke npm through `cmd`

This machine blocks `npm.ps1` via execution policy. Scripts use `cmd /c npm ...` and are invoked with `powershell -ExecutionPolicy Bypass -File ...`. Keep that pattern in docs.

## D-019 — Local JSON is the first deterministic job source

For M2, start with local JSON import and manual URL import before a live source. This makes normalization/deduplication testable without network flakiness. Add one real permitted public source after the pipeline works.

## D-020 — Audit log stays local and structured

Activity/error records live in SQLite (and optionally rotating local files), with timestamps, component, severity, task/run ID, and a safe message. Never log secrets, cookies, tokens, full resumes, or raw prompts containing candidate data.

## D-021 — Defer optional dependencies

Core install is FastAPI/SQLAlchemy/Pydantic/httpx. Resume parsing extras (`pypdf`, `python-docx`) are installed at M1; Playwright at M5. Do not add a dependency before the milestone that needs it.

## D-022 — Resume extraction suggests; the user applies

M1 ingestion (2026-12-02): the uploaded bytes are always stored under `data/uploads/` and identified by
SHA-256 `content_hash`; an exact duplicate is rejected with `409` instead of being stored twice. Text
extraction and parsing run deterministically; a configured loopback model may fill gaps, but its output is
Pydantic-validated and never overrides a deterministic value. Parsed fields are returned as suggestions
(and differences as conflicts); the `applicant_profile` row is written only by an explicit `PUT
/api/v1/profile`. Extracted facts start `verified = false` with `source = resume_text`; manual facts are
`verified = true` with `source = manual`. Unreadable files are stored with `status = parse_failed` and
warnings rather than producing invented data. Schema v2 is reached through idempotent additive `ALTER
TABLE` steps in `init_db()` (D-007), so existing databases are upgraded in place.

## D-023 — One job store, stable identity first, URL fallback second

M2 discovery (2026-12-02): the discovery imports (public feed scrape, manual URL, local JSON) write
through `backend/services/job_store.py` into the single `jobs` table; the existing ATS CLI keeps its own
`ats_sync` path but writes the same normalized columns. Identity is
`fingerprint = sha1("{source}:{company_slug}:{stable_job_id}")` when the source exposes a stable id;
otherwise it falls back to `sha1("url:{normalized_url}")`, where normalization lowercases the host,
drops fragments and tracking parameters (`utm_*`, `gclid`, `fbclid`, `ref`, …), and sorts the query.
Updates never replace a known value with an empty one, and a row seen again after closure is reopened
rather than duplicated. Schema v3 adds `jobs.url_key`, required/preferred qualifications,
`date_kind`, and `workplace_type`, plus `job_discovery_runs` / `job_discovery_errors`, all through
idempotent additive `ALTER TABLE` steps (D-007).

## D-024 — Imports are public-only and failures are data

M2 discovery (2026-12-02): manual URL import validates the target before any server-side request,
rejecting non-HTTP(S), credential-bearing, loopback, private, link-local, reserved, and multicast
addresses (SSRF guard), and honors `robots.txt`. It imports only schema.org `JobPosting` JSON-LD;
pages without structured data are reported as `no_jobposting` instead of being scraped heuristically.
Local JSON import requires company + title and a URL or stable id, reports per-row issues
(`missing_fields`, `invalid_url`, `invalid_date`, `invalid_row`, `invalid_shape`, `invalid_json`), and
stores valid rows even when siblings fail. Every run is written with counts and readable errors, so a
partial or empty result is explainable and one failing source never aborts the batch. No auth,
CAPTCHA, rate-limit, or anti-bot circumvention was added.

## D-025 — Deterministic rules own eligibility; the model only interprets relevance

M3 matching (2026-12-03): `backend/services/matching.py` applies hard eligibility rules
(authorization/sponsorship/citizenship/clearance, remote/workplace, location, employment type,
minimum salary, required/excluded keywords with word-boundary and negation awareness, included/excluded
companies, seniority ceiling) before the model is consulted. A hard failure forces
`eligibility="ineligible"` and `score=0`; the model is not called and cannot rescue it. A missing
required qualification is a downrank and an explicit concern, not a silent rejection, so the user can
judge it. Qualification evidence is labelled `confirmed` (profile evidence found), `missing` (no
evidence), or `unknown` (generic requirement that cannot be checked). Skill and title overlap,
confirmed required/preferred coverage, seniority, and experience gaps produce the deterministic rule
score. When a loopback model is configured, its validated relevance score is blended as
`round(rule_score * 0.7 + model_score * 0.3)`, so it can influence ranking but never override a rule.

## D-026 — Match cache keys on inputs, not wall time

M3 matching (2026-12-03): each `job_matches` row stores `input_hash` over the profile snapshot
(profile, approved answers, verified facts), the job's match-relevant content, the preferences, and
`MATCH_ENGINE_VERSION`. A cached row is reused only when the hash still matches, so editing the profile
or job description, changing preferences, or upgrading the engine recomputes automatically. Rankings
live in SQLite and survive restarts. Model output is validated against the strict
`MatchAssessment` schema; malformed output raises `LLMOutputInvalid`, the API returns `502`, and the row
is stored with `status="error"` rather than a fabricated score. Model-claimed qualifications that are
not in the job's extracted list are dropped, a "confirmed" claim without deterministic evidence is
overridden, and experience notes with no profile grounding are discarded.
