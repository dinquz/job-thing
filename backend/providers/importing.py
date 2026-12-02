"""Shared types for job import providers.

The feed providers in :mod:`backend.providers.job_sources` and the ATS
providers in :mod:`backend.providers.ats` predate Milestone 2.  This module
adds the small interface used by the import endpoints (manual URL and local
JSON) while keeping the same normalized :class:`JobPosting` shape.
"""

from __future__ import annotations

import hashlib
import ipaddress
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from backend.providers.job_sources import JobPosting

# Query parameters that only track the click; dropping them lets the same
# posting reached through two campaigns deduplicate by URL.
TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "gh_src",
    "igshid",
    "mc_cid",
    "mc_eid",
    "ref",
    "referrer",
    "source",
    "src",
    "trackingid",
}


def normalize_url(url: str) -> str:
    """Return a stable http(s) URL key, or ``""`` when it is not usable."""
    text = (url or "").strip()
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        return ""
    host = parsed.hostname.lower()
    try:
        port = parsed.port
    except ValueError:
        return ""
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in TRACKING_PARAMS
    ]
    query.sort()
    return urlunsplit((scheme, netloc, path, urlencode(query), ""))


def validate_public_job_url(url: str) -> str:
    """Reject non-http(s), credential-bearing, and local/private targets.

    Importing a URL is a server-side fetch.  Refusing loopback and private
    addresses keeps a pasted URL from turning into a request to the local
    machine or a home router (SSRF), while still allowing normal public job
    pages.
    """
    text = (url or "").strip()
    if not text:
        raise ValueError("A job URL is required")
    try:
        parsed = urlsplit(text)
    except ValueError as exc:
        raise ValueError("The job URL is not valid") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("The job URL must start with http:// or https://")
    if parsed.username or parsed.password:
        raise ValueError("The job URL must not contain credentials")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ValueError("The job URL must point to a public site")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_reserved
            or address.is_multicast
        ):
            raise ValueError("The job URL must point to a public site")
    return text


def fingerprint_for(source: str, company_slug: str, job_id: str, url_key: str) -> str:
    """Stable identity first (source + company + job id), URL fallback second."""
    identity = (
        f"{source}:{company_slug}:{job_id}"
        if job_id
        else f"url:{url_key}"
    )
    return hashlib.sha1(identity.encode("utf-8")).hexdigest()


@dataclass
class ImportIssue:
    """One readable failure from an import, tied to its source/target."""

    source: str
    target: str
    error_type: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "source": self.source,
            "target": self.target,
            "error_type": self.error_type,
            "message": self.message,
        }


@dataclass
class ImportBatch:
    """What one import provider produced."""

    source: str
    postings: list[JobPosting] = field(default_factory=list)
    issues: list[ImportIssue] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.postings and self.issues:
            return "partial"
        if self.postings:
            return "ok"
        return "error"


class JobImportProvider(ABC):
    """Interface for one-off import sources (URL, local JSON, …)."""

    name: str = "import"

    @abstractmethod
    def load(self, *args, **kwargs) -> ImportBatch:
        """Return normalized postings plus readable issues."""
