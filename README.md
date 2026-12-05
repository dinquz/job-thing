# Local Job Agent

A local-first job search and application management system. It runs on your Windows machine, uses a local OpenAI-compatible LLM endpoint, and keeps candidate data, jobs, generated documents, and application history in SQLite on disk.

This repository was reconstructed from a lost chat session. The original project brief and the full (untrusted) session transcript are preserved in [`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md) and [`docs/ORIGINAL_SESSION.md`](docs/ORIGINAL_SESSION.md).

## Status

M0, M1, M2, and M3 are complete. The dashboard has an Overview page (live health), a Profile
page (resume upload, suggested fields, editable verified facts, approved screening
answers), a Jobs page (manual URL / local-JSON import, search and filters, job detail,
and discovery logs), and a Matches page. Matching applies hard eligibility rules first
(authorization, workplace, location, employment type, salary, keywords, companies,
seniority ceiling) and only then asks the optional local model for relevance; the model's
output is validated and can never rescue a rejected job or invent a qualification. Every
match stores confirmed/missing/unknown evidence and reasons, and is cached under an input
hash that changes when the profile, job, or preferences change. Jobs and matches are
persisted in SQLite; the feed scrape still writes a CSV as well. M4 (application
preparation) and M5 (Playwright form assistance) are implemented on the backend and covered
by tests but have no React page yet. The ATS ingestion pipeline (`sync` / `discover` /
`report`) is also available. M6 and M7 have not been started. See
[`docs/MILESTONES.md`](docs/MILESTONES.md) for the authoritative status and acceptance
criteria.

## Requirements

- Windows 11 (the project also runs on other operating systems, but Windows is the target).
- Python 3.11+ (validated with Python 3.14).
- Node.js 20+ (validated with Node 22) and npm.
- Git.
- A local OpenAI-compatible model server for later milestones (default: `http://127.0.0.1:1234/v1`).

## Quick start (Windows PowerShell)

From the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

That creates `.venv`, installs the backend in editable mode with the `dev` and `resume` extras
(`pip install -e ".[dev,resume]"`), and installs the frontend packages. Add the `browser` extra
(`pip install -e ".[browser]"` then `playwright install`) to run the Playwright form tests instead of
skipping them.

### Option 1: Simple Launcher (Recommended)

Double-click `start_local.bat` or run:

```powershell
.\scripts\start_with_browser.ps1
```

This starts both servers and automatically opens your browser to http://127.0.0.1:5173.

### Option 2: Manual Launch

Start both servers:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
```

Or run them separately:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\dev-backend.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\dev-frontend.ps1
```

### Server URLs

- Backend: http://127.0.0.1:8000
- API docs: http://127.0.0.1:8000/docs
- Frontend: http://127.0.0.1:5173

The frontend proxies `/api/*` to the backend, so no CORS workaround is needed in development.

### Matching dashboard (M3)

Open the **Matches** tab after saving a profile and importing jobs. Set the hard filters and minimum
score, then choose **Compute matches**. The list is ranked best-first; selecting a job shows the rule
score, any model score, hard rejections, downrank reasons, and confirmed/missing/unknown qualification
evidence. Rules run before the model, and a failed hard constraint always shows as `ineligible` with
score `0`. Matches persist in SQLite and recompute automatically when the profile, job, or preferences
change. API: `GET/PUT /api/v1/matches/preferences`, `POST /api/v1/matches/run`,
`POST /api/v1/matches/{job_id}`, `GET /api/v1/matches/{job_id}`, `GET /api/v1/matches`.

### ATS ingestion CLI

The additive `jobpuller` entry point fetches public ATS boards into the
normalized `jobs` table, writes per-run JSONL under `out/`, and produces
`RUN_REPORT.md`:

```powershell
.\.venv\Scripts\python.exe -m backend.cli sync --all
.\.venv\Scripts\python.exe -m backend.cli sync --company gitlab --no-cache
.\.venv\Scripts\python.exe -m backend.cli discover https://boards.greenhouse.io/gitlab --company GitLab
.\.venv\Scripts\python.exe -m backend.cli report
```

Configure watched boards in `companies.yaml` and title filters in
`filters.yaml`. Raw responses are cached for six hours under
`data/cache/ats/`; `--no-cache` bypasses the cache. The existing scraper
scripts are unchanged.

### Job board (every result, one page)

`scripts\start_dashboard.bat` — or the **Local Job Agent** desktop shortcut — starts a
standalone job board at **http://127.0.0.1:8765**. It is a single HTML page with a tiny
standard-library Python server (no extra packages) that reads every CSV the agent has
written under `data/exports/` (including archived subfolders) plus the newest
`fresh_search_report_*.json` audit file.

The board shows **remote US-eligible roles only** and hides management/over-seniority
titles. It shares its rules with the scraper through
`backend/services/search_policy.py`, so "fresh", "US", and "manager" mean the same thing
in both places. Features:

- KPI cards: matching jobs, fresh ≤72h, extended NVIDIA, archived, sources healthy,
  last scrape.
- A source-health table (Workday first) with discovered / parsed / saved / errors and a
  per-source status from the audit report, so a blocked or empty source is visible
  instead of silently returning nothing.
- Search, source / company / category / age filters, pay filter, sorting, and paging.
  The default sort is **Security first** (security-titled roles, then newest), matching
  the scraper's security priority.
- `Fresh only` is on by default: standard postings within their 72h window, plus NVIDIA
  inside its configured 14-day extended lookback. Turn it off to see archived rows and
  their ages.
- Each row shows title, company, location, remote status, age, source, salary,
  employment type, and an `Extended lookback` marker, and links to the original posting.
- **My profile** opens an editable dialog over the board (or the full `/profile` page).
  Contact details, links, skills, resume selection/upload, and user-approved screening
  answers are saved to local SQLite and feed the per-job **Apply** filler.
  - Screening answers can be written the way you would say them: `I am a US citizen`
    maps to **Yes**, and `I am not Hispanic` maps to **No**. Country accepts `US`,
    `USA`, `United States`, or `United States of America` interchangeably.
  - Custom dropdowns (Greenhouse/react-select fields such as country, citizenship,
    Hispanic/Latino, gender, and veteran status) are opened and their option is
    clicked, so the real value is set instead of typed text.
  - If a site shows a security check (for example Cloudflare on Dropbox) or a CAPTCHA,
    the attempt is reported for manual review. Nothing is bypassed or submitted.
  - Questions you have not approved on the profile page (for example a compressed
    4-day schedule, prior employment, or post-employment restrictions) stay empty
    and are listed for you to review.
- The last scrape funnel, errors, and limitations are shown at the bottom.

```powershell
.\scripts\start_dashboard.bat
# or, without opening a browser:
.\.venv\Scripts\python.exe dashboard\server.py
```

The board only reads the exports. Create/refresh the desktop shortcut with
`.\scripts\create_desktop_shortcut.ps1`.

### Verified fresh search (audited)

```powershell
.\.venv\Scripts\python.exe scripts\fresh_remote_search.py
```

Queries Ashby, Greenhouse, Lever, and Workday and writes an audited CSV plus a
structured JSON report under `data/exports/`. Accuracy rules:

- **Publication date required** from the source itself. Greenhouse rows that only expose
  a last-updated timestamp are excluded — a fresh edit is not a fresh posting.
- **Age policy**: 72 hours by default. NVIDIA gets a 14-day (336h) lookback so its
  US-remote security roles are not deleted at 72h. Override with
  `--nvidia-max-age-hours`; disable all extensions with `--no-extended-lookback`.
  Extended rows are tagged in the CSV (`Extended Lookback`), the report, and the board.
- **Workday**: uses the tenant's own US + Remote facets when available, paginates to the
  reported total under a per-tenant time budget, then enriches the *kept* rows from the
  per-job detail endpoint. This recovers real locations from list rows that only say
  `5 Locations`, and the explicit detail `startDate` wins over the relative label; a
  row whose real locations or explicit date contradict the rules is dropped after the
  check. Detail calls are optional: if Workday rate-limits them, enrichment stops
  cleanly and the facet-verified rows are still exported. A failed page keeps the pages
  already collected, and one tenant failing does not stop the others.
- **Board-list calls fail fast**: a throttled Greenhouse/Ashby/Lever board is recorded
  in the audit and the scan moves on, instead of retrying with 15-60s backoff while
  dozens of other boards wait. After three consecutive 429s the remaining boards for
  that platform are marked skipped rather than hammered.
- **Strict US geography, default-deny**: any recognised non-US country or region rejects
  the row even when the US is also listed. Ambiguous locations such as bare `Remote`
  need explicit US eligibility in the description. Workday rows returned by the
  tenant's own `country = United States` facet count as verified even when the list row
  only says `5 Locations`; the CSV records the basis in its `Geo Verified` column.
- **Remote only**: hybrid, on-site, and office roles are rejected. A structured
  workplace type wins, and "remote" appearing in prose does not make a role remote.
- **Seniority**: staff, principal, distinguished, manager, director, VP, head of, chief,
  and related leadership titles are excluded; Engineer I/II/III and mid-level IC roles
  stay.
- **Deduplication** by source job id, then canonical URL, then employer + title +
  location. `seen_jobs.json` is preserved.

The JSON report contains per-source stats, an exclusion funnel, per-tenant Workday
stats, request errors with URL/status/page/recoverability, and the limitations of the
run. `structured_errors` carries one object per failed request (platform, endpoint,
employer, status, page, retries, recoverable), and `platforms.*.targets_skipped_rate_limited`
names any boards left unscanned after repeated 429s. It never contains secrets. One
source failing does not stop the others.

Useful flags: `--workday-pages`, `--workday-detail-cap` (request budget),
`--workday-detail-budget` (seconds), `--exclude-titles`, `--allow-international`.
Workday list scans also have a per-tenant wall-clock budget (`workday_time_budget_seconds`,
300s by default); if it runs out, the pages collected so far are kept and the report says
so, instead of stalling the run.

## Tests

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\test.ps1
```

The backend tests use FastAPI's `TestClient` and an isolated temporary SQLite database. They do not touch `data/job_app.db`.

## Job scraper (CSV export)

Pulls fresh postings from public job APIs, keeps only those posted within the
last 24 hours that match the uploaded resume, and saves a ranked CSV to
`data/exports/`. Discovery only — nothing is ever applied to.

```powershell
# Scrape jobs matching the newest uploaded resume, last 24 hours, min 60% match
.\.venv\Scripts\python.exe scripts\scrape_jobs.py

# Options
.\.venv\Scripts\python.exe scripts\scrape_jobs.py --hours 24 --keywords python "threat intelligence" --min-score 3 --min-match 60 --remote-only --location "remote"

# Diagnose a quiet market: what fresh remote postings exist and why they scored low
.\.venv\Scripts\python.exe scripts\diagnose_remote.py
```

CSVs are named `jobs_YYYY-MM-DD_Nroles.csv` (date + number of roles). A
seen-jobs registry (`data/exports/seen_jobs.json`) records every listing
exported so consecutive runs — e.g. Monday's and Tuesday's CSVs — never
contain the same listing twice. `date_posted` in the CSV is the source's
posting date (human-readable UTC).

`match_percent` in the CSV is relative to the best match in that run (100 =
strongest match found); `--min-match 60` keeps only jobs scoring at least
60% of the best. Requests are paced with jittered delays and transient
failures back off exponentially (honoring `Retry-After`) — respectful,
low-volume usage of public APIs; no browser fingerprint spoofing or
anti-bot evasion is attempted.

Upload a resume first (dashboard or API) so the scraper knows what to match;
without one, pass `--keywords`. Or use the API:

```powershell
POST http://127.0.0.1:8000/api/v1/jobs/scrape        {"min_age_hours": 0, "max_age_hours": 72}
POST http://127.0.0.1:8000/api/v1/jobs/import/url    {"url": "https://example.com/jobs/123"}
POST http://127.0.0.1:8000/api/v1/jobs/import/json   (multipart file=jobs.json)
GET  http://127.0.0.1:8000/api/v1/jobs?q=engineer&remote=true&status=open
GET  http://127.0.0.1:8000/api/v1/jobs/{id}
GET  http://127.0.0.1:8000/api/v1/jobs/discovery/runs
GET  http://127.0.0.1:8000/api/v1/jobs/exports
```

Manual URL import fetches only public pages whose `robots.txt` allows access and only
imports schema.org `JobPosting` data. Local JSON import needs `company` and `title` plus a
URL or stable id; invalid rows are reported and skipped. Neither path bypasses login,
CAPTCHA, rate limits, or anti-bot protections.

Sources are public, key-free APIs only: Arbeitnow, RemoteOK, Jobicy, Greenhouse
boards, Lever postings, Ashby job boards, and Workday career sites. The default
list targets high-compensation tech/fintech/AI employers — 59 Greenhouse boards
(Stripe, Airbnb, Coinbase, Databricks, Instacart, Block, Lyft, Chime, Samsara,
Rubrik, Toast, Flexport, …), 32 Ashby boards (OpenAI, Ramp, Notion, Perplexity,
Cohere, Harvey, Sierra, …), 3 Lever boards (Spotify, Palantir, Anchorage), and
10 Workday tenants (NVIDIA, Intel, Salesforce, Adobe, Workday, Mastercard,
Capital One, Snap, CrowdStrike, Zoom). Every board was probed live before being
added; override with `LJA_GREENHOUSE_BOARDS`, `LJA_ASHBY_BOARDS`,
`LJA_LEVER_BOARDS`, and `LJA_WORKDAY_BOARDS`. No authentication, CAPTCHA, or
anti-bot circumvention is ever attempted — Google/Meta/Apple/Amazon/Microsoft
run their own protected career sites with no public API, so they are
deliberately out of scope.

## Project layout

```text
local-job-agent/
├── AGENTS.md                 # Start here if you are an AI agent
├── backend/
│   ├── main.py               # FastAPI app factory and lifespan
│   ├── api/v1/               # HTTP routes
│   ├── config/settings.py    # Pydantic settings (LJA_* env vars)
│   ├── database/             # SQLAlchemy base, models, session setup
│   ├── schemas/              # Pydantic request/response models
│   ├── services/             # Business logic (added per milestone)
│   └── providers/            # Job source interfaces (added per milestone)
├── frontend/                 # React + Vite + TypeScript dashboard (Overview, Profile, Jobs)
├── tests/                    # Backend tests with isolated temporary SQLite databases
├── docs/                     # Brief, architecture, milestones, original session
├── scripts/                  # Windows launchers and helpers
│   ├── start_local.bat       # Simple launcher (double-click)
│   └── start_with_browser.ps1  # Launcher with auto-browser open
└── data/                     # Local SQLite DB + uploads (gitignored)
```

## Data locations

- Database: `data/job_app.db` (override with `LJA_DATABASE_URL`).
- Uploaded resumes: `data/uploads/`.
- Generated documents: `data/generated/`.
- All of the above are local and gitignored.

## Safety invariants

These are non-negotiable and apply to every milestone:

- Local-only by default. Bind to `127.0.0.1`.
- Never send resumes or candidate data to an external LLM or service.
- Never fabricate candidate facts, qualifications, or work history.
- Never automatically submit an application. Submission always requires explicit human approval.
- Never bypass CAPTCHAs, authentication, access controls, or anti-bot protections.
- Never silently guess sensitive screening answers (work authorization, sponsorship, criminal history, disability, demographics, legal declarations).
- Never log secrets, tokens, cookies, or passwords.

## Documentation

- [`AGENTS.md`](AGENTS.md) — operating rules and current task for agents.
- [`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md) — original requirements, verbatim.
- [`docs/MILESTONES.md`](docs/MILESTONES.md) — milestone status and acceptance criteria.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — component boundaries and data flow.
- [`docs/DECISIONS.md`](docs/DECISIONS.md) — architectural decisions.
- [`docs/ORIGINAL_SESSION.md`](docs/ORIGINAL_SESSION.md) — recovered chat transcript (reference only; code in it was never executed or saved).
