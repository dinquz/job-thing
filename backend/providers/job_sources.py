"""Job source providers.

Each provider wraps a *public, documented* job API. No provider in this
module bypasses authentication, CAPTCHAs, rate limits, or anti-bot
protections. Sources that require credentials are simply not polled.

All providers return ``JobPosting`` records with a best-effort
``posted_at`` UTC datetime. Callers that need strict recency filtering
(e.g. "posted in the last 24 hours") must drop postings whose
``posted_at`` is ``None``; we never guess a date we do not have.
"""

from __future__ import annotations

import json
import math
import random
import re
import threading
import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen

USER_AGENT = (
    "LocalJobAgent/0.1 (+local personal job search; respectful, low-volume)"
)
DEFAULT_TIMEOUT_SECONDS = 15.0

# Politeness pacing: space requests out with jitter so we behave like a
# considerate human-driven client rather than a burst scraper. This is
# about respectful usage of public APIs, not evading any control.
REQUEST_DELAY_RANGE = (1.5, 3.5)  # seconds between consecutive requests
# Workday is markedly stricter about burst traffic; space its calls further
# apart so a deep paginated scan does not trip 429s.
WORKDAY_REQUEST_DELAY_RANGE = (4.0, 6.5)
MAX_RETRIES = 4  # for transient (429/5xx/network) failures
# Board-list requests fail fast: one throttled board must not sit in a
# 15-60s backoff while dozens of other boards wait behind it.  A failure is
# recorded per board and the run moves on.
LIST_MAX_RETRIES = 1
# After this many consecutive 429s the API is clearly asking us to stop;
# skip the rest of that platform's boards for this run and say so in the audit.
RATE_LIMIT_TRIP_AFTER = 3
_last_request_at_by_host: dict[str, float] = {}
_pace_lock = threading.Lock()
_request_context = threading.local()


def _pace_range() -> tuple[float, float]:
    base = REQUEST_DELAY_RANGE
    if base[1] <= 0:
        return base  # tests explicitly disable pacing
    return getattr(_request_context, "delay_range", base)


@contextmanager
def _workday_pacing():
    """Temporarily widen the request spacing for Workday calls in this thread."""
    previous = getattr(_request_context, "delay_range", None)
    _request_context.delay_range = WORKDAY_REQUEST_DELAY_RANGE
    try:
        yield
    finally:
        if previous is None:
            try:
                del _request_context.delay_range
            except AttributeError:
                pass
        else:
            _request_context.delay_range = previous


def _host_of(url: str) -> str:
    try:
        return urlparse(url).netloc.lower() or "default"
    except ValueError:
        return "default"


def _polite_sleep(url: str = "") -> None:
    """Reserve the next request slot for this host, then sleep until it starts.

    Pacing is per host: a slow Workday scan must not delay Greenhouse or
    Lever requests, which have their own (shorter) spacing.  The reservation
    is made under a lock but the sleep happens outside it, so several
    sources can be in flight concurrently while requests to the *same* host
    stay politely spaced.  This is about respectful usage of public APIs,
    not evading any control.
    """
    host = _host_of(url) if url else "default"
    with _pace_lock:
        low, high = _pace_range()
        last = _last_request_at_by_host.get(host, 0.0)
        elapsed = time.monotonic() - last
        wait = random.uniform(low, high) - elapsed
        if wait <= 0:
            _last_request_at_by_host[host] = time.monotonic()
            return
        _last_request_at_by_host[host] = time.monotonic() + wait
    time.sleep(wait)


def _http_get_json(
    url: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_retries: int | None = None,
) -> Any:
    """Fetch a JSON document over HTTPS with polite pacing and backoff.

    Identifies itself with an honest User-Agent. Transient failures
    (HTTP 429/5xx, network errors) are retried with exponential
    backoff, honoring the server's ``Retry-After`` header when present.
    Permanent failures (4xx) raise immediately.  Optional-enrichment
    callers can pass ``max_retries=1`` so a throttle is not retried.
    """
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    last_error: Exception | None = None
    attempts = max(1, int(max_retries if max_retries is not None else MAX_RETRIES))
    for attempt in range(attempts):
        _polite_sleep(url)
        try:
            with urlopen(request, timeout=timeout) as response:  # noqa: S310 - https-only callers
                payload = response.read().decode("utf-8", errors="replace")
            return json.loads(payload)
        except HTTPError as exc:
            if exc.code < 500 and exc.code != 429:
                raise  # Permanent client error: retrying will not help
            last_error = exc
            if attempt + 1 >= attempts:
                break  # No retry left: never sleep just to raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if retry_after and retry_after.isdigit():
                time.sleep(min(float(retry_after), 60.0))
            else:
                delay = 2**attempt
                if exc.code == 429:
                    delay = max(delay, 15.0 * (attempt + 1))
                time.sleep(min(delay, 60.0))
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt + 1 >= attempts:
                break
            time.sleep(2**attempt)  # 1s, 2s, 4s exponential backoff
    raise last_error  # re-raises the last transient error


def _http_post_json(url: str, body: dict[str, Any], timeout: float = DEFAULT_TIMEOUT_SECONDS) -> Any:
    """POST a JSON body and parse the JSON response.

    Same polite pacing and retry-with-backoff policy as ``_http_get_json``.
    """
    data = json.dumps(body).encode("utf-8")
    request = Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES):
        _polite_sleep(url)
        try:
            with urlopen(request, timeout=timeout) as response:  # noqa: S310 - https-only callers
                payload = response.read().decode("utf-8", errors="replace")
            return json.loads(payload)
        except HTTPError as exc:
            if exc.code < 500 and exc.code != 429:
                raise
            last_error = exc
            if attempt + 1 >= MAX_RETRIES:
                break
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if retry_after and retry_after.isdigit():
                time.sleep(min(float(retry_after), 60.0))
            else:
                delay = 2**attempt
                if exc.code == 429:
                    delay = max(delay, 15.0 * (attempt + 1))
                time.sleep(min(delay, 60.0))
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt + 1 >= MAX_RETRIES:
                break
            time.sleep(2**attempt)
    raise last_error  # re-raises the last transient error


@dataclass
class JobPosting:
    """A single normalized job posting from any source."""

    source: str
    title: str
    company: str
    url: str
    location: str = ""
    remote: bool = False
    posted_at: datetime | None = None
    # What the source's date field actually means: "posted" (first
    # published) or "updated" (last touched). Kept honest per-source.
    date_kind: str = "posted"
    description: str = ""
    tags: list[str] = field(default_factory=list)
    salary_min: float | None = None
    salary_max: float | None = None
    # Source's own salary text when it cannot be reduced to min/max numbers
    # (for example a local JSON ``salary`` string).  Kept verbatim so the
    # matching engine can parse a range without inventing one.
    salary_text: str = ""
    # Qualifications when the source states them. Empty means "not provided".
    required_qualifications: str = ""
    preferred_qualifications: str = ""
    # Source-native identifier (Greenhouse row id, Workday JR-xxxx, …).
    # Preferred stable identity for de-duplication; the canonical URL is
    # the fallback.
    job_id: str = ""
    # Full-time / Part-time / Contract when the source publishes it.
    employment_type: str = ""
    # Structured remote/hybrid/on-site label from the source (Ashby
    # ``workplaceType``, Lever ``workplaceType``). Authoritative when
    # present: several boards set a loose remote flag on hybrid roles.
    workplace_type: str = ""
    # The source's own date text, kept for honest display ("Posted 14 Days
    # Ago") and for the dashboard's "date precision" column.
    date_label: str = ""
    date_precision: str = ""
    # Set when a row is only admissible because of an employer-specific
    # extended lookback (NVIDIA > 72h). Persisted to CSV/JSON and shown in
    # the dashboard.
    extended_lookback: bool = False
    # True once a per-posting detail payload has been merged into this row.
    detail_enriched: bool = False
    # How many results the source said were available for this query.
    source_total: int = 0
    # Country established by a source-side facet (e.g. Workday's own
    # country=US filter) rather than by parsing the location text.  This is
    # what lets a "5 Locations" row qualify for the strict US board without
    # spending a detail request.
    geo_country: str = ""
    # Source-native department/team string when the payload exposes one
    # (Greenhouse departments[].name, Lever categories.team/department,
    # Ashby department/team).  Used only by the title-relevance gate.
    department: str = ""
    # Filled by the exporter: "strong" / "weak" / "irrelevant" plus a short
    # reason.  Persisted to the CSV so the dashboard can sort security roles
    # first without re-deriving the rule.
    relevance: str = ""
    relevance_reason: str = ""


def _parse_datetime(value: Any) -> datetime | None:
    """Best-effort ISO-8601 / unix timestamp parsing. Returns UTC or None."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OSError, ValueError, OverflowError):
            return None
    text = str(value).strip()
    if not text:
        return None
    # Trim fractional seconds to 6 digits for fromisoformat on 3.11+.
    normalized = re.sub(r"(\.\d{6})\d+", r"\1", text)
    normalized = normalized.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _strip_html(markup: str) -> str:
    """Reduce an HTML fragment to plain text for keyword matching."""
    text = re.sub(r"<[^>]+>", " ", markup or "")
    return re.sub(r"\s+", " ", text).strip()


class JobSource(ABC):
    """Interface every job source implements."""

    name: str = "source"

    def __init__(self) -> None:
        # Per-board/per-tenant scan bookkeeping shared by the list-based
        # providers.  The exporter copies these into the audit report so a
        # silently skipped board is visible.
        self.targets_ok: list[str] = []
        self.targets_failed: list[str] = []
        self.targets_skipped: list[str] = []

    @abstractmethod
    def fetch(self, limit: int = 100) -> list[JobPosting]:
        """Return recent postings. Raise nothing: return [] on failure."""

    def _iter_board_payloads(self, targets: list[str], url_for):
        """Yield ``(target, payload)`` per board, failing fast on throttles.

        A 429 on one board does not trigger a long backoff: the board is
        recorded as failed and the scan continues.  ``RATE_LIMIT_TRIP_AFTER``
        consecutive 429s mean the platform is throttling the whole run, so
        the remaining boards are recorded as skipped instead of hammered.
        """
        streak = 0
        for position, target in enumerate(targets):
            url = url_for(target)
            try:
                payload = _http_get_json(url, max_retries=LIST_MAX_RETRIES)
            except Exception as exc:  # noqa: BLE001 - one board is not fatal
                self.targets_failed.append(target)
                if getattr(exc, "code", None) == 429:
                    streak += 1
                    if streak >= RATE_LIMIT_TRIP_AFTER:
                        self.targets_skipped.extend(targets[position + 1:])
                        break
                else:
                    streak = 0
                continue
            streak = 0
            self.targets_ok.append(target)
            yield target, payload

    def scan_summary(self) -> dict[str, Any]:
        """JSON-safe per-board scan bookkeeping for the audit report."""
        return {
            "targets_responded": list(self.targets_ok),
            "targets_failed": list(self.targets_failed),
            "targets_skipped_rate_limited": list(self.targets_skipped),
        }


class ArbeitnowSource(JobSource):
    """Arbeitnow public job board API: https://www.arbeitnow.com/api"""

    name = "arbeitnow"

    BASE_URL = "https://www.arbeitnow.com/api/job-board-api"

    def fetch(self, limit: int = 100) -> list[JobPosting]:
        postings: list[JobPosting] = []
        page = 1
        per_page = 50  # API page size
        while len(postings) < limit and page <= 3:
            payload = _http_get_json(f"{self.BASE_URL}?page={page}")
            rows = payload.get("data", []) if isinstance(payload, dict) else []
            if not rows:
                break
            for row in rows:
                slug = str(row.get("slug") or "")
                postings.append(
                    JobPosting(
                        source=self.name,
                        title=str(row.get("title") or "").strip(),
                        company=str(row.get("company_name") or "").strip(),
                        url=str(row.get("url") or (f"https://www.arbeitnow.com/jobs/{slug}" if slug else "")),
                        location=str(row.get("location") or "").strip(),
                        remote=bool(row.get("remote")),
                        posted_at=_parse_datetime(row.get("created_at")),
                        description=_strip_html(str(row.get("description") or "")),
                        tags=[str(t) for t in (row.get("tags") or []) if t],
                        job_id=slug,
                        employment_type=str(row.get("job_type") or "").replace("_", " ").strip(),
                    )
                )
            page += 1
        return postings[:limit]


class RemoteOKSource(JobSource):
    """RemoteOK public JSON feed: https://remoteok.com/api

    Low-volume personal use with an identifying User-Agent, per their
    published guidance for the API endpoint.
    """

    name = "remoteok"

    URL = "https://remoteok.com/api"

    def fetch(self, limit: int = 100) -> list[JobPosting]:
        payload = _http_get_json(self.URL)
        rows = payload if isinstance(payload, list) else []
        postings: list[JobPosting] = []
        for row in rows:
            if not isinstance(row, dict) or "position" not in row:
                continue  # First element is a legal notice
            salary_min = row.get("salary_min")
            salary_max = row.get("salary_max")
            postings.append(
                JobPosting(
                    source=self.name,
                    title=str(row.get("position") or "").strip(),
                    company=str(row.get("company") or "").strip(),
                    url=str(row.get("url") or "").strip(),
                    location=str(row.get("location") or "").strip(),
                    remote=True,
                    posted_at=_parse_datetime(row.get("date")),
                    description=_strip_html(str(row.get("description") or "")),
                    tags=[str(t) for t in (row.get("tags") or []) if t],
                    salary_min=float(salary_min) if salary_min else None,
                    salary_max=float(salary_max) if salary_max else None,
                    job_id=str(row.get("id") or "").strip(),
                )
            )
            if len(postings) >= limit:
                break
        return postings


class JobicySource(JobSource):
    """Jobicy public remote-jobs API: https://jobicy.com/api/v2"""

    name = "jobicy"

    BASE_URL = "https://jobicy.com/api/v2/remote-jobs"

    def __init__(self, tag: str | None = None) -> None:
        # One optional search tag (e.g. "python"). Kept to a single
        # request so we stay well within polite usage.
        self.tag = tag

    def fetch(self, limit: int = 100) -> list[JobPosting]:
        query = f"count={min(max(limit, 1), 50)}"
        if self.tag:
            query += f"&tag={quote_plus(self.tag)}"
        payload = _http_get_json(f"{self.BASE_URL}?{query}")
        rows = payload.get("jobs", []) if isinstance(payload, dict) else []
        postings: list[JobPosting] = []
        for row in rows[:limit]:
            salary_min, salary_max = self._parse_salary(row.get("salary"))
            postings.append(
                JobPosting(
                    source=self.name,
                    title=str(row.get("jobTitle") or "").strip(),
                    company=str(row.get("companyName") or "").strip(),
                    url=str(row.get("url") or row.get("jobLink") or "").strip(),
                    location=str(row.get("jobGeo") or "").strip(),
                    remote=bool(row.get("remote") or row.get("remote", True)),
                    posted_at=_parse_datetime(row.get("pubDate")),
                    description=_strip_html(str(row.get("jobExcerpt") or "")),
                    tags=[str(t) for t in (row.get("jobLevel") or []) if t]
                    if isinstance(row.get("jobLevel"), list)
                    else [str(row.get("jobLevel"))] if row.get("jobLevel") else [],
                    salary_min=salary_min,
                    salary_max=salary_max,
                    job_id=str(row.get("id") or "").strip(),
                    employment_type=str(row.get("employmentType") or "").replace("-", " ").strip(),
                )
            )
        return postings

    @staticmethod
    def _parse_salary(value: Any) -> tuple[float | None, float | None]:
        if isinstance(value, str) and "-" in value:
            low, _, high = value.partition("-")
            try:
                return float(low.strip().split(" ")[0].replace(",", "")), float(
                    high.strip().split(" ")[0].replace(",", "")
                )
            except ValueError:
                return None, None
        return None, None


class GreenhouseSource(JobSource):
    """Greenhouse public boards API: https://developers.greenhouse.io/

    Companies expose their job boards publicly at
    ``boards-api.greenhouse.io/v1/boards/{board}/jobs``. Boards to watch
    are supplied by the caller; nothing is scraped or bypassed.
    """

    name = "greenhouse"

    BASE_URL = "https://boards-api.greenhouse.io/v1/boards"

    def __init__(self, boards: list[str] | None = None) -> None:
        super().__init__()
        self.boards = [b.strip() for b in (boards or []) if b.strip()]

    def fetch(self, limit: int = 100) -> list[JobPosting]:
        postings: list[JobPosting] = []
        for board, payload in self._iter_board_payloads(
            self.boards,
            lambda name: f"{self.BASE_URL}/{quote_plus(name)}/jobs?content=true",
        ):
            rows = payload.get("jobs", []) if isinstance(payload, dict) else []
            board_postings: list[JobPosting] = []
            for row in rows:
                # ``first_published`` is the true first-publication
                # timestamp; ``updated_at`` is the last edit. Only a
                # first-published date honestly supports "posted within
                # the last N hours" filtering, so prefer it and keep the
                # update date clearly labeled when it is all we have.
                published = _parse_datetime(row.get("first_published"))
                if published is not None:
                    posted_at, date_kind = published, "posted"
                else:
                    posted_at, date_kind = _parse_datetime(row.get("updated_at")), "updated"
                departments = row.get("departments")
                department = "; ".join(
                    str(item.get("name") or "").strip()
                    for item in (departments if isinstance(departments, list) else [])
                    if isinstance(item, dict) and str(item.get("name") or "").strip()
                )
                board_postings.append(
                    JobPosting(
                        source=f"greenhouse:{board}",
                        title=str(row.get("title") or "").strip(),
                        company=str(row.get("company_name") or "").strip() or board.replace("-", " ").title(),
                        url=str(row.get("absolute_url") or "").strip(),
                        location=str((row.get("location") or {}).get("name") or "").strip(),
                        posted_at=posted_at,
                        date_kind=date_kind,
                        description=_strip_html(str(row.get("content") or "")),
                        job_id=str(row.get("id") or "").strip(),
                        department=department,
                    )
                )
            # Greenhouse returns full board history; keep the newest
            # entries per board so one large company cannot crowd out
            # the rest.
            board_postings.sort(
                key=lambda p: p.posted_at or datetime.min.replace(tzinfo=timezone.utc),
                reverse=True,
            )
            postings.extend(board_postings[:limit])
        return postings


class WorkdaySite:
    """One company career site on Workday."""

    def __init__(self, tenant: str, host: str, site: str) -> None:
        self.tenant = tenant
        self.host = host
        self.site = site
        self.label = f"workday:{tenant}"

    @classmethod
    def parse(cls, entry: str) -> "WorkdaySite | None":
        """Parse a ``tenant@host/site`` config entry; None if malformed."""
        entry = entry.strip()
        if "@" not in entry or "/" not in entry:
            return None
        tenant, _, rest = entry.partition("@")
        host, _, site = rest.partition("/")
        tenant, host, site = tenant.strip(), host.strip(), site.strip()
        if not (tenant and host and site):
            return None
        return cls(tenant, host, site)


@dataclass
class WorkdaySiteStats:
    """Per-tenant diagnostics for one Workday fetch."""

    tenant: str
    host: str
    site: str
    queries: int = 0
    pages: int = 0
    requests_ok: int = 0
    requests_failed: int = 0
    raw_rows: int = 0
    total_reported: int = 0
    us_remote_facet: bool = False
    facet_unresolved: bool = False
    stopped_on_age: bool = False
    budget_exhausted: bool = False
    facet_labels: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant": self.tenant,
            "host": self.host,
            "site": self.site,
            "queries": self.queries,
            "pages": self.pages,
            "requests_ok": self.requests_ok,
            "requests_failed": self.requests_failed,
            "raw_rows": self.raw_rows,
            "total_reported": self.total_reported,
            "us_remote_facet": self.us_remote_facet,
            "facet_unresolved": self.facet_unresolved,
            "stopped_on_age": self.stopped_on_age,
            "budget_exhausted": self.budget_exhausted,
            "facets": list(self.facet_labels),
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


def _workday_facet_index(facets: Any) -> dict[str, dict[str, str]]:
    """Flatten Workday's nested facet tree to ``param -> {label: id}``."""
    index: dict[str, dict[str, str]] = {}
    if not isinstance(facets, list):
        return index

    def walk(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            param = str(item.get("facetParameter") or "").strip()
            values = item.get("values")
            if param and isinstance(values, list):
                bucket = index.setdefault(param, {})
                for value in values:
                    if not isinstance(value, dict):
                        continue
                    label = str(value.get("descriptor") or "").strip().lower()
                    facet_id = str(value.get("id") or "").strip()
                    if label and facet_id and "count" in value:
                        bucket.setdefault(label, facet_id)
                walk(values)

    walk(facets)
    return index


def _pick_facet(
    index: dict[str, dict[str, str]],
    labels: set[str],
    param_hint: str,
) -> tuple[str, str] | None:
    """Find ``(facetParameter, facetValueId)`` for the first matching label."""
    for param, values in index.items():
        if param_hint and param_hint not in param.lower():
            continue
        for label, facet_id in values.items():
            if label in labels:
                return param, facet_id
    # Fall back to any facet carrying the label (tenant-specific names).
    for param, values in index.items():
        for label, facet_id in values.items():
            if label in labels:
                return param, facet_id
    return None


class WorkdaySource(JobSource):
    """Workday career sites (``https://{host}/wday/cxs/{tenant}/{site}/jobs``).

    This is the same JSON endpoint the company's public career site calls in
    the browser, fetched at low volume with polite pacing.  Nothing is
    bypassed: no auth, no CAPTCHA, no bot protections on this endpoint.

    Discovery improvements over a naive scan:

    * Reads Workday's own facet tree and, when the tenant exposes it, applies
      ``country = United States`` + ``location type = Remote`` server-side.
      That turns a 2,000-row global feed into the ~360 rows we actually care
      about, so pagination reaches the end instead of stopping in the newest
      400 global postings.
    * Paginates until ``total`` is covered (bounded by ``max_pages`` and a
      wall-clock budget), not blindly for a fixed number of pages.  A failed
      page keeps the pages already collected.  Stale-page early stopping is
      available but off by default: some tenants interleave older rows.
    * Keeps per-tenant request/page/error statistics instead of silently
      swallowing failures.
    * Exposes :meth:`fetch_detail` so the caller can recover the true
      location list, description, employment type, and explicit start date
      for postings whose list row only says ``"5 Locations"``.
    """

    name = "workday"

    PAGE_SIZE = 20
    MAX_PAGES = 3  # bounded volume per site per run

    def __init__(
        self,
        sites: list[str | WorkdaySite],
        max_pages: int | None = None,
        page_size: int | None = None,
        use_facets: bool = True,
        max_age_by_tenant: dict[str, float] | None = None,
        max_age_hours: float = 72.0,
        stop_when_stale: bool = False,
        time_budget_seconds: float = 900.0,
    ) -> None:
        super().__init__()
        parsed: list[WorkdaySite] = []
        for entry in sites:
            if isinstance(entry, WorkdaySite):
                parsed.append(entry)
            else:
                site = WorkdaySite.parse(entry)
                if site:
                    parsed.append(site)
        self.sites = parsed
        # Deeper scans cover feeds whose newest-first order holds more
        # than MAX_PAGES pages of in-window postings (some large tenants
        # post dozens of jobs a day). Defaults to the bounded MAX_PAGES.
        self.max_pages = max_pages or self.MAX_PAGES
        self.page_size = page_size or self.PAGE_SIZE
        self.use_facets = use_facets
        # Per-tenant publication window.  Workday lists newest first, so once
        # an entire page is older than the window (plus a day of slack for
        # day-granular labels) there is nothing left to gain by paging on.
        self.max_age_by_tenant = {
            key.strip().lower(): float(value)
            for key, value in (max_age_by_tenant or {}).items()
        }
        self.max_age_hours = float(max_age_hours)
        # Stale-page stopping is opt-in: Workday feeds are *usually* newest
        # first, but tenants occasionally interleave older rows, so stopping
        # early must not be the default.  A hard time budget is the safe
        # bound instead.
        self.stop_when_stale = stop_when_stale
        self.time_budget_seconds = float(time_budget_seconds)
        self._deadline = 0.0
        self.stats: dict[str, WorkdaySiteStats] = {}
        self.errors: list[str] = []

    # -- list feed --------------------------------------------------------

    def fetch(self, limit: int = 100) -> list[JobPosting]:
        postings: list[JobPosting] = []
        seen: set[str] = set()
        self.stats = {}
        self.errors = []
        pages = min(max(limit // self.page_size, 1), self.max_pages)
        for site in self.sites:
            stats = WorkdaySiteStats(tenant=site.tenant, host=site.host, site=site.site)
            self.stats[site.label] = stats
            # A wall-clock budget keeps a slow/rate-limited tenant from
            # stalling the whole run; partial pages are still returned and
            # the audit reports that the budget ran out.
            self._deadline = time.monotonic() + self.time_budget_seconds
            try:
                site_postings = self._fetch_site(site, pages, stats)
            except Exception as exc:  # noqa: BLE001 - one tenant must not kill the run
                message = f"{site.label}: {type(exc).__name__}: {exc}"
                stats.errors.append(message)
                self.errors.append(message)
                continue
            for posting in site_postings:
                key = posting.url or f"{posting.job_id}|{posting.title}"
                if key in seen:
                    continue
                seen.add(key)
                postings.append(posting)
        postings.sort(
            key=lambda p: p.posted_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        return postings[:limit]

    def _fetch_site(
        self,
        site: WorkdaySite,
        max_pages: int,
        stats: WorkdaySiteStats,
    ) -> list[JobPosting]:
        url = f"https://{site.host}/wday/cxs/{site.tenant}/{site.site}/jobs"

        def request(body: dict[str, Any]) -> dict[str, Any]:
            stats.queries += 1
            try:
                with _workday_pacing():
                    payload = _http_post_json(url, body)
            except Exception as exc:  # noqa: BLE001 - recorded then re-raised
                stats.requests_failed += 1
                stats.errors.append(
                    f"offset={body.get('offset', 0)} page={stats.pages + 1} "
                    f"{type(exc).__name__}: {exc}"
                )
                raise
            stats.requests_ok += 1
            stats.pages += 1
            return payload if isinstance(payload, dict) else {}

        probe = request({"limit": self.page_size, "offset": 0, "appliedFacets": {}})
        probe_rows = probe.get("jobPostings")
        probe_rows = probe_rows if isinstance(probe_rows, list) else []
        total = int(probe.get("total") or 0)
        index = _workday_facet_index(probe.get("facets"))

        applied: dict[str, list[str]] = {}
        if self.use_facets:
            us = _pick_facet(
                index,
                {"united states of america", "united states", "usa", "us"},
                "location",
            )
            remote = _pick_facet(index, {"remote"}, "location")
            if us:
                applied[us[0]] = [us[1]]
                stats.facet_labels.append(f"{us[0]}=US")
            if remote and (not us or remote[0] != us[0]):
                applied[remote[0]] = [remote[1]]
                stats.facet_labels.append(f"{remote[0]}=Remote")

        rows: list[dict[str, Any]] = []
        if applied:
            facet_ok = False
            try:
                first = request({"limit": self.page_size, "offset": 0, "appliedFacets": applied})
                facet_ok = True
            except Exception:  # noqa: BLE001 - fall back to the unfiltered probe
                first = {}
            first_rows = first.get("jobPostings")
            if facet_ok:
                # The tenant accepted the facets: an empty list means it has
                # no matching postings, not that discovery failed.
                rows = list(first_rows) if isinstance(first_rows, list) else []
                total = int(first.get("total") or 0)
                stats.us_remote_facet = True
            else:
                # Keep the probe rows and treat them as unfiltered.  They
                # still carry location text, which the caller filters.
                rows = list(probe_rows)
                applied = {}
                stats.facet_labels = []
        else:
            rows = list(probe_rows)

        stats.facet_unresolved = bool(self.use_facets and not applied)
        if stats.facet_unresolved:
            stats.warnings.append(
                "US and Remote facets were not available; the unfiltered board was scanned"
            )

        stats.total_reported = max(stats.total_reported, total)

        if total > 0:
            needed = math.ceil(total / self.page_size)
        else:
            needed = max_pages
        needed = min(max(needed, 1), max_pages)

        offset = self.page_size
        while len(rows) < needed * self.page_size and offset < needed * self.page_size:
            if time.monotonic() >= self._deadline:
                stats.budget_exhausted = True
                stats.errors.append(
                    f"time budget ({self.time_budget_seconds:.0f}s) reached at "
                    f"offset={offset}; returning {len(rows)} of {total or 'unknown'} rows"
                )
                break
            try:
                payload = request(
                    {"limit": self.page_size, "offset": offset, "appliedFacets": applied}
                )
            except Exception:  # noqa: BLE001 - keep the pages already collected
                break
            page_rows = payload.get("jobPostings")
            page_rows = page_rows if isinstance(page_rows, list) else []
            if not page_rows:
                break
            rows.extend(page_rows)
            if total > 0 and len(rows) >= total:
                break
            if len(page_rows) < self.page_size:
                break
            limit_hours = self.max_age_by_tenant.get(
                site.tenant.lower(), self.max_age_hours
            )
            if self.stop_when_stale and _page_older_than(page_rows, limit_hours):
                stats.stopped_on_age = True
                break
            offset += self.page_size

        stats.raw_rows = len(rows)
        postings: list[JobPosting] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            external_path = str(row.get("externalPath") or "")
            bullet = row.get("bulletFields")
            job_id = ""
            if isinstance(bullet, list) and bullet:
                job_id = str(bullet[0]).strip()
            if not job_id:
                id_match = re.search(r"(JR[-_]?\d+)", external_path, re.IGNORECASE)
                job_id = id_match.group(1) if id_match else ""
            label = str(row.get("postedOn") or "").strip()
            location = str(row.get("locationsText") or "").strip()
            postings.append(
                JobPosting(
                    source=site.label,
                    title=str(row.get("title") or "").strip(),
                    company=site.tenant,
                    url=f"https://{site.host}/{site.site}{external_path}" if external_path else "",
                    location=location,
                    # A US+Remote facet result is remote by construction.
                    # Without facets, fall back to the location text.
                    remote=stats.us_remote_facet or "remote" in location.lower(),
                    workplace_type="remote" if stats.us_remote_facet else "",
                    posted_at=_parse_posted_on(label),
                    date_label=label,
                    date_precision="day (relative Workday label)",
                    description="",
                    job_id=job_id,
                    source_total=stats.total_reported,
                    geo_country="US" if stats.us_remote_facet else "",
                )
            )
        return postings

    # -- per-posting detail ----------------------------------------------

    @staticmethod
    def detail_parts(url: str) -> tuple[str, str, str] | None:
        """Return ``(host, site, externalPath)`` from a Workday posting URL.

        Accepts both the public form ``https://{host}/{site}{path}`` and the
        older locale-prefixed form ``https://{host}/en/{site}{path}``.
        """
        match = re.match(
            r"^https://([^/]+)/(?:[A-Za-z]{2}(?:-[A-Za-z]{2})?/)?([^/]+)/(.+)$",
            (url or "").strip(),
        )
        if not match:
            return None
        return match.group(1), match.group(2), match.group(3)

    def fetch_detail(self, posting: JobPosting) -> dict[str, Any] | None:
        """Fetch one posting's detail payload and normalize the useful bits."""
        parts = self.detail_parts(posting.url)
        if parts is None:
            return None
        host, site, path = parts
        tenant = posting.source.split(":", 1)[1] if ":" in posting.source else site
        with _workday_pacing():
            payload = _http_get_json(
                f"https://{host}/wday/cxs/{tenant}/{site}/{path}", max_retries=1
            )
        info = payload.get("jobPostingInfo") if isinstance(payload, dict) else None
        if not isinstance(info, dict):
            return None

        locations: list[str] = []
        candidates = [info.get("location"), info.get("jobRequisitionLocation")]
        extra = info.get("additionalLocations")
        if isinstance(extra, list):
            candidates.extend(extra)
        for item in candidates:
            if isinstance(item, dict):
                item = item.get("descriptor") or item.get("name") or ""
            text = str(item or "").strip()
            if text and text not in locations:
                locations.append(text)

        country = ""
        country_value = info.get("country")
        if isinstance(country_value, dict):
            country = str(country_value.get("descriptor") or "").strip()
        elif country_value:
            country = str(country_value).strip()

        start_date = _parse_day(info.get("startDate"))
        remote_type = str(info.get("remoteType") or "").strip()
        return {
            "locations": locations,
            "country": country,
            "description": _strip_html(str(info.get("jobDescription") or "")),
            "employment_type": str(info.get("timeType") or "").strip(),
            "start_date": start_date,
            "remote_type": remote_type,
            "title": str(info.get("title") or "").strip(),
        }

    @staticmethod
    def apply_detail(posting: JobPosting, detail: dict[str, Any]) -> None:
        """Copy a normalized detail payload onto a posting."""
        posting.detail_enriched = True
        locations = detail.get("locations") or []
        country = str(detail.get("country") or "").strip()
        if locations:
            posting.location = " | ".join(locations)
        elif country:
            posting.location = country
        description = str(detail.get("description") or "").strip()
        if description:
            posting.description = description
        employment_type = str(detail.get("employment_type") or "").strip()
        if employment_type and not posting.employment_type:
            posting.employment_type = employment_type
        remote_type = str(detail.get("remote_type") or "").strip().lower()
        if remote_type:
            posting.workplace_type = remote_type
            if "remote" in remote_type:
                posting.remote = True
            elif "hybrid" in remote_type or "onsite" in remote_type or "on-site" in remote_type:
                posting.remote = False
        start_date = detail.get("start_date")
        if isinstance(start_date, datetime):
            now = datetime.now(timezone.utc)
            if start_date <= now + timedelta(days=1):
                posting.posted_at = start_date
                posting.date_kind = "posted"
                posting.date_precision = "day (explicit Workday start date)"


def _parse_day(value: Any) -> datetime | None:
    """Parse a Workday ``startDate`` (``2026-11-16``) as UTC midnight."""
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _page_older_than(page_rows: list[dict[str, Any]], hours: float) -> bool:
    """True when every row on a page is older than ``hours``.

    Workday feeds are newest-first and their labels are day-granular, so a
    page where every label is at least N days old marks the end of the
    useful range: no later page can contain an in-window posting.  A single
    "Today"/"Yesterday"/hour label, or an unparseable label, keeps paging.
    """
    if not page_rows:
        return False
    # One extra day of slack for day-granular labels ("Posted 4 Days Ago"
    # can still be ~96h old, which is outside a 72h window either way).
    threshold_days = int(hours // 24) + 1
    for row in page_rows:
        label = str(row.get("postedOn") or "").strip().lower()
        match = re.search(r"(\d+)\s*\+?\s*days?", label)
        if not match:
            return False
        if int(match.group(1)) < threshold_days:
            return False
    return True


def _parse_posted_on(value: Any) -> datetime | None:
    """Parse Workday's relative ``postedOn`` strings, or None.

    "Posted Today" -> now. "Posted N Days Ago" -> now minus N days.
    Unrecognized strings return None so the caller skips them rather than
    guessing. These labels are day-granular: the caller treats them as
    approximate and prefers the explicit ``startDate`` from the detail
    endpoint whenever it is available.
    """
    if not value:
        return None
    text = str(value).strip().lower()
    now = datetime.now(timezone.utc)
    if "today" in text:
        return now
    if "yesterday" in text:
        return now - timedelta(days=1)
    match = re.search(r"(\d+)\s*\+?\s*day", text)
    if match:
        return now - timedelta(days=int(match.group(1)))
    match = re.search(r"(\d+)\s*\+?\s*hour", text)
    if match:
        return now - timedelta(hours=int(match.group(1)))
    return None



class LeverSource(JobSource):
    """Lever public postings API: ``https://api.lever.co/v0/postings/{company}``."""

    name = "lever"

    BASE_URL = "https://api.lever.co/v0/postings"

    def __init__(self, companies: list[str]) -> None:
        super().__init__()
        self.companies = [c.strip().lower() for c in companies if c.strip()]

    def fetch(self, limit: int = 100) -> list[JobPosting]:
        postings: list[JobPosting] = []
        for company, rows in self._iter_board_payloads(
            self.companies,
            lambda slug: f"{self.BASE_URL}/{quote_plus(slug)}?mode=json",
        ):
            if not isinstance(rows, list):
                continue
            for row in rows:
                created = row.get("createdAt")
                posted_at = _parse_datetime(int(created) / 1000.0 if created else None)
                categories = row.get("categories") or {}
                workplace = str(row.get("workplaceType") or "")
                department = "; ".join(
                    str(categories.get(key) or "").strip()
                    for key in ("team", "department")
                    if str(categories.get(key) or "").strip()
                )
                postings.append(
                    JobPosting(
                        source=f"lever:{company}",
                        title=str(row.get("text") or "").strip(),
                        company=company,
                        url=str(row.get("hostedUrl") or row.get("applyUrl") or "").strip(),
                        location=str(categories.get("location") or "").strip(),
                        remote=workplace.lower() == "remote",
                        workplace_type=workplace,
                        posted_at=posted_at,
                        description=_strip_html(str(row.get("descriptionPlain") or "")),
                        tags=[str(categories.get("team") or "")] if categories.get("team") else [],
                        job_id=str(row.get("id") or "").strip(),
                        employment_type=str(categories.get("commitment") or "").strip(),
                        department=department,
                    )
                )
        # Full history per company; keep the newest slice for the caller.
        postings.sort(key=lambda p: p.posted_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return postings[:limit]


class AshbySource(JobSource):
    """Ashby public job-board API: ``https://api.ashbyhq.com/posting-api/job-board/{company}``."""

    name = "ashby"

    BASE_URL = "https://api.ashbyhq.com/posting-api/job-board"

    def __init__(self, companies: list[str]) -> None:
        super().__init__()
        self.companies = [c.strip().lower() for c in companies if c.strip()]

    def fetch(self, limit: int = 100) -> list[JobPosting]:
        postings: list[JobPosting] = []
        for company, payload in self._iter_board_payloads(
            self.companies,
            lambda slug: f"{self.BASE_URL}/{quote_plus(slug)}",
        ):
            rows = payload.get("jobs", []) if isinstance(payload, dict) else []
            for row in rows:
                if not row.get("isListed"):
                    continue  # unlisted roles are not public; skip them
                # ``secondaryLocations`` entries are usually strings, but
                # some boards emit objects ({location, address}); pull the
                # readable name out instead of stringifying the dict.
                secondary_parts: list[str] = []
                for entry in row.get("secondaryLocations") or []:
                    if isinstance(entry, dict):
                        text = str(entry.get("location") or "").strip()
                    else:
                        text = str(entry).strip()
                    if text:
                        secondary_parts.append(text)
                postings.append(
                    JobPosting(
                        source=f"ashby:{company}",
                        title=str(row.get("title") or "").strip(),
                        company=company,
                        url=str(row.get("jobUrl") or row.get("applyUrl") or "").strip(),
                        location="; ".join(
                            x for x in [str(row.get("location") or ""), *secondary_parts] if x
                        ),
                        remote=bool(row.get("isRemote")),
                        workplace_type=str(row.get("workplaceType") or "").strip(),
                        posted_at=_parse_datetime(row.get("publishedAt")),
                        # The public listing API does expose a description
                        # (plain and HTML variants); prefer the plain one.
                        description=str(row.get("descriptionPlain") or "").strip()
                        or _strip_html(str(row.get("descriptionHtml") or "")),
                        tags=[str(row.get("department") or "")] if row.get("department") else [],
                        job_id=str(row.get("id") or "").strip(),
                        employment_type=str(row.get("employmentType") or "").replace("_", " ").strip(),
                        department="; ".join(
                            str(row.get(key) or "").strip()
                            for key in ("department", "team")
                            if str(row.get(key) or "").strip()
                        ),
                    )
                )
        postings.sort(key=lambda p: p.posted_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return postings[:limit]


def default_sources(
    tag: str | None = None,
    greenhouse_boards: list[str] | None = None,
    lever_boards: list[str] | None = None,
    ashby_boards: list[str] | None = None,
    workday_sites: list[str] | None = None,
) -> list[JobSource]:
    """The default provider set: public, key-free, personal-use APIs."""
    return [
        ArbeitnowSource(),
        RemoteOKSource(),
        JobicySource(tag=tag),
        GreenhouseSource(boards=greenhouse_boards or []),
        LeverSource(companies=lever_boards or []),
        AshbySource(companies=ashby_boards or []),
        WorkdaySource(sites=workday_sites or []),
    ]
