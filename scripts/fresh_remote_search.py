"""Verified fresh search across Ashby, Greenhouse, Lever, and Workday.

Discovery only; nothing is applied to.  The run writes one CSV plus a
structured JSON audit report under ``data/exports/``.

Rules enforced here (accuracy over volume):

* Only the four requested platforms are queried.  The arbeitnow / remoteok /
  jobicy aggregators are deliberately not used by this script.
* A posting counts only with a source-native publication timestamp.
  Greenhouse rows whose only date is a last-updated timestamp are excluded:
  a fresh edit is not a fresh posting.
* Workday's list feed only has coarse relative labels ("Posted 2 Days Ago"),
  so qualifying postings are enriched from the per-job detail endpoint.  The
  detail payload supplies the real location list (list rows often say only
  "5 Locations"), the description, employment type, and the explicit
  ``startDate``, which wins over the relative label.
* Workday's own facets are used when available: country = United States and
  location type = Remote.  This is what lets pagination reach the end of a
  filtered result set instead of stopping inside the newest global rows.
* Fully remote only: hybrid/on-site postings are excluded; a structured
  workplace type wins over a loose remote flag.
* US-remote only, default-deny.  A location that names any non-US country or
  region is rejected even when the US is also listed.  Ambiguous locations
  (bare "Remote", "Worldwide") need explicit US eligibility in the
  description.
* Seniority: staff / principal / distinguished / manager / director / VP /
  head of / chief and related leadership titles are excluded.  Standard
  Senior IC roles stay.
* Deduplication uses a stable source job id first, then the canonical URL,
  then normalized employer + title + location.
* Publication age is shared with the dashboard through
  :mod:`backend.services.search_policy`.  Default 72h; NVIDIA gets a
  configurable 14-day extended lookback.  Extended rows are tagged in the
  CSV, the JSON report, and the dashboard.

Usage::

    .\\.venv\\Scripts\\python.exe scripts\\fresh_remote_search.py
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.config.settings import get_settings  # noqa: E402
from backend.providers import job_sources  # noqa: E402
from backend.providers.job_sources import (  # noqa: E402
    AshbySource,
    GreenhouseSource,
    JobPosting,
    LeverSource,
    WorkdaySource,
)
from backend.services import search_policy  # noqa: E402
from backend.services.job_scraper import (  # noqa: E402
    SeenStore,
    _format_salary,
    _normalize_url,
)

WINDOW_HOURS = search_policy.DEFAULT_MAX_AGE_HOURS
# Platform-wide cap for Lever/Ashby.  Ashby boards are now numerous enough
# (32 default employers, OpenAI alone posts hundreds) that 1000 silently
# dropped whole boards.  5000 keeps every configured board represented.
LIMIT_PER_SOURCE = 5000
DESCRIPTION_CAP = 3000  # keep Excel usable; full text always at the URL
SECURITY_TITLE_RE = re.compile(
    r"security|detect|incident|vulnerab|devsecops|threat|soc\b|appsec",
    re.IGNORECASE,
)

CSV_COLUMNS = [
    "Job Title",
    "Company",
    "Location",
    "Geo Verified",
    "Remote Status",
    "Date Posted (UTC)",
    "Date Precision",
    "Source Platform",
    "Employment Type",
    "Salary",
    "Job Description",
    "Direct Application URL",
    "Source Job ID",
    "Extended Lookback",
    "Age (Hours)",
    "Date Label",
    "Relevance",
]

# Request-URL -> platform / target (board or tenant) for the audit trail.
_URL_PATTERNS = [
    ("greenhouse", re.compile(r"boards-api\.greenhouse\.io/v1/boards/([^/?]+)/jobs", re.I)),
    ("lever", re.compile(r"api\.lever\.co/v0/postings/([^/?]+)", re.I)),
    ("ashby", re.compile(r"api\.ashbyhq\.com/posting-api/job-board/([^/?]+)", re.I)),
    ("workday", re.compile(r"https://[^/]+/wday/cxs/([^/]+)/[^/]+/", re.I)),
]


# ---------------------------------------------------------------------------
# Audit plumbing
# ---------------------------------------------------------------------------


@dataclass
class RequestEntry:
    ok: bool
    platform: str
    target: str
    url: str
    error: str = ""
    status: int | None = None
    page: int | None = None
    recoverable: bool = False
    retries: int = 0


class RequestLog:
    """Records every platform request so per-board failures are auditable.

    The providers swallow individual board failures on purpose; this wrapper
    restores visibility without changing provider behavior.
    """

    def __init__(self) -> None:
        self.entries: list[RequestEntry] = []

    def install(self) -> None:
        original_get = job_sources._http_get_json
        original_post = job_sources._http_post_json
        log = self

        def logging_get(
            url: str,
            timeout: float = job_sources.DEFAULT_TIMEOUT_SECONDS,
            max_retries: int | None = None,
        ):
            try:
                payload = original_get(url, timeout=timeout, max_retries=max_retries)
            except Exception as exc:  # noqa: BLE001 - recorded then re-raised
                log.record(
                    False,
                    url,
                    exc,
                    retries=(
                        max_retries
                        if max_retries is not None
                        else job_sources.MAX_RETRIES
                    ),
                )
                raise
            log.record(True, url, None)
            return payload

        def logging_post(
            url: str,
            body: dict,
            timeout: float = job_sources.DEFAULT_TIMEOUT_SECONDS,
        ):
            try:
                payload = original_post(url, body, timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                log.record(
                    False, url, exc, body, retries=job_sources.MAX_RETRIES
                )
                raise
            log.record(True, url, None, body)
            return payload

        job_sources._http_get_json = logging_get
        job_sources._http_post_json = logging_post

    def record(
        self,
        ok: bool,
        url: str,
        error: Exception | None,
        body: dict | None = None,
        retries: int = 0,
    ) -> None:
        status = getattr(error, "code", None) if error is not None else None
        recoverable = isinstance(error, (job_sources.URLError, TimeoutError)) or status in {
            429, 500, 502, 503, 504,
        }
        page = None
        if isinstance(body, dict) and body.get("offset") is not None:
            try:
                page = int(body["offset"]) // max(int(body.get("limit") or 20), 1) + 1
            except (TypeError, ValueError):
                page = None
        for platform, pattern in _URL_PATTERNS:
            match = pattern.search(url)
            if match:
                target = (match.group(1) if match.groups() else "").lower()
                self.entries.append(
                    RequestEntry(
                        ok=ok,
                        platform=platform,
                        target=target,
                        url=url,
                        error=f"{type(error).__name__}: {error}" if error else "",
                        status=status,
                        page=page,
                        recoverable=recoverable,
                        retries=retries,
                    )
                )
                return

    def targets(self, platform: str) -> tuple[list[str], list[str]]:
        """``(targets with >=1 OK request, targets where all requests failed)``."""
        ok_targets = {e.target for e in self.entries if e.platform == platform and e.ok}
        failed_targets = {
            e.target for e in self.entries if e.platform == platform and not e.ok
        } - ok_targets
        return sorted(ok_targets), sorted(failed_targets)

    def errors_for(self, platform: str) -> list[dict]:
        return [
            {
                "endpoint": entry.url,
                "url": entry.url,
                "employer": entry.target,
                "target": entry.target,
                "status": entry.status,
                "page": entry.page,
                "error": entry.error,
                "recoverable": entry.recoverable,
                # Number of tries the transport made before surfacing this
                # error (list calls use 1, Workday paging uses MAX_RETRIES).
                "retries": entry.retries,
            }
            for entry in self.entries
            if entry.platform == platform and not entry.ok
        ]

    def summary(self, platform: str) -> dict[str, int]:
        entries = [e for e in self.entries if e.platform == platform]
        return {
            "requests_ok": sum(1 for e in entries if e.ok),
            "requests_failed": sum(1 for e in entries if not e.ok),
        }


REQUEST_LOG = RequestLog()


@dataclass
class SourceStats:
    """Per-source counters for the audit report."""

    platform: str
    attempted_targets: int = 0
    requests_ok: int = 0
    requests_failed: int = 0
    pages: int = 0
    discovered: int = 0
    parsed: int = 0
    saved: int = 0
    extended: int = 0
    total_reported: int = 0
    targets_ok: list[str] = field(default_factory=list)
    targets_failed: list[str] = field(default_factory=list)
    targets_skipped: list[str] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    excluded: dict[str, int] = field(default_factory=dict)
    # Coverage honesty: a source that stopped at a cap is not "healthy".
    truncated: bool = False
    truncation_reason: str = ""
    coverage_ratio: float | None = None

    def reject(self, bucket: str) -> None:
        self.excluded[bucket] = self.excluded.get(bucket, 0) + 1

    def apply_request_log(self, log: "RequestLog") -> None:
        """Refresh transport counters from the request log.

        Called once before filtering and again after Workday detail
        enrichment so the audit includes every request the run made.
        """
        ok_targets, failed_targets = log.targets(self.platform)
        summary = log.summary(self.platform)
        self.requests_ok = summary["requests_ok"]
        self.requests_failed = summary["requests_failed"]
        self.targets_ok = ok_targets
        self.targets_failed = failed_targets
        self.errors = log.errors_for(self.platform)
        self.attempted_targets = (
            len(ok_targets) + len(failed_targets) + len(self.targets_skipped)
        )

    @property
    def status(self) -> str:
        if self.attempted_targets == 0:
            return "not_configured"
        if self.requests_ok == 0 and self.targets_skipped:
            return "rate_limited"
        if self.requests_ok == 0 and self.requests_failed > 0:
            return "failed"
        if self.requests_ok > 0 and self.parsed == 0:
            return "warning"
        if self.discovered > 0 and self.saved == 0:
            return "warning"
        if self.requests_failed or self.targets_skipped:
            return "degraded"
        if self.truncated:
            return "truncated"
        return "healthy"

    def as_dict(self) -> dict:
        return {
            "platform": self.platform,
            "status": self.status,
            "attempted_targets": self.attempted_targets,
            "requests_ok": self.requests_ok,
            "requests_failed": self.requests_failed,
            "pages_retrieved": self.pages,
            "discovered": self.discovered,
            "parsed": self.parsed,
            "saved": self.saved,
            "extended_lookback": self.extended,
            "total_reported_by_source": self.total_reported,
            "coverage_ratio": self.coverage_ratio,
            "truncated": self.truncated,
            "truncation_reason": self.truncation_reason,
            "targets_responded": self.targets_ok,
            "targets_failed": self.targets_failed,
            "targets_skipped_rate_limited": self.targets_skipped,
            "excluded": dict(sorted(self.excluded.items())),
            "errors": self.errors,
        }


@dataclass
class Funnel:
    fetched: int = 0
    parsed: int = 0
    no_title_or_url: int = 0
    no_date: int = 0
    no_publication_date: int = 0  # only a last-updated timestamp available
    too_old: int = 0
    not_remote: int = 0
    hybrid: int = 0
    seniority: int = 0
    not_us: int = 0
    geo_unverified: int = 0
    duplicates: int = 0
    # Kept rows that detail data later disqualified (a real location list
    # included a non-US country, or the explicit start date was older than
    # the row's window).
    detail_rejected: int = 0
    detail_not_remote: int = 0
    start_date_conflict: int = 0
    irrelevant_role: int = 0
    irrelevant_role_shadow: int = 0
    kept: int = 0
    extended: int = 0
    # Per-bucket relevance tagging (step 1) and per-tier dedupe hits.
    security_funnel: dict[str, dict[str, int]] = field(default_factory=dict)
    dedupe_tiers: dict[str, int] = field(
        default_factory=lambda: {
            "by_job_id": 0,
            "by_url": 0,
            "by_company_title_location": 0,
            "skipped_tier3_uninformative": 0,
            "skipped_tier3_distinct_job_id": 0,
        }
    )
    examples: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    _MAX_EXAMPLES = 12

    def tag_security(self, bucket: str, verdict: str) -> None:
        """Count a rejection by the rejected row's relevance verdict."""
        slot = self.security_funnel.setdefault(
            bucket, {"strong": 0, "weak": 0, "irrelevant": 0, "total": 0}
        )
        slot[verdict] = slot.get(verdict, 0) + 1
        slot["total"] += 1

    def record(self, bucket: str, posting: JobPosting) -> None:
        slot = self.examples.setdefault(bucket, [])
        if len(slot) < self._MAX_EXAMPLES:
            slot.append(
                {
                    "title": posting.title,
                    "company": posting.company,
                    "location": posting.location,
                    "source": posting.source,
                    "url": posting.url,
                }
            )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _age_hours(posted_at: datetime | None, now: datetime) -> float | None:
    if posted_at is None:
        return None
    return (now - posted_at).total_seconds() / 3600.0


def _platform(posting: JobPosting) -> str:
    return search_policy.platform_of(posting.source)


def _is_uninformative_location(location: str) -> bool:
    """True for empty or count-only labels such as "5 Locations"."""
    text = _norm(location)
    return not text or re.fullmatch(r"\d+\s+locations?", text) is not None


def _platform_truncation_reason(platform: str, fetched: int) -> str:
    """Reason a non-Workday source hit a hard cap, or ``""`` if it did not.

    Only Lever and Ashby apply ``LIMIT_PER_SOURCE`` as a platform-wide cap.
    Greenhouse applies its limit per board, so a large total does not mean
    the crawl was cut short.
    """
    if platform in {"lever", "ashby"} and fetched >= LIMIT_PER_SOURCE:
        return f"LIMIT_PER_SOURCE={LIMIT_PER_SOURCE} reached"
    return ""


def _remote_label(posting: JobPosting) -> str:
    """Honest workplace label for the CSV instead of a hardcoded "Remote"."""
    workplace = (posting.workplace_type or "").strip().lower()
    if "hybrid" in workplace:
        return "Hybrid"
    if workplace in {"onsite", "on-site", "office"}:
        return "On-site"
    if "remote" in workplace or posting.remote:
        return "Remote"
    # No structured flag, but the location text is what passed the remote
    # gate (for example "Remote - US").  Say so rather than "Not specified".
    if "remote" in (posting.location or "").lower():
        return "Remote (location text)"
    return "Not specified"


def _regex_hash() -> str:
    """Short stable hash of the rule regexes, for run-to-run comparison."""
    sources = [
        search_policy.NON_US_RE.pattern,
        search_policy.US_MARKERS_RE.pattern,
        search_policy.US_STATES_RE.pattern,
        search_policy.US_CITIES_RE.pattern,
        search_policy.US_DESCRIPTION_EVIDENCE.pattern,
        search_policy.RELEVANCE_STRONG.pattern,
        search_policy.RELEVANCE_WEAK.pattern,
        search_policy.RELEVANCE_NEGATIVE.pattern,
        "|".join(search_policy.EXCLUDED_TITLE_TERMS),
    ]
    digest = hashlib.sha256("\n".join(sources).encode("utf-8")).hexdigest()
    return digest[:12]


def _dedupe_existing(
    posting: JobPosting,
    by_job_id: dict[tuple[str, str], JobPosting],
    by_url: dict[str, JobPosting],
    by_company_title_location: dict[tuple[str, str, str], JobPosting],
    tiers: dict[str, int],
) -> tuple[JobPosting | None, str]:
    """Return ``(survivor, tier)`` for a posting, or ``(None, "")``.

    Tier 3 is skipped for empty/"5 Locations" text, and is refused when the
    two rows carry different, non-empty source job ids: those are distinct
    requisitions that merely share a title.
    """
    job_key = (
        search_policy.tenant_of(posting.source, posting.company),
        (posting.job_id or "").strip().lower(),
    )
    url_key = _normalize_url(posting.url)
    ct_key = (
        _norm(posting.company),
        _norm(posting.title),
        _norm(posting.location),
    )
    informative = not _is_uninformative_location(posting.location)

    existing: JobPosting | None = None
    tier = ""
    if job_key[1]:
        existing = by_job_id.get(job_key)
        if existing is not None:
            tier = "by_job_id"
    if existing is None and url_key:
        existing = by_url.get(url_key)
        if existing is not None:
            tier = "by_url"
    if existing is None:
        if not informative:
            tiers["skipped_tier3_uninformative"] = (
                tiers.get("skipped_tier3_uninformative", 0) + 1
            )
        else:
            existing = by_company_title_location.get(ct_key)
            if existing is not None:
                tier = "by_company_title_location"
    if existing is not None and tier == "by_company_title_location":
        a = (existing.job_id or "").strip().lower()
        b = (posting.job_id or "").strip().lower()
        if a and b and a != b:
            existing = None
            tier = ""
            tiers["skipped_tier3_distinct_job_id"] = (
                tiers.get("skipped_tier3_distinct_job_id", 0) + 1
            )
    return existing, tier


def _dedupe_remember(
    posting: JobPosting,
    by_job_id: dict[tuple[str, str], JobPosting],
    by_url: dict[str, JobPosting],
    by_company_title_location: dict[tuple[str, str, str], JobPosting],
) -> None:
    """Insert a kept posting into the dedupe indexes."""
    job_key = (
        search_policy.tenant_of(posting.source, posting.company),
        (posting.job_id or "").strip().lower(),
    )
    url_key = _normalize_url(posting.url)
    ct_key = (
        _norm(posting.company),
        _norm(posting.title),
        _norm(posting.location),
    )
    if job_key[1]:
        by_job_id[job_key] = posting
    if url_key:
        by_url[url_key] = posting
    if not _is_uninformative_location(posting.location):
        by_company_title_location[ct_key] = posting


def _remote_verdict(posting: JobPosting) -> tuple[bool, str]:
    """``(is_fully_remote, reason)``.

    The structured workplace type is authoritative.  The description is not
    scanned for the word "remote": "remote sensing" or "remote team" in prose
    does not make a role remote.
    """
    location = (posting.location or "").lower()
    workplace = (posting.workplace_type or "").strip().lower()
    if "hybrid" in location or workplace == "hybrid":
        return False, "hybrid"
    if workplace in {"onsite", "on-site", "office"}:
        return False, "not remote"
    if posting.remote or workplace == "remote":
        return True, "remote"
    if re.search(r"\bremote\b", location):
        return True, "remote"
    return False, "not remote"


def _seniority_excluded(
    title: str,
    extra_terms: set[str],
    exclude_lead: bool = False,
    exclude_fellow: bool = False,
) -> bool:
    """Shared management/seniority policy plus any CLI-supplied extras."""
    if search_policy.is_excluded_title(
        title, exclude_lead=exclude_lead, exclude_fellow=exclude_fellow
    ):
        return True
    return any(
        re.search(rf"\b{re.escape(word)}\b", title, re.IGNORECASE)
        for word in extra_terms
    )


def _geo_verdict(posting: JobPosting) -> tuple[str, str]:
    """Strict US verdict; default-deny.  Any non-US marker loses.

    A source-side country facet (Workday ``country = United States``) counts
    as proof when the location text itself is uninformative ("5 Locations").
    Explicit non-US text still wins over the facet.
    """
    verdict, reason = search_policy.strict_us_verdict(posting.location, posting.description)
    if verdict != "unverified":
        return verdict, reason
    if (posting.geo_country or "").strip().upper() == "US":
        return "us", "source-reported US country facet"
    return verdict, reason


def _max_age_for(posting: JobPosting, overrides: dict[str, float]) -> float:
    return search_policy.max_age_hours_for(posting.source, posting.company, overrides)


def _age_exceeded(posting: JobPosting, age: float, limit: float) -> bool:
    """Conservative comparison for day-granular Workday labels."""
    if _platform(posting) == "workday" and "relative" in (posting.date_precision or ""):
        return age >= limit
    return age > limit


def _detail_disqualifies(
    posting: JobPosting,
    now: datetime,
    overrides: dict[str, float],
) -> tuple[bool, str]:
    """``(disqualified, reason)`` for a row the list-row rules accepted.

    A Workday list row can say "5 Locations" and still be US-facet-verified;
    the detail payload may reveal a non-US location, an older explicit
    posting date, or a hybrid/on-site ``remoteType``.  Any of those
    disqualifies the row, so it is checked after enrichment instead of
    trusting the coarse list row.
    """
    if not posting.detail_enriched:
        return False, ""
    if _geo_verdict(posting)[0] != "us":
        return True, "detail_location_not_us"
    is_remote, _reason = _remote_verdict(posting)
    if not is_remote:
        return True, "detail_not_remote"
    age = _age_hours(posting.posted_at, now)
    limit = _max_age_for(posting, overrides)
    if age is not None and _age_exceeded(posting, age, limit):
        return True, "detail_date_outside_window"
    return False, ""


def _date_cells(posting: JobPosting) -> tuple[str, str]:
    """Honest ``(date string, precision string)`` for the spreadsheet."""
    if posting.posted_at is None:
        return "", "unavailable"
    if _platform(posting) == "workday":
        if "explicit" in (posting.date_precision or ""):
            return (
                posting.posted_at.strftime("%Y-%m-%d") + " (posting start date)",
                "day-granularity (Workday explicit posting start date)",
            )
        return (
            posting.posted_at.strftime("%Y-%m-%d") + " (approx)",
            "day-granularity (Workday relative label)",
        )
    return (
        posting.posted_at.strftime("%Y-%m-%d %H:%M UTC"),
        "exact (source publication timestamp)",
    )


# ---------------------------------------------------------------------------
# Workday enrichment
# ---------------------------------------------------------------------------


def _workday_needs_detail(
    posting: JobPosting,
    now: datetime,
    limit: float,
    exclude_lead: bool = False,
    exclude_fellow: bool = False,
) -> bool:
    if not posting.title or not posting.url:
        return False
    if posting.date_kind == "updated":
        return False
    if search_policy.is_excluded_title(
        posting.title, exclude_lead=exclude_lead, exclude_fellow=exclude_fellow
    ):
        return False
    location = (posting.location or "").lower()
    multi_location = bool(re.search(r"\d+\s+locations?", location))
    if not (posting.remote or "remote" in location or multi_location):
        return False
    age = _age_hours(posting.posted_at, now)
    if age is not None and age > limit + 36:  # one day of slack for labels
        return False
    return True


def enrich_workday(
    source: WorkdaySource,
    postings: list[JobPosting],
    now: datetime,
    overrides: dict[str, float],
    max_fetches: int,
    time_budget_seconds: float = 600.0,
    exclude_lead: bool = False,
    exclude_fellow: bool = False,
) -> dict:
    """Fill Workday locations/descriptions/start dates from detail endpoints.

    Multi-location rows ("5 Locations") and security-titled rows are fetched
    first: those are the rows that would otherwise be lost or under-described.
    The request cap and the wall-clock budget keep a run polite and bounded;
    whatever is not enriched is reported, never silently dropped.
    """
    candidates = [
        posting
        for posting in postings
        if _workday_needs_detail(
            posting, now, _max_age_for(posting, overrides), exclude_lead, exclude_fellow
        )
    ]

    # Respect the configured tenant order (NVIDIA first): its extended
    # lookback means detail data matters more there, and a shared request
    # budget must not be silently consumed by a single large tenant.
    tenant_rank: dict[str, int] = {}
    for position, site in enumerate(source.sites):
        tenant_rank.setdefault(site.tenant, position)

    def priority(posting: JobPosting) -> tuple[int, int, int, float]:
        rank = tenant_rank.get((posting.company or "").lower(), 99)
        multi = 0 if re.search(r"\d+\s+locations?", posting.location or "", re.I) else 1
        security = 0 if SECURITY_TITLE_RE.search(posting.title or "") else 1
        posted = posting.posted_at.timestamp() if posting.posted_at else 0.0
        return (rank, multi, security, -posted)

    selected = sorted(candidates, key=priority)[: max(0, max_fetches)]
    descriptions = 0
    locations = 0
    start_dates = 0
    errors: list[str] = []
    attempted = 0
    budget_exhausted = False
    rate_limited = False
    deadline = time.monotonic() + max(1.0, time_budget_seconds)

    for posting in selected:
        if time.monotonic() >= deadline:
            budget_exhausted = True
            break
        attempted += 1
        try:
            detail = source.fetch_detail(posting)
        except Exception as exc:  # noqa: BLE001 - enrichment is best-effort
            errors.append(f"{posting.title[:70]}: {type(exc).__name__}: {exc}")
            # A 429 is the endpoint telling us to stop, not a reason to keep
            # retrying every posting.  Detail data is optional (the facets
            # already establish US-remote eligibility), so stop cleanly.
            if isinstance(exc, job_sources.HTTPError) and getattr(exc, "code", None) == 429:
                rate_limited = True
                break
            continue
        if not detail:
            continue
        WorkdaySource.apply_detail(posting, detail)
        if detail.get("description"):
            descriptions += 1
        if detail.get("locations"):
            locations += 1
        if detail.get("start_date"):
            start_dates += 1
        if attempted % 25 == 0:
            print(
                f"  Workday detail {attempted}/{len(selected)} "
                f"({locations} locations, {start_dates} start dates)",
                flush=True,
            )

    return {
        "candidates_considered": len(candidates),
        "detail_attempted": attempted,
        "detail_cap": max_fetches,
        "time_budget_seconds": time_budget_seconds,
        "budget_exhausted": budget_exhausted,
        "rate_limited": rate_limited,
        "descriptions_filled": descriptions,
        "locations_filled": locations,
        "explicit_start_dates": start_dates,
        "errors": errors,
        "errors_count": len(errors),
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _fetch_sources(sources: list) -> tuple[list[JobPosting], dict[str, int], list[str]]:
    """Fetch platforms concurrently; one failure cannot kill the run."""
    postings: list[JobPosting] = []
    fetched: dict[str, int] = {}
    errors: list[str] = []
    started = time.monotonic()

    with ThreadPoolExecutor(max_workers=len(sources) or 1) as pool:
        futures = {pool.submit(source.fetch, LIMIT_PER_SOURCE): source for source in sources}
        for future in as_completed(futures):
            source = futures[future]
            try:
                rows = future.result()
            except Exception as exc:  # noqa: BLE001
                fetched[source.name] = 0
                errors.append(f"{source.name}: {type(exc).__name__}: {exc}")
                print(f"  {source.name:<11} failed: {exc}", flush=True)
                continue
            fetched[source.name] = len(rows)
            postings.extend(rows)
            print(
                f"  {source.name:<11} {len(rows):>5} rows "
                f"in {time.monotonic() - started:>5.1f}s",
                flush=True,
            )
    return postings, fetched, errors


def _extended_job_entry(
    posting: JobPosting,
    now: datetime,
    overrides: dict[str, float],
) -> dict:
    """One auditable entry for a row admitted by an extended window."""
    return {
        "title": posting.title,
        "company": posting.company,
        "source": posting.source,
        "job_id": posting.job_id,
        "location": posting.location,
        "age_hours": round(_age_hours(posting.posted_at, now) or 0.0, 1),
        "max_age_hours": _max_age_for(posting, overrides),
        "extended_lookback": True,
        "url": posting.url,
    }


def _structured_errors(platforms_report: dict[str, dict]) -> list[dict]:
    """Flatten per-platform request errors into one auditable list."""
    return [
        {"platform": platform, **entry}
        for platform, block in platforms_report.items()
        for entry in block.get("errors", [])
    ]


def _health_rows(stats: dict[str, SourceStats]) -> list[dict]:
    order = ["workday", "greenhouse", "lever", "ashby"]
    rows = []
    for platform in order:
        entry = stats.get(platform)
        if entry is None:
            continue
        rows.append(
            {
                "source": platform,
                "status": entry.status,
                "attempted": entry.attempted_targets,
                "discovered": entry.discovered,
                "parsed": entry.parsed,
                "saved": entry.saved,
                "errors": len(entry.errors),
                "skipped": len(entry.targets_skipped),
                "error_summary": entry.errors[:3],
                "coverage_ratio": entry.coverage_ratio,
                "truncated": entry.truncated,
                "truncation_reason": entry.truncation_reason,
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Verified fresh search: US-remote-only, seniority-filtered "
            "postings. Default window is 72h; NVIDIA uses a 14-day lookback."
        )
    )
    parser.add_argument(
        "--exclude-titles",
        default="",
        help="Extra comma-separated title words to exclude (shared policy always applies)",
    )
    parser.add_argument(
        "--allow-international",
        action="store_true",
        help="Skip the US-remote-only geographic filter (not recommended)",
    )
    parser.add_argument(
        "--nvidia-max-age-hours",
        type=float,
        default=None,
        help="Override NVIDIA's extended lookback (default: 336 hours / 14 days)",
    )
    parser.add_argument(
        "--no-extended-lookback",
        action="store_true",
        help="Disable employer-specific extended windows; use 72h everywhere",
    )
    parser.add_argument(
        "--workday-pages",
        type=int,
        default=None,
        help="Maximum Workday pages per tenant (default: from settings, 25)",
    )
    parser.add_argument(
        "--workday-detail-cap",
        type=int,
        default=None,
        help="Maximum Workday detail requests per run (default: from settings, 140)",
    )
    parser.add_argument(
        "--workday-detail-budget",
        type=float,
        default=None,
        help="Seconds allowed for Workday detail enrichment (default: from settings, 480)",
    )
    parser.add_argument(
        "--relevance-mode",
        choices=("off", "shadow", "enforce"),
        default=None,
        help=(
            "Security-title relevance gate. shadow (default) tags rows without "
            "dropping them; enforce rejects irrelevant roles."
        ),
    )
    args = parser.parse_args()

    extra_excludes = {
        w.strip().lower() for w in args.exclude_titles.split(",") if w.strip()
    }
    us_only = not args.allow_international

    settings = get_settings()
    settings.ensure_directories()
    output_dir = settings.resolved_data_dir / "exports"
    now = datetime.now(timezone.utc)

    overrides = dict(settings.age_overrides)
    if args.no_extended_lookback:
        overrides = {"nvidia": WINDOW_HOURS}
    elif args.nvidia_max_age_hours is not None:
        overrides["nvidia"] = float(args.nvidia_max_age_hours)
    workday_pages = args.workday_pages or settings.workday_max_pages
    detail_cap = args.workday_detail_cap or settings.workday_max_detail_fetches
    detail_budget = (
        args.workday_detail_budget or settings.workday_detail_budget_seconds
    )
    relevance_mode = (args.relevance_mode or settings.relevance_mode_normalized).strip().lower()
    if relevance_mode not in {"off", "shadow", "enforce"}:
        relevance_mode = "shadow"
    exclude_lead = bool(settings.exclude_lead_titles)
    exclude_fellow = bool(settings.exclude_fellow_titles)

    workday_source = WorkdaySource(
        sites=settings.workday_board_list,
        max_pages=workday_pages,
        page_size=settings.workday_page_size,
        use_facets=settings.workday_use_facets,
        max_age_by_tenant={
            site.tenant.lower(): search_policy.max_age_hours_for(
                f"workday:{site.tenant}", site.tenant, overrides
            )
            for site in (
                job_sources.WorkdaySite.parse(label)
                for label in settings.workday_board_list
            )
            if site is not None
        },
        max_age_hours=WINDOW_HOURS,
        time_budget_seconds=settings.workday_time_budget_seconds,
    )
    sources = [
        GreenhouseSource(boards=settings.greenhouse_board_list),
        LeverSource(companies=settings.lever_board_list),
        AshbySource(companies=settings.ashby_board_list),
        workday_source,
    ]

    REQUEST_LOG.install()
    print(
        f"Window: standard <= {WINDOW_HOURS:.0f}h | "
        f"per-employer overrides: {overrides or 'none'} | US-only: {us_only}"
    )
    print(
        "Seniority exclusions: "
        + ", ".join(sorted(set(search_policy.EXCLUDED_TITLE_TERMS) | extra_excludes))
    )

    postings, platform_fetched, fetch_errors = _fetch_sources(sources)
    for label, tenant_stats in workday_source.stats.items():
        flags = []
        if tenant_stats.us_remote_facet:
            flags.append("US+Remote facet")
        if tenant_stats.budget_exhausted:
            flags.append("time budget reached")
        if tenant_stats.stopped_on_age:
            flags.append("stopped at stale page")
        print(
            f"  {label:<20} {tenant_stats.raw_rows}/{tenant_stats.total_reported} rows, "
            f"{tenant_stats.pages} pages, {tenant_stats.requests_failed} failures"
            + (f" [{', '.join(flags)}]" if flags else ""),
            flush=True,
        )
    funnel = Funnel(fetched=len(postings))

    # ---- Per-source audit skeleton -------------------------------------
    per_source: dict[str, SourceStats] = {}
    for source in sources:
        platform = source.name
        stats = SourceStats(platform=platform)
        stats.targets_skipped = list(getattr(source, "targets_skipped", []) or [])
        stats.apply_request_log(REQUEST_LOG)
        if isinstance(source, WorkdaySource):
            stats.pages = sum(s.pages for s in source.stats.values())
            stats.total_reported = sum(s.total_reported for s in source.stats.values())
            raw = sum(s.raw_rows for s in source.stats.values())
            if stats.total_reported:
                stats.coverage_ratio = round(raw / stats.total_reported, 3)
            if (
                stats.total_reported
                and raw < stats.total_reported
                and stats.pages >= workday_pages
            ):
                stats.truncated = True
                stats.truncation_reason = (
                    f"Workday page cap {workday_pages} reached: "
                    f"{raw} of {stats.total_reported} rows"
                )
            elif any(s.budget_exhausted for s in source.stats.values()):
                stats.truncated = True
                stats.truncation_reason = "Workday time budget reached"
        elif reason := _platform_truncation_reason(
            platform, platform_fetched.get(platform, 0)
        ):
            stats.truncated = True
            stats.truncation_reason = reason
        per_source[platform] = stats

    # ---- Filtering ------------------------------------------------------
    kept: list[JobPosting] = []
    by_job_id: dict[tuple[str, str], JobPosting] = {}
    by_url: dict[str, JobPosting] = {}
    by_company_title_location: dict[tuple[str, str, str], JobPosting] = {}
    board_discovered: dict[str, int] = {}
    board_kept: dict[str, int] = {}

    def merge(existing: JobPosting, incoming: JobPosting) -> None:
        """Keep the richer fields when two exports describe the same job.

        Two rows with different, non-empty source job ids are never merged:
        they are distinct requisitions even when the title and coarse
        location text match.
        """
        a = (existing.job_id or "").strip().lower()
        b = (incoming.job_id or "").strip().lower()
        if a and b and a != b:
            return
        if not existing.description and incoming.description:
            existing.description = incoming.description
        if incoming.date_precision.startswith("day") and not existing.date_precision.startswith("day"):
            existing.posted_at = incoming.posted_at
            existing.date_precision = incoming.date_precision
            existing.date_label = incoming.date_label or existing.date_label
        if re.search(r"\d+\s+locations?", existing.location or "", re.I):
            if incoming.location and not re.search(r"\d+\s+locations?", incoming.location, re.I):
                existing.location = incoming.location
        if not existing.employment_type and incoming.employment_type:
            existing.employment_type = incoming.employment_type

    for posting in postings:
        platform = _platform(posting)
        stats = per_source.get(platform)
        if stats is not None:
            stats.discovered += 1
        board_discovered[posting.source] = board_discovered.get(posting.source, 0) + 1

        rel_verdict, rel_reason = search_policy.relevance_verdict(
            posting.title, posting.department
        )
        posting.relevance = rel_verdict
        posting.relevance_reason = rel_reason

        def reject(bucket: str, field_name: str) -> None:
            setattr(funnel, field_name, getattr(funnel, field_name) + 1)
            funnel.record(bucket, posting)
            funnel.tag_security(bucket, rel_verdict)
            if stats is not None:
                stats.reject(bucket)

        if not posting.title or not posting.url:
            reject("skipped_no_title_or_url", "no_title_or_url")
            continue

        # Relevance gate: immediately after the title/URL check and before
        # geography.  Shadow mode tags and counts; it never drops a row.
        if relevance_mode != "off" and rel_verdict == "irrelevant":
            if relevance_mode == "enforce":
                reject("irrelevant_role", "irrelevant_role")
                continue
            funnel.irrelevant_role_shadow += 1
            funnel.record("irrelevant_role_shadow", posting)

        if posting.posted_at is None:
            reject("skipped_no_date_at_all", "no_date")
            continue

        # Clock skew in a feed: treat as just posted.
        if posting.posted_at > now + timedelta(minutes=5):
            posting.posted_at = now

        if posting.date_kind == "updated":
            reject("skipped_only_last_updated_date", "no_publication_date")
            continue

        funnel.parsed += 1
        if stats is not None:
            stats.parsed += 1

        # Filter order mirrors the published funnel: geography, remote,
        # seniority, then age, then dedupe. Buckets are disjoint because
        # each rejected posting stops at its first failing stage.
        if us_only:
            verdict, _reason = _geo_verdict(posting)
            if verdict == "not_us":
                reject("skipped_non_us_remote", "not_us")
                continue
            if verdict == "unverified":
                reject("skipped_geo_unverified", "geo_unverified")
                continue

        is_remote, reason = _remote_verdict(posting)
        if not is_remote:
            if reason == "hybrid":
                reject("skipped_hybrid", "hybrid")
            else:
                reject("skipped_not_remote", "not_remote")
            continue

        if _seniority_excluded(posting.title, extra_excludes, exclude_lead, exclude_fellow):
            reject("skipped_excluded_seniority", "seniority")
            continue

        age = _age_hours(posting.posted_at, now)
        limit = _max_age_for(posting, overrides)
        if age is not None and _age_exceeded(posting, age, limit):
            reject("skipped_older_than_window", "too_old")
            if "explicit" in (posting.date_precision or ""):
                funnel.start_date_conflict += 1
            continue

        existing, tier = _dedupe_existing(
            posting,
            by_job_id,
            by_url,
            by_company_title_location,
            funnel.dedupe_tiers,
        )
        if existing is not None:
            funnel.dedupe_tiers[tier] = funnel.dedupe_tiers.get(tier, 0) + 1
            reject("duplicates_removed", "duplicates")
            merge(existing, posting)
            continue

        _dedupe_remember(
            posting, by_job_id, by_url, by_company_title_location
        )
        kept.append(posting)
        board_kept[posting.source] = board_kept.get(posting.source, 0) + 1

    # ---- Workday detail enrichment (kept rows only) ---------------------
    # Facet-verified rows are already eligible, so detail data is a display
    # and date-precision improvement, not an eligibility requirement.
    # Enriching only survivors keeps the request budget on rows that will
    # actually be exported, which matters when Workday throttles details.
    enrichment = enrich_workday(
        workday_source,
        [p for p in kept if _platform(p) == "workday"],
        now,
        overrides,
        detail_cap,
        time_budget_seconds=detail_budget,
        exclude_lead=exclude_lead,
        exclude_fellow=exclude_fellow,
    )
    fetch_errors.extend(enrichment.get("errors", []))
    print(
        "Workday detail: "
        f"{enrichment['detail_attempted']}/{enrichment['candidates_considered']} "
        f"fetched | {enrichment['locations_filled']} locations | "
        f"{enrichment['explicit_start_dates']} start dates | "
        f"{enrichment['errors_count']} errors"
        + (" | rate limited, stopped" if enrichment["rate_limited"] else "")
        + (" | time budget reached" if enrichment["budget_exhausted"] else ""),
        flush=True,
    )

    # Detail data can disqualify a row the list row looked fine for: the
    # real location list may include a non-US country, or the explicit
    # posting date may fall outside the row's window.  Re-validate rather
    # than export a row the rules would reject.
    survivors: list[JobPosting] = []
    for posting in kept:
        disqualified, why = (False, "")
        if _platform(posting) == "workday":
            disqualified, why = _detail_disqualifies(posting, now, overrides)
        if disqualified:
            funnel.detail_rejected += 1
            funnel.tag_security("skipped_detail_invalid", posting.relevance or "irrelevant")
            if why == "detail_not_remote":
                funnel.detail_not_remote += 1
                funnel.record("skipped_detail_not_remote", posting)
                stats = per_source.get("workday")
                if stats is not None:
                    stats.reject("skipped_detail_not_remote")
            else:
                stats = per_source.get("workday")
                if stats is not None:
                    stats.reject("skipped_detail_invalid")
            continue
        survivors.append(posting)
    kept = survivors

    for stats in per_source.values():
        stats.apply_request_log(REQUEST_LOG)

    # Recompute per-board kept counts from the final list: detail
    # re-validation can remove rows that were counted when appended.
    board_kept = {}
    for posting in kept:
        board_kept[posting.source] = board_kept.get(posting.source, 0) + 1

    funnel.kept = len(kept)
    kept.sort(key=lambda p: p.posted_at or now, reverse=True)

    for posting in kept:
        age = _age_hours(posting.posted_at, now) or 0.0
        posting.extended_lookback = search_policy.is_extended_lookback(
            posting.source, posting.company, age, overrides
        )
        stats = per_source.get(_platform(posting))
        if stats is not None:
            stats.saved += 1
            if posting.extended_lookback:
                stats.extended += 1

    extended_count = sum(1 for p in kept if p.extended_lookback)
    funnel.extended = extended_count
    fresh_count = len(kept) - extended_count

    # ---- CSV ------------------------------------------------------------
    csv_path = output_dir / f"verified_remote_72h_{now.strftime('%Y-%m-%d_%H%M')}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for posting in kept:
            date_str, precision = _date_cells(posting)
            description = posting.description[:DESCRIPTION_CAP]
            if len(posting.description) > DESCRIPTION_CAP:
                description += " …[truncated — full text at the application URL]"
            age = _age_hours(posting.posted_at, now)
            writer.writerow([
                posting.title,
                posting.company,
                posting.location,
                (
                    "US (source facet + detail)"
                    if posting.geo_country == "US" and posting.detail_enriched
                    else "US (source facet)"
                    if posting.geo_country == "US"
                    else "US (location text)"
                ),
                _remote_label(posting),
                date_str,
                precision,
                posting.source,
                posting.employment_type,
                _format_salary(posting),
                description,
                posting.url if posting.url.startswith("http") else f"https://{posting.url}",
                posting.job_id,
                "yes" if posting.extended_lookback else "",
                f"{age:.1f}" if age is not None else "",
                posting.date_label,
                posting.relevance,
            ])

    with open(csv_path, encoding="utf-8-sig") as handle:
        csv_row_count = max(0, sum(1 for _ in csv.reader(handle)) - 1)
    assert csv_row_count == funnel.kept, "CSV row count does not match validated set"

    seen_store = SeenStore(output_dir / "seen_jobs.json")
    seen_store.mark(kept)

    # ---- JSON audit report ---------------------------------------------
    platforms_report: dict[str, dict] = {}
    for platform in ("ashby", "greenhouse", "lever", "workday"):
        ok_targets, failed_targets = REQUEST_LOG.targets(platform)
        requests = REQUEST_LOG.summary(platform)
        platforms_report[platform] = {
            "requests_ok": requests["requests_ok"],
            "requests_failed": requests["requests_failed"],
            "targets_responded": ok_targets,
            "targets_failed": failed_targets,
            "targets_skipped_rate_limited": list(
                getattr(per_source.get(platform), "targets_skipped", [])
            ),
            "postings_fetched": platform_fetched.get(platform, 0),
            "reachable": platform_fetched.get(platform, 0) > 0 or bool(ok_targets),
            "status": per_source[platform].status if platform in per_source else "not_configured",
            "errors": REQUEST_LOG.errors_for(platform),
        }

    workday_tenants = {
        label: stats.as_dict() for label, stats in workday_source.stats.items()
    }
    source_health = _health_rows(per_source)

    # Ordered funnel: each bucket is disjoint, so subtract cumulatively.
    after_parse = funnel.fetched - funnel.no_title_or_url - funnel.no_date
    after_relevance = after_parse - funnel.irrelevant_role
    after_date = after_relevance - funnel.no_publication_date
    after_geo = after_date - funnel.not_us - funnel.geo_unverified
    after_remote = after_geo - funnel.not_remote - funnel.hybrid
    after_seniority = after_remote - funnel.seniority
    after_age = after_seniority - funnel.too_old
    after_dedupe = after_age - funnel.duplicates
    after_detail = after_dedupe - funnel.detail_rejected
    exclusion_funnel = [
        {"stage": "Discovered", "count": funnel.fetched, "measure": "remaining"},
        {"stage": "Parsed", "count": after_parse, "measure": "remaining"},
        {"stage": "Relevance Validated", "count": after_relevance, "measure": "remaining"},
        {"stage": "Date Validated", "count": after_date, "measure": "remaining"},
        {"stage": "Geography Validated", "count": after_geo, "measure": "remaining"},
        {"stage": "Remote Validated", "count": after_remote, "measure": "remaining"},
        {"stage": "Seniority Validated", "count": after_seniority, "measure": "remaining"},
        {"stage": "Age Validated", "count": after_age, "measure": "remaining"},
        {"stage": "Deduplicated", "count": after_dedupe, "measure": "remaining"},
        {"stage": "Detail Verified", "count": after_detail, "measure": "remaining"},
        {"stage": "Saved", "count": funnel.kept, "measure": "remaining"},
    ]

    # Rejected-count view of the same funnel.  This is the one to read when
    # asking "how many jobs did this rule lose?", which remaining counts hide.
    rejection_funnel = [
        {"stage": "No title or URL", "rejected": funnel.no_title_or_url},
        {"stage": "No date", "rejected": funnel.no_date},
        {"stage": "Only last-updated date", "rejected": funnel.no_publication_date},
        {"stage": "Irrelevant role", "rejected": funnel.irrelevant_role},
        {"stage": "Non-US", "rejected": funnel.not_us},
        {"stage": "Geography unverified", "rejected": funnel.geo_unverified},
        {"stage": "Hybrid", "rejected": funnel.hybrid},
        {"stage": "Not remote", "rejected": funnel.not_remote},
        {"stage": "Seniority", "rejected": funnel.seniority},
        {"stage": "Older than window", "rejected": funnel.too_old},
        {"stage": "Duplicate", "rejected": funnel.duplicates},
        {"stage": "Detail re-validation", "rejected": funnel.detail_rejected},
    ]

    rejected_total = (
        funnel.no_title_or_url
        + funnel.no_date
        + funnel.no_publication_date
        + funnel.not_us
        + funnel.geo_unverified
        + funnel.not_remote
        + funnel.hybrid
        + funnel.seniority
        + funnel.too_old
        + funnel.duplicates
        + funnel.detail_rejected
        + funnel.irrelevant_role
    )
    funnel_unaccounted = funnel.fetched - rejected_total - funnel.kept
    funnel_reconciled = funnel_unaccounted == 0

    # ---- Per-board section ----------------------------------------------
    board_index: dict[tuple[str, str], dict] = {}
    for entry in REQUEST_LOG.entries:
        key = (entry.platform, entry.target)
        row = board_index.setdefault(
            key,
            {
                "platform": entry.platform,
                "board": entry.target,
                "requests_ok": 0,
                "requests_failed": 0,
                "skipped": False,
            },
        )
        if entry.ok:
            row["requests_ok"] += 1
        else:
            row["requests_failed"] += 1
    for name, stats in per_source.items():
        for target in stats.targets_skipped:
            row = board_index.setdefault(
                (name, target),
                {
                    "platform": name,
                    "board": target,
                    "requests_ok": 0,
                    "requests_failed": 0,
                    "skipped": False,
                },
            )
            row["skipped"] = True
    boards: list[dict] = []
    for (platform, target), row in sorted(board_index.items()):
        label = f"{platform}:{target}"
        row["discovered"] = board_discovered.get(label, 0)
        row["kept"] = board_kept.get(label, 0)
        row["errors"] = row["requests_failed"]
        if row["skipped"]:
            row["status"] = "skipped_rate_limited"
        elif row["requests_ok"] == 0 and row["requests_failed"]:
            row["status"] = "failed"
        else:
            row["status"] = "ok"
        boards.append(row)

    run_metadata = {
        "anchor_now_utc": now.isoformat(),
        "timezone": "UTC",
        "default_max_age_hours": WINDOW_HOURS,
        "per_employer_overrides": dict(overrides),
        "relevance_mode": relevance_mode,
        "exclude_lead_titles": exclude_lead,
        "exclude_fellow_titles": exclude_fellow,
        "regex_hash": _regex_hash(),
    }

    relevance_counts = {
        "strong": 0,
        "weak": 0,
        "irrelevant": 0,
        "would_be_rejected_shadow": funnel.irrelevant_role_shadow,
        "rejected_enforced": funnel.irrelevant_role,
    }
    for posting in kept:
        relevance_counts[posting.relevance or "irrelevant"] += 1

    limitations = [
        "Seniority filtering is title-based (word-boundary match on the full title); seniority hints "
        "that appear only in a description body are not scanned.",
        "Geography is default-deny and strict: any recognized non-US country/region in the location "
        "rejects the row, even when the US is also listed. Ambiguous locations need explicit US "
        "eligibility in the description.",
        "Greenhouse's public board API exposes first_published; boards that omit it are excluded "
        f"({funnel.no_publication_date} excluded this run) because a fresh edit is not a fresh posting.",
        "Workday list rows expose only coarse relative labels; the explicit detail startDate wins when "
        "the detail request succeeds. Where it fails, the relative label is used conservatively.",
        f"Workday detail enrichment was capped at {detail_cap} requests and "
        f"{detail_budget:.0f}s this run, after filtering: {enrichment['detail_attempted']} of "
        f"{enrichment['candidates_considered']} kept rows were fetched"
        + (" (time budget reached)." if enrichment["budget_exhausted"] else ".")
        + (
            f" {funnel.detail_rejected} enriched rows were then rejected because the real "
            "location list or explicit posting date disqualified them."
            if funnel.detail_rejected
            else ""
        ),
        "Coverage is limited to the boards/companies configured in settings (greenhouse: "
        f"{len(settings.greenhouse_board_list)}, lever: {len(settings.lever_board_list)}, ashby: "
        f"{len(settings.ashby_board_list)}, workday: {len(settings.workday_board_list)}) — not an "
        "exhaustive scan of every company on each platform.",
        f"Workday scanned up to {workday_pages} pages per tenant with US+Remote facets when available "
        f"and a {settings.workday_time_budget_seconds}s wall-clock budget per tenant; postings beyond "
        "that depth are not seen.",
        "Security relevance is a title/department rule (strong/weak/irrelevant); the description body "
        f"is not scanned. Current mode: {relevance_mode}."
        + (
            " Irrelevant titles are counted but kept (shadow)."
            if relevance_mode == "shadow"
            else " Irrelevant titles are rejected (enforce)."
            if relevance_mode == "enforce"
            else " Relevance is not applied (off)."
        ),
        "A listing's continued availability is not re-verified; the board trusts the last export.",
    ]
    limitations.extend(fetch_errors)

    structured_errors = _structured_errors(platforms_report)

    report = {
        "schema_version": 2,
        "ran_at_utc": now.isoformat(),
        "run_metadata": run_metadata,
        "window": {
            "default_max_age_hours": WINDOW_HOURS,
            "per_employer_overrides": overrides,
            "cutoff_utc": (now - timedelta(hours=WINDOW_HOURS)).isoformat(),
            "note": "source-native publication date required; employer overrides may extend the window",
        },
        "age_policy": {
            "default_max_age_hours": WINDOW_HOURS,
            "fresh_window_hours": search_policy.FRESH_WINDOW_HOURS,
            "per_employer_overrides": overrides,
            "extended_lookback_enabled": any(
                float(hours) > search_policy.FRESH_WINDOW_HOURS
                for hours in overrides.values()
            ),
            "buckets": ["fresh", "extended", "archived", "unknown"],
        },
        "filters_applied": {
            "remote": "fully remote only (hybrid/on-site excluded; structured workplaceType wins)",
            "geography": "strict US-only, default-deny"
            if us_only
            else "no geographic filter (--allow-international)",
            "seniority_exclude_terms": sorted(
                set(search_policy.EXCLUDED_TITLE_TERMS) | extra_excludes
            ),
            "relevance_mode": relevance_mode,
            "relevance_rule": "negative title wins; strong title; security department; weak title",
        },
        "platforms": platforms_report,
        "source_health": source_health,
        "totals": {
            "discovered": funnel.fetched,
            "parsed": funnel.parsed,
            "saved": funnel.kept,
            "fresh": fresh_count,
            "extended_lookback": extended_count,
            "hidden_by_age": funnel.too_old,
            "archived": funnel.too_old,
        },
        # Auditable list of every row that only survived because of an
        # employer-specific window, so the extended flag is traceable in the
        # JSON report as well as the CSV and the dashboard.
        "extended_lookback_jobs": [
            _extended_job_entry(posting, now, overrides)
            for posting in kept
            if posting.extended_lookback
        ],
        "funnel": {
            "fetched_total": funnel.fetched,
            "parsed": funnel.parsed,
            "skipped_no_title_or_url": funnel.no_title_or_url,
            "skipped_no_date_at_all": funnel.no_date,
            "skipped_only_last_updated_date": funnel.no_publication_date,
            "skipped_older_than_window": funnel.too_old,
            "skipped_older_than_72h": funnel.too_old,
            "skipped_not_remote": funnel.not_remote,
            "skipped_hybrid": funnel.hybrid,
            "skipped_excluded_seniority": funnel.seniority,
            "skipped_non_us_remote": funnel.not_us,
            "skipped_geo_unverified": funnel.geo_unverified,
            "duplicates_removed": funnel.duplicates,
            "skipped_detail_invalid": funnel.detail_rejected,
            "skipped_detail_not_remote": funnel.detail_not_remote,
            "skipped_workday_start_date_conflict": funnel.start_date_conflict,
            "skipped_irrelevant_role": funnel.irrelevant_role,
            "irrelevant_role_shadow": funnel.irrelevant_role_shadow,
            "kept_unique_remote_in_window": funnel.kept,
        },
        "exclusion_funnel": exclusion_funnel,
        "rejection_funnel": rejection_funnel,
        "funnel_reconciled": funnel_reconciled,
        "funnel_unaccounted": funnel_unaccounted,
        "security_funnel": funnel.security_funnel,
        "dedupe_tiers": funnel.dedupe_tiers,
        "boards": boards,
        "relevance": relevance_counts,
        "workday_detail_enrichment": enrichment,
        "workday_tenants": workday_tenants,
        "per_source": {name: stats.as_dict() for name, stats in per_source.items()},
        "excluded_examples": funnel.examples,
        "per_source_kept": {
            name: stats.saved for name, stats in per_source.items() if stats.saved
        },
        "final_unique_count": funnel.kept,
        "csv_row_count_verified": csv_row_count,
        "csv_path": str(csv_path),
        "errors": fetch_errors,
        "structured_errors": structured_errors,
        "limitations": limitations,
    }
    report_path = output_dir / f"fresh_search_report_{now.strftime('%Y-%m-%d_%H%M')}.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # ---- Console summary ------------------------------------------------
    print("--- Source health ---")
    for row in source_health:
        print(
            f"  {row['source']:<10} {row['status']:<13} "
            f"discovered {row['discovered']:>4} | parsed {row['parsed']:>4} | "
            f"saved {row['saved']:>3} | errors {row['errors']}"
        )
    if fetch_errors:
        for error in fetch_errors[:10]:
            print(f"  error: {error}")
    print("--- Exclusion funnel ---")
    for stage in exclusion_funnel:
        print(f"  {stage['stage']:<22} {stage['count']}")
    print(
        f"  fresh <=72h: {fresh_count} | extended (NVIDIA): {extended_count} | "
        f"hidden by age: {funnel.too_old}"
    )
    print(
        f"  Workday details: {enrichment['descriptions_filled']} descriptions, "
        f"{enrichment['explicit_start_dates']} explicit start dates"
    )
    print("--- Relevance ---")
    print(
        f"  mode: {relevance_mode} | kept strong {relevance_counts['strong']}, "
        f"weak {relevance_counts['weak']}, irrelevant {relevance_counts['irrelevant']} | "
        f"shadow would-reject {funnel.irrelevant_role_shadow} | "
        f"enforced reject {funnel.irrelevant_role}"
    )
    if not funnel_reconciled:
        print(
            f"  WARNING: funnel does not reconcile: {funnel_unaccounted} rows "
            "unaccounted for (discovered - rejections - kept)."
        )
    print(f"CSV saved to: {csv_path}")
    print(f"Audit report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
