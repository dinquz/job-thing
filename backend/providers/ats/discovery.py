"""ATS discovery engine.

Given a company careers URL (or a domain), infer which ATS hosts the board
and the board identifier.  Discovery only reads public pages, checks
``robots.txt`` first, and never bypasses authentication or anti-bot controls.

The engine has two stages:

1. URL/host pattern matching (cheap, deterministic).
2. HTML scan for embedded ATS links/scripts (one request, bounded).

``discover_company`` optionally probes a few conventional careers paths on a
domain.  Those paths are discovery candidates, not guessed API endpoints; a
miss is reported as ``not_found`` rather than fabricated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from .base import CompanyConfig, slugify

# Host/path patterns for public ATS boards.  Order matters: the first match
# wins, and every capture group maps to a board identifier documented by the
# platform.
_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("greenhouse", re.compile(r"(?:job-)?boards(?:-api)?\.greenhouse\.io/(?:v1/boards/)?([^/?#\"'<>\s]+)", re.I), "path"),
    ("lever", re.compile(r"(?:jobs|api)\.lever\.co/(?:v0/postings/)?([^/?#\"'<>\s]+)", re.I), "path"),
    ("ashby", re.compile(r"(?:jobs|api)\.ashbyhq\.com/(?:posting-api/job-board/)?([^/?#\"'<>\s]+)", re.I), "path"),
    ("smartrecruiters", re.compile(r"(?:jobs|api)\.smartrecruiters\.com/(?:v1/companies/)?([^/?#\"'<>\s]+)", re.I), "path"),
    ("workable", re.compile(r"apply\.workable\.com/([^/?#\"'<>\s]+)", re.I), "path"),
    ("workday", re.compile(r"https?://([^/\"'<>\s]+\.myworkdayjobs\.com)/(?:[a-z]{2}-[A-Z]{2}/)?([^/?#\"'<>\s]+)", re.I), "host_site"),
    ("recruitee", re.compile(r"https?://([^./\"'<>\s]+)\.recruitee\.com", re.I), "host"),
    ("bamboohr", re.compile(r"https?://([^./\"'<>\s]+)\.bamboohr\.com", re.I), "host"),
    ("breezy", re.compile(r"https?://([^./\"'<>\s]+)\.breezy\.hr", re.I), "host"),
    ("teamtailor", re.compile(r"https?://([^./\"'<>\s]+)\.teamtailor\.com", re.I), "host"),
    ("personio", re.compile(r"https?://([^./\"'<>\s]+)\.jobs\.personio\.(?:com|de)", re.I), "host"),
    ("pinpoint", re.compile(r"https?://([^./\"'<>\s]+)\.pinpointhq\.com", re.I), "host"),
    ("jazzhr", re.compile(r"https?://([^./\"'<>\s]+)\.applytojob\.com", re.I), "host"),
    ("icims", re.compile(r"https?://careers-([^./\"'<>\s]+)\.icims\.com", re.I), "host"),
    ("jobvite", re.compile(r"https?://jobs\.jobvite\.com/([^/?#\"'<>\s]+)", re.I), "path"),
    ("rippling", re.compile(r"https?://ats\.rippling\.com/([^/?#\"'<>\s]+)", re.I), "path"),
    ("oracle_orc", re.compile(r"https?://([^/\"'<>\s]+)/.*?/sites/(CX_\d+)", re.I), "host_site"),
    ("successfactors", re.compile(r"https?://([^./\"'<>\s]+)\.successfactors\.(?:com|eu)/(?:career|jobs)", re.I), "host"),
]

# Substrings used when scanning arbitrary HTML for an embedded ATS board.
_HTML_HINTS = (
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "jobs.lever.co",
    "jobs.ashbyhq.com",
    "jobs.smartrecruiters.com",
    "apply.workable.com",
    "myworkdayjobs.com",
    "recruitee.com",
    "bamboohr.com/careers",
    "breezy.hr",
    "teamtailor.com",
    ".jobs.personio.",
    "pinpointhq.com",
    "applytojob.com",
    "icims.com",
    "jobs.jobvite.com",
    "ats.rippling.com",
    "oraclecloud.com",
    "successfactors.",
    "paylocity.com",
    "workforcenow.adp.com",
)

_CONVENTIONAL_PATHS = ("/careers", "/jobs", "/careers/jobs", "/company/careers", "/join-us")


@dataclass
class DiscoveryResult:
    company: str
    domain: str = ""
    ats: str = ""
    board: str = ""
    careers_url: str = ""
    confidence: str = "none"  # confirmed / likely / none
    evidence: list[str] = field(default_factory=list)
    notes: str = ""

    @property
    def found(self) -> bool:
        return bool(self.ats and self.board)

    def to_company(self) -> CompanyConfig:
        return CompanyConfig(
            name=self.company,
            domain=self.domain,
            ats=self.ats,
            board=self.board,
            careers_url=self.careers_url,
            confirmed=self.confidence == "confirmed",
            notes=self.notes or "; ".join(self.evidence),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "company": self.company,
            "domain": self.domain,
            "ats": self.ats,
            "board": self.board,
            "careers_url": self.careers_url,
            "confidence": self.confidence,
            "evidence": list(self.evidence),
            "notes": self.notes,
        }


def _match_url(url: str) -> tuple[str, str] | None:
    for ats, pattern, kind in _PATTERNS:
        match = pattern.search(url or "")
        if not match:
            continue
        if kind == "host":
            return ats, match.group(1)
        if kind == "host_site":
            host, site = match.group(1), match.group(2)
            if ats == "workday":
                tenant = host.split(".")[0]
                return ats, f"{tenant}@{host}/{site}"
            return ats, f"{host}@{site}"
        return ats, match.group(1)
    return None


class RobotsPolicy:
    """Small robots.txt cache backed by the shared polite HTTP client."""

    def __init__(self, client) -> None:
        self.client = client
        self._cache: dict[str, RobotFileParser | None] = {}

    def _parser(self, url: str) -> RobotFileParser | None:
        parsed = urlparse(url)
        root = f"{parsed.scheme}://{parsed.netloc}"
        if root in self._cache:
            return self._cache[root]
        parser: RobotFileParser | None = None
        try:
            text = self.client.get_text(f"{root}/robots.txt")
            parser = RobotFileParser()
            parser.parse(text.splitlines())
        except Exception:
            parser = None
        self._cache[root] = parser
        return parser

    def allowed(self, url: str) -> bool:
        parser = self._parser(url)
        if parser is None:
            # No robots.txt (or it could not be read): the page is public.
            return True
        try:
            return parser.can_fetch("jobpuller", url)
        except Exception:
            return True


def detect_url(url: str) -> DiscoveryResult | None:
    match = _match_url(url)
    if not match:
        return None
    ats, board = match
    return DiscoveryResult(
        company="",
        ats=ats,
        board=board,
        careers_url=url,
        confidence="confirmed",
        evidence=[f"URL pattern matched {ats}"],
    )


def detect_html(html_text: str, base_url: str = "") -> DiscoveryResult | None:
    """Scan page HTML for an embedded public ATS board link."""
    lowered = (html_text or "").lower()
    if not any(hint in lowered for hint in _HTML_HINTS):
        return None
    for ats, pattern, kind in _PATTERNS:
        for match in pattern.finditer(html_text or ""):
            candidate = match.group(0)
            if not candidate.startswith("http"):
                scheme = urlparse(base_url).scheme or "https"
                candidate = f"{scheme}://{candidate}"
            if kind == "host":
                board = match.group(1)
            elif kind == "host_site":
                host, site = match.group(1), match.group(2)
                board = (
                    f"{host.split('.')[0]}@{host}/{site}"
                    if ats == "workday"
                    else f"{host}@{site}"
                )
            else:
                board = match.group(1)
            return DiscoveryResult(
                company="",
                ats=ats,
                board=board,
                careers_url=candidate,
                confidence="likely",
                evidence=[f"HTML referenced {candidate}"],
            )
    return None


def discover_url(url: str, client, company: str = "", domain: str = "") -> DiscoveryResult:
    """Discover an ATS from one explicit careers URL."""
    robots = RobotsPolicy(client)
    direct = detect_url(url)
    if direct:
        direct.company = company
        direct.domain = domain or urlparse(url).netloc
        return direct
    if not robots.allowed(url):
        return DiscoveryResult(
            company=company,
            domain=domain or urlparse(url).netloc,
            careers_url=url,
            notes="robots.txt disallows this path; not fetched",
        )
    try:
        html_text = client.get_text(url)
    except Exception as exc:
        return DiscoveryResult(
            company=company,
            domain=domain or urlparse(url).netloc,
            careers_url=url,
            notes=f"fetch failed: {type(exc).__name__}: {exc}",
        )
    found = detect_html(html_text, url)
    if found:
        found.company = company
        found.domain = domain or urlparse(url).netloc
        return found
    return DiscoveryResult(
        company=company,
        domain=domain or urlparse(url).netloc,
        careers_url=url,
        notes="no known ATS signature found on page",
    )


def discover_company(name: str, domain: str, client) -> DiscoveryResult:
    """Probe conventional careers paths on a company domain."""
    host = (domain or "").strip().rstrip("/")
    if host and "://" not in host:
        host = f"https://{host}"
    if not host:
        return DiscoveryResult(company=name, notes="no domain supplied")
    robots = RobotsPolicy(client)
    notes: list[str] = []
    for path in _CONVENTIONAL_PATHS:
        url = f"{host}{path}"
        if not robots.allowed(url):
            notes.append(f"{path}: disallowed by robots.txt")
            continue
        result = discover_url(url, client, company=name, domain=domain)
        if result.found:
            return result
        notes.append(f"{path}: {result.notes or 'no match'}")
    return DiscoveryResult(
        company=name,
        domain=domain,
        notes="; ".join(notes),
    )


def discover_for_company(company: CompanyConfig, client) -> DiscoveryResult:
    """Discover for a configured company, preferring an explicit careers URL."""
    if company.careers_url:
        return discover_url(
            company.careers_url, client, company=company.name, domain=company.domain
        )
    if company.domain:
        return discover_company(company.name, company.domain, client)
    result = DiscoveryResult(company=company.name, notes="no careers_url or domain configured")
    return result


def slug_for(name: str) -> str:
    return slugify(name)
