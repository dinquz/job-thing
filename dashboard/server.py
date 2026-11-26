"""Local single-page job board for Local Job Agent.

Reads the job exports the agent already writes under ``data/exports/`` and
serves them as a small JSON API plus one static HTML page. Standard library
only: no new runtime dependencies, no changes to how the scraper finds jobs.

The board is deliberately stricter than a raw export:

* remote only,
* strictly US only (any non-US country/region rejects the row),
* management / over-seniority titles hidden,
* publication age is bucketed with the same shared policy the scraper uses:
  fresh (<= 72h), extended (NVIDIA, up to 14 days), archived (older).

Run from the repository root::

    .venv\\Scripts\\python.exe dashboard\\server.py --open

It binds to 127.0.0.1 only.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from urllib.request import urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.services import search_policy  # noqa: E402
from backend.config.settings import Settings  # noqa: E402
from backend.database.session import (  # noqa: E402
    build_engine,
    build_session_factory,
    init_db,
)
from backend.services.application_service import (  # noqa: E402
    ApplicationError,
    ApplicationLaunchError,
    DuplicateApplicationError,
    ProfileIncompleteError,
    attempt_to_dict,
    get_attempt,
    list_attempts,
    request_close,
    start_application,
)
from backend.services.profile_service import (  # noqa: E402
    profile_payload,
    save_profile,
    save_resume,
)

DASHBOARD_DIR = Path(__file__).resolve().parent
DEFAULT_PORT = 8765
DEFAULT_HOST = "127.0.0.1"

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "gh_src", "ref", "referrer", "source",
}

_AGE_POLICY = {
    "default_max_age_hours": search_policy.DEFAULT_MAX_AGE_HOURS,
    "fresh_window_hours": search_policy.FRESH_WINDOW_HOURS,
    "per_employer_overrides": {"nvidia": search_policy.NVIDIA_MAX_AGE_HOURS},
    "extended_lookback_enabled": True,
}

_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S %Z",
    "%Y-%m-%d %H:%M %Z",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%b %d, %Y",
    "%B %d, %Y",
)

_lock = threading.Lock()
_cache: dict[str, object] = {"fingerprint": None, "payload": None}


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _norm_header(name: str) -> str:
    return re.sub(r"\s+", " ", name.replace("\ufeff", "").strip()).lower()


def _row_value(row: dict[str, str], *candidates: str) -> str:
    """Case/format-insensitive column lookup."""
    normalized = {_norm_header(k): (v or "") for k, v in row.items() if k}
    for candidate in candidates:
        value = normalized.get(_norm_header(candidate))
        if value and value.strip():
            return value.strip()
    return ""


def _parse_posted(raw: str) -> datetime | None:
    """Parse the scraper's date cells, including explicit annotations."""
    text = (raw or "").strip()
    if not text:
        return None
    # "2026-11-17 15:17 UTC", "2026-11-16 (posting start date)",
    # "2026-11-16 (approx)".
    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", text).strip()
    cleaned = re.sub(r"\s+UTC$", "+00:00", cleaned)
    cleaned = cleaned.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(cleaned)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(cleaned, fmt)
            return parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _parse_pay(raw: str) -> tuple[float | None, float | None]:
    """Best-effort numeric range from the agent's Salary text.

    Handles values like ``120,000-150,000``, ``$90k - $110k`` and
    ``$55/hr``. Hourly ranges are annualized only for sorting.
    """
    text = (raw or "").strip()
    if not text or text.lower() in {"n/a", "na", "none", "not listed", "-"}:
        return None, None

    hourly = bool(re.search(r"(?:/|per\s*)\s*(?:hr|hour)", text, re.IGNORECASE))
    amounts: list[float] = []
    for match in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(k)?", text, re.IGNORECASE):
        number_text = match.group(1).replace(",", "")
        try:
            amount = float(number_text)
        except ValueError:
            continue
        if match.group(2):
            amount *= 1000
        # Ignore stray low numbers such as "401" in 401k.
        if amount < 100 and not hourly:
            continue
        if hourly:
            amount *= 2080
        amounts.append(amount)

    if not amounts:
        return None, None
    return min(amounts), max(amounts)


def _canonical_url(raw: str) -> str:
    url = (raw or "").strip()
    if not url:
        return ""
    if not url.lower().startswith(("http://", "https://")):
        url = f"https://{url}"
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS
    ]
    return urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        parsed.path.rstrip("/") or "/",
        "",
        urlencode(query),
        "",
    ))


def _remote_flag(raw: str, location: str, title: str) -> tuple[bool, str]:
    status = (raw or "").strip().lower()
    if status in {"hybrid", "on-site", "onsite", "office"}:
        return False, raw.strip() or "On-site"
    if status in {"remote", "yes", "true", "fully remote"}:
        return True, "Remote"
    if status in {"no", "false"}:
        return False, "On-site"
    text = f"{location} {title}".lower()
    if "hybrid" in text:
        return False, "Hybrid"
    if "remote" in text:
        return True, "Remote"
    return False, raw.strip() or "On-site"


def _truthy(raw: str) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "y"}


def _job_from_row(row: dict[str, str], source_file: str, modified: float) -> dict | None:
    title = _row_value(row, "Job Title", "Title")
    company = _row_value(row, "Company", "Employer")
    url_raw = _row_value(row, "Direct Application URL", "Application URL", "URL", "Link")
    if not title or not url_raw:
        return None

    location = _row_value(row, "Location")
    geo_verified = _row_value(row, "Geo Verified", "Geography Verified")
    raw_remote = _row_value(row, "Remote Status", "Remote")
    remote, remote_label = _remote_flag(raw_remote, location, title)

    salary_raw = _row_value(row, "Salary", "Pay", "Compensation")
    pay_min, pay_max = _parse_pay(salary_raw)

    posted_raw = _row_value(row, "Date Posted (UTC)", "Date Posted", "Posted")
    posted = _parse_posted(posted_raw)
    date_precision = _row_value(row, "Date Precision")
    date_label = _row_value(row, "Date Label")
    source = _row_value(row, "Source Platform", "Source")
    job_id = _row_value(row, "Source Job ID", "Job ID")
    description = _row_value(row, "Job Description", "Description")
    if len(description) > 1800:
        description = description[:1800].rstrip() + "…"

    match_raw = _row_value(row, "Match Percentage", "Match Percent", "Match")
    try:
        match_percent = int(float(match_raw)) if match_raw else None
    except ValueError:
        match_percent = None

    return {
        "title": title,
        "company": company or "Unknown company",
        "location": location,
        "geo_verified": geo_verified,
        "remote": remote,
        "remote_label": remote_label,
        "pay_raw": salary_raw,
        "pay_min": pay_min,
        "pay_max": pay_max,
        "has_pay": pay_max is not None,
        "posted_at": posted.isoformat() if posted else None,
        "posted_label": posted_raw,
        "date_precision": date_precision,
        "date_label": date_label,
        "url": url_raw,
        "source": source,
        "platform": search_policy.platform_of(source),
        "employment_type": _row_value(row, "Employment Type", "Type"),
        "job_id": job_id,
        "description": description,
        "match_percent": match_percent,
        "csv_extended": _truthy(_row_value(row, "Extended Lookback")),
        # Appended at the end of the CSV in newer exports.  Archived files
        # predate the column, so an empty string means "unknown".
        "relevance": _row_value(row, "Relevance").strip().lower(),
        "file": source_file,
        "file_modified": modified,
    }


def _discover_csvs(exports_dir: Path) -> list[Path]:
    if not exports_dir.is_dir():
        return []
    return sorted(
        (path for path in exports_dir.rglob("*.csv") if path.is_file()),
        key=lambda path: path.stat().st_mtime,
    )


def _discover_reports(exports_dir: Path) -> list[Path]:
    if not exports_dir.is_dir():
        return []
    return sorted(
        (path for path in exports_dir.rglob("fresh_search_report_*.json") if path.is_file()),
        key=lambda path: path.stat().st_mtime,
    )


def _load_report(exports_dir: Path) -> dict | None:
    """Load the most recent scraper audit report, if one exists."""
    for path in reversed(_discover_reports(exports_dir)):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        return {
            "path": str(path),
            "name": path.name,
            "ran_at_utc": data.get("ran_at_utc"),
            "totals": data.get("totals") or {},
            "funnel": data.get("funnel") or {},
            "exclusion_funnel": data.get("exclusion_funnel") or [],
            "source_health": data.get("source_health") or [],
            "per_source": data.get("per_source") or {},
            "workday_tenants": data.get("workday_tenants") or {},
            "age_policy": data.get("age_policy") or {},
            "errors": (data.get("errors") or [])[:20],
            "limitations": (data.get("limitations") or [])[:12],
            "window": data.get("window") or {},
        }
    return None


def _status_note(row: dict) -> str:
    status = row.get("status") or "unknown"
    if status == "not_configured":
        return "No employers configured for this source."
    if status == "failed":
        return "Requests failed; see the error list."
    if status == "warning":
        if not row.get("parsed"):
            return "Reachable, but no postings parsed."
        if not row.get("saved"):
            return "Reachable; every posting was filtered out this run."
    if status == "rate_limited":
        return "The platform throttled the scan; remaining boards were skipped (see the report)."
    if status == "truncated":
        return "A cap stopped the scan before the source's reported total; coverage is incomplete."
    if status == "degraded":
        return "Some requests failed; results may be incomplete."
    if status == "healthy":
        return "Requests succeeded and postings were saved."
    return "No audit report yet; counts come from CSV exports."


def _build_source_health(report: dict | None, jobs: list[dict]) -> list[dict]:
    order = ["workday", "greenhouse", "lever", "ashby"]
    health: dict[str, dict] = {}
    has_structured = bool(
        report and (report.get("source_health") or report.get("per_source"))
    )

    if report:
        for row in report.get("source_health") or []:
            if isinstance(row, dict) and row.get("source"):
                health[str(row["source"])] = dict(row)
        for platform, stats in (report.get("per_source") or {}).items():
            if platform in health or not isinstance(stats, dict):
                continue
            health[platform] = {
                "source": platform,
                "status": stats.get("status") or "unknown",
                "attempted": stats.get("attempted_targets", 0),
                "discovered": stats.get("discovered", 0),
                "parsed": stats.get("parsed", 0),
                "saved": stats.get("saved", 0),
                "errors": len(stats.get("errors") or []),
                "error_summary": stats.get("errors") or [],
            }

    for platform in order:
        row = health.get(platform)
        if row is None:
            platform_jobs = [job for job in jobs if job["platform"] == platform]
            row = {
                "source": platform,
                "status": "unknown" if not has_structured else "not_configured",
                "attempted": None,
                "discovered": None,
                "parsed": None,
                "saved": len(platform_jobs),
                "errors": 0,
                "error_summary": [],
            }
            health[platform] = row
        row.setdefault("source", platform)
        if platform == "workday" and report and report.get("workday_tenants"):
            row["tenants"] = report["workday_tenants"]
        if not has_structured and report:
            row["note"] = (
                "This report has no per-source audit; saved counts come from CSV exports."
            )
        else:
            row["note"] = _status_note(row)
        row["last_run"] = report.get("ran_at_utc") if report else None
        row["saved"] = int(row.get("saved") or 0)

    return [health[platform] for platform in order if platform in health]


def _apply_age(payload: dict, now: datetime) -> dict:
    """Recompute age buckets at request time (the process can run for days)."""
    policy = payload.get("age_policy") or _AGE_POLICY
    # ``None`` means "no override map was published", so the shared policy's
    # built-in NVIDIA window applies.  An explicit empty map means 72h only.
    overrides = policy.get("per_employer_overrides")
    if overrides is not None:
        overrides = dict(overrides)
    counts = payload["counts"]
    fresh = extended = archived = unknown = 0

    for job in payload["jobs"]:
        age = None
        if job.get("posted_at"):
            try:
                posted = datetime.fromisoformat(job["posted_at"])
                if posted.tzinfo is None:
                    posted = posted.replace(tzinfo=timezone.utc)
                age = (now - posted.astimezone(timezone.utc)).total_seconds() / 3600.0
                if age < -1:
                    age = 0.0
            except (ValueError, TypeError):
                age = None
        job["age_hours"] = round(age, 1) if age is not None else None
        job["age_bucket"] = search_policy.age_bucket(
            job.get("source", ""), job.get("company", ""), age, overrides
        )
        # The export's Extended Lookback column is preserved (csv_extended),
        # but the label shown to the user follows the recomputed bucket so a
        # row never reads "archived" and "extended" at the same time.
        job["extended_lookback"] = job["age_bucket"] == "extended"
        if job["age_bucket"] == "fresh":
            fresh += 1
        elif job["age_bucket"] == "extended":
            extended += 1
        elif job["age_bucket"] == "unknown":
            unknown += 1
        else:
            archived += 1

    counts["fresh"] = fresh
    counts["extended"] = extended
    counts["archived"] = archived
    counts["unknown_age"] = unknown
    counts["hidden_by_age"] = archived
    payload["generated_at"] = now.isoformat()
    return payload


def load_jobs(data_dir: Path) -> dict:
    """Read every job CSV under ``<data_dir>/exports`` (including archives)."""
    exports_dir = data_dir / "exports"
    files = _discover_csvs(exports_dir)
    report_files = _discover_reports(exports_dir)

    fingerprint = tuple(
        (str(path), path.stat().st_size, path.stat().st_mtime)
        for path in [*files, *report_files]
    )
    with _lock:
        cached = _cache["payload"]
        if fingerprint == _cache["fingerprint"] and isinstance(cached, dict):
            return _apply_age(cached, datetime.now(timezone.utc))

    jobs: dict[str, dict] = {}
    sources: list[dict] = []
    warnings: list[str] = []
    hidden = {
        "not_remote": 0,
        "non_us": 0,
        "management_title": 0,
        "duplicate": 0,
        "invalid_row": 0,
    }

    by_job_id: dict[tuple[str, str], str] = {}
    by_url: dict[str, str] = {}
    by_company_title: dict[tuple[str, str, str], str] = {}

    for path in files:
        kept_rows = 0
        try:
            with open(path, newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                modified = path.stat().st_mtime
                for row in reader:
                    job = _job_from_row(row, path.name, modified)
                    if job is None:
                        hidden["invalid_row"] += 1
                        continue
                    if not job["remote"]:
                        hidden["not_remote"] += 1
                        continue
                    # Strict US: an explicit non-US marker always loses.  A
                    # source-verified country (Workday's US facet) can stand
                    # in when the list row only says "5 Locations".
                    if search_policy.has_non_us_marker(job["location"]):
                        hidden["non_us"] += 1
                        continue
                    if not (
                        search_policy.is_strict_us_location(job["location"])
                        or "us" in (job.get("geo_verified") or "").lower()
                    ):
                        hidden["non_us"] += 1
                        continue
                    if search_policy.is_excluded_title(job["title"]):
                        hidden["management_title"] += 1
                        continue

                    url_key = _canonical_url(job["url"])
                    id_key = (
                        (job["platform"], job["job_id"].strip().lower())
                        if job["job_id"]
                        else None
                    )
                    ct_key = (
                        job["company"].strip().lower(),
                        job["title"].strip().lower(),
                        job["location"].strip().lower(),
                    )
                    key = None
                    if id_key and id_key in by_job_id:
                        key = by_job_id[id_key]
                    elif url_key and url_key in by_url:
                        key = by_url[url_key]
                    elif ct_key in by_company_title:
                        key = by_company_title[ct_key]

                    if key is not None:
                        existing = jobs[key]
                        hidden["duplicate"] += 1
                        if not existing["has_pay"] and job["has_pay"]:
                            existing.update({
                                "pay_raw": job["pay_raw"],
                                "pay_min": job["pay_min"],
                                "pay_max": job["pay_max"],
                                "has_pay": True,
                            })
                        if not existing["posted_at"] and job["posted_at"]:
                            existing["posted_at"] = job["posted_at"]
                            existing["posted_label"] = job["posted_label"]
                            existing["date_precision"] = job["date_precision"]
                        if len(job.get("description") or "") > len(existing.get("description") or ""):
                            existing["description"] = job["description"]
                        if not existing.get("employment_type") and job.get("employment_type"):
                            existing["employment_type"] = job["employment_type"]
                        if job.get("csv_extended"):
                            existing["csv_extended"] = True
                        continue

                    key = f"job-{len(jobs) + 1}"
                    jobs[key] = job
                    if id_key:
                        by_job_id[id_key] = key
                    if url_key:
                        by_url[url_key] = key
                    by_company_title[ct_key] = key
                    kept_rows += 1
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            warnings.append(f"{path.name}: {exc}")
            continue

        sources.append({
            "name": path.name,
            "folder": str(path.parent.relative_to(data_dir)),
            "rows": kept_rows,
            "updated_at": datetime.fromtimestamp(
                path.stat().st_mtime, tz=timezone.utc
            ).isoformat(),
        })

    report = _load_report(exports_dir)

    ordered = sorted(
        jobs.values(),
        key=lambda job: (job["posted_at"] or "", job["file_modified"]),
        reverse=True,
    )
    for job in ordered:
        job.pop("file_modified", None)

    source_health = _build_source_health(report, ordered)
    last_scrape = None
    if report and report.get("ran_at_utc"):
        last_scrape = report["ran_at_utc"]
    elif files:
        last_scrape = datetime.fromtimestamp(
            files[-1].stat().st_mtime, tz=timezone.utc
        ).isoformat()

    age_policy = dict(_AGE_POLICY)
    if report and isinstance(report.get("age_policy"), dict):
        age_policy.update(report["age_policy"])

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "exports_dir": str(exports_dir),
        "age_policy": age_policy,
        "counts": {
            "jobs": len(ordered),
            "remote": sum(1 for job in ordered if job["remote"]),
            "with_pay": sum(1 for job in ordered if job["has_pay"]),
            "fresh": 0,
            "extended": 0,
            "archived": 0,
            "unknown_age": 0,
            "hidden_by_age": 0,
        },
        "sources": sources,
        "source_health": source_health,
        "report": report,
        "last_scrape": last_scrape,
        "warnings": warnings,
        "hidden": hidden,
        "jobs": ordered,
    }

    with _lock:
        _cache["fingerprint"] = fingerprint
        _cache["payload"] = payload
    return _apply_age(payload, datetime.now(timezone.utc))


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------


class JobBoardServer(ThreadingHTTPServer):
    """Loopback-only server that refuses to silently double-bind.

    ``allow_reuse_address`` stays off: on Windows SO_REUSEADDR lets a second
    process bind the same port, which would hide the first server.
    """

    allow_reuse_address = False
    daemon_threads = True


class JobBoardHandler(BaseHTTPRequestHandler):
    server_version = "LocalJobAgentBoard/2.0"
    data_dir: Path = PROJECT_ROOT / "data"
    settings: Settings | None = None
    session_factory = None

    def _send(self, status: int, body: bytes, content_type: str, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        route = urlparse(self.path).path

        if route == "/api/jobs":
            try:
                payload = load_jobs(self.data_dir)
            except Exception as exc:  # pragma: no cover - defensive
                self._send_json({"error": str(exc)}, status=500)
                return
            self._send_json(payload)
            return

        if route == "/api/profile":
            self._handle_get_profile()
            return

        if route == "/api/applications":
            self._handle_list_applications()
            return

        match = re.match(r"^/api/applications/(\d+)$", route)
        if match:
            self._handle_get_application(int(match.group(1)))
            return

        if route.startswith("/api/screenshots/"):
            self._handle_screenshot(route)
            return

        if route in {"/", "/index.html"}:
            self._send_file(DASHBOARD_DIR / "index.html", "text/html; charset=utf-8", "no-cache")
            return

        if route == "/profile":
            self._send_file(DASHBOARD_DIR / "profile.html", "text/html; charset=utf-8", "no-cache")
            return

        assets = {
            "/app.js": (DASHBOARD_DIR / "app.js", "text/javascript; charset=utf-8", "no-cache"),
            "/profile-form.js": (
                DASHBOARD_DIR / "profile-form.js",
                "text/javascript; charset=utf-8",
                "no-cache",
            ),
            "/profile.js": (DASHBOARD_DIR / "profile.js", "text/javascript; charset=utf-8", "no-cache"),
            "/styles.css": (DASHBOARD_DIR / "styles.css", "text/css; charset=utf-8", "no-cache"),
            "/favicon.ico": (
                DASHBOARD_DIR / "assets" / "job-agent.ico",
                "image/x-icon",
                "public, max-age=86400",
            ),
            "/icon.png": (
                DASHBOARD_DIR / "assets" / "job-agent.png",
                "image/png",
                "public, max-age=86400",
            ),
        }
        asset = assets.get(route)
        if asset:
            self._send_file(*asset)
            return

        self._send(404, b"Not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802 (http.server API)
        route = urlparse(self.path).path

        if route == "/api/profile":
            self._handle_save_profile()
            return

        if route == "/api/profile/resume":
            self._handle_resume_upload()
            return

        if route == "/api/applications":
            self._handle_start_application()
            return

        match = re.match(r"^/api/applications/(\d+)/close$", route)
        if match:
            self._handle_close_application(int(match.group(1)))
            return

        self._send(404, b"Not found", "text/plain; charset=utf-8")

    # -- JSON / multipart helpers -----------------------------------------

    def _read_json(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json({"error": "Invalid Content-Length"}, status=400)
            return None
        if length <= 0 or length > 1_000_000:
            self._send_json({"error": "Request body is missing or too large"}, status=400)
            return None
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json({"error": "Request body must be valid JSON"}, status=400)
            return None
        if not isinstance(data, dict):
            self._send_json({"error": "Request body must be a JSON object"}, status=400)
            return None
        return data

    def _read_multipart(self) -> tuple[str, bytes, str] | None:
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type.lower():
            self._send_json({"error": "Expected a multipart file upload"}, status=400)
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json({"error": "Invalid Content-Length"}, status=400)
            return None
        if length <= 0 or length > 15 * 1024 * 1024:
            self._send_json({"error": "File is missing or larger than 15 MB"}, status=400)
            return None

        body = self.rfile.read(length)
        raw = (
            b"Content-Type: "
            + content_type.encode("latin-1", "replace")
            + b"\r\nMIME-Version: 1.0\r\n\r\n"
            + body
        )
        message = BytesParser(policy=policy.default).parsebytes(raw)
        if not message.is_multipart():
            self._send_json({"error": "Could not parse the upload"}, status=400)
            return None
        for part in message.iter_parts():
            filename = part.get_filename()
            if not filename:
                continue
            payload = part.get_payload(decode=True) or b""
            return filename, payload, part.get_content_type()
        self._send_json({"error": "No file was uploaded"}, status=400)
        return None

    # -- profile -----------------------------------------------------------

    def _handle_get_profile(self) -> None:
        try:
            with self.session_factory() as session:
                payload = profile_payload(session)
        except Exception:
            self._send_json({"error": "Could not load the profile"}, status=500)
            return
        self._send_json(payload)

    def _handle_save_profile(self) -> None:
        data = self._read_json()
        if data is None:
            return
        try:
            with self.session_factory() as session:
                payload = save_profile(session, data)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=422)
            return
        except Exception:
            self._send_json({"error": "Could not save the profile"}, status=500)
            return
        self._send_json(payload)

    def _handle_resume_upload(self) -> None:
        upload = self._read_multipart()
        if upload is None:
            return
        filename, content, mime_type = upload
        try:
            with self.session_factory() as session:
                resume = save_resume(session, self.settings, filename, content, mime_type)
                payload = profile_payload(session)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=422)
            return
        except Exception:
            self._send_json({"error": "Could not save the resume"}, status=500)
            return
        self._send_json(
            {
                "resume": {
                    "id": resume.id,
                    "filename": resume.filename,
                    "size_bytes": resume.file_size,
                },
                **payload,
            },
            status=201,
        )

    # -- one-click applications -------------------------------------------

    def _handle_start_application(self) -> None:
        data = self._read_json()
        if data is None:
            return
        try:
            with self.session_factory() as session:
                attempt = start_application(
                    session,
                    self.settings,
                    job_url=str(data.get("job_url") or ""),
                    job_title=str(data.get("job_title") or ""),
                    company=str(data.get("company") or ""),
                    source=str(data.get("source") or ""),
                )
        except ProfileIncompleteError as exc:
            self._send_json({"error": str(exc), "missing": exc.missing}, status=409)
            return
        except DuplicateApplicationError as exc:
            self._send_json({"error": str(exc), "attempt_id": exc.attempt_id}, status=409)
            return
        except ApplicationLaunchError as exc:
            self._send_json({"error": str(exc)}, status=502)
            return
        except ApplicationError as exc:
            self._send_json({"error": str(exc)}, status=400)
            return
        except Exception:
            self._send_json({"error": "Could not start the application"}, status=500)
            return
        self._send_json(attempt_to_dict(attempt), status=202)

    def _handle_list_applications(self) -> None:
        try:
            with self.session_factory() as session:
                attempts = [attempt_to_dict(item) for item in list_attempts(session)]
        except Exception:
            self._send_json({"error": "Could not list applications"}, status=500)
            return
        self._send_json({"attempts": attempts})

    def _handle_get_application(self, attempt_id: int) -> None:
        try:
            with self.session_factory() as session:
                attempt = get_attempt(session, attempt_id)
                payload = attempt_to_dict(attempt) if attempt else None
        except Exception:
            self._send_json({"error": "Could not load the application"}, status=500)
            return
        if payload is None:
            self._send_json({"error": "Application not found"}, status=404)
            return
        self._send_json(payload)

    def _handle_close_application(self, attempt_id: int) -> None:
        try:
            with self.session_factory() as session:
                attempt = request_close(session, attempt_id)
                payload = attempt_to_dict(attempt) if attempt else None
        except Exception:
            self._send_json({"error": "Could not close the application browser"}, status=500)
            return
        if payload is None:
            self._send_json({"error": "Application not found"}, status=404)
            return
        self._send_json(payload)

    def _handle_screenshot(self, route: str) -> None:
        name = Path(route).name
        if not name:
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        screenshots_dir = (self.settings.resolved_data_dir / "screenshots").resolve()
        target = (screenshots_dir / name).resolve()
        try:
            target.relative_to(screenshots_dir)
        except ValueError:
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        self._send_file(target, "image/png", "no-store")

    def _send_file(self, path: Path, content_type: str, cache: str) -> None:
        try:
            body = path.read_bytes()
        except OSError:
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        self._send(200, body, content_type, cache)

    def log_message(self, fmt: str, *args) -> None:  # keep the console readable
        if args and str(args[1]).startswith("4"):
            super().log_message(fmt, *args)


def _board_running(host: str, port: int) -> bool:
    """True when a Local Job Agent board already answers on this port."""
    probe_host = "127.0.0.1" if host in {"", "0.0.0.0", "::"} else host
    try:
        with urlopen(f"http://{probe_host}:{port}/api/jobs", timeout=1.0) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return False
    return isinstance(payload, dict) and "jobs" in payload and "counts" in payload


def _open_later(url: str) -> None:
    time.sleep(0.5)
    webbrowser.open(url)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the Local Job Agent job board.")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port (default: {DEFAULT_PORT})")
    parser.add_argument("--data-dir", default=os.environ.get("LJA_DATA_DIR", str(PROJECT_ROOT / "data")))
    parser.add_argument("--open", action="store_true", help="Open the board in your browser")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir).expanduser().resolve()
    JobBoardHandler.data_dir = data_dir

    settings = Settings(data_dir=data_dir)
    settings.ensure_directories()
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    init_db(engine, session_factory)
    JobBoardHandler.settings = settings
    JobBoardHandler.session_factory = session_factory
    url = f"http://{args.host}:{args.port}/"

    try:
        server = JobBoardServer((args.host, args.port), JobBoardHandler)
    except OSError as exc:
        if _board_running(args.host, args.port):
            print(f"Job board is already running at {url}")
            if args.open:
                webbrowser.open(url)
            return 0
        print(f"Could not start the job board on {url}: {exc}")
        print("Another program may be using that port. Try: --port 8766")
        return 1

    payload = load_jobs(data_dir)
    print("=" * 58)
    print("  Local Job Agent - Job Board")
    print("=" * 58)
    print(f"  URL:      {url}")
    print(f"  Data:     {data_dir / 'exports'}")
    print(
        f"  Jobs:     {payload['counts']['jobs']} matching "
        f"({payload['counts']['fresh']} fresh, "
        f"{payload['counts']['extended']} extended, "
        f"{payload['counts']['archived']} archived)"
    )
    print("  Stop:     press Ctrl+C")
    print("=" * 58)

    if args.open:
        threading.Thread(target=_open_later, args=(url,), daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping job board.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
