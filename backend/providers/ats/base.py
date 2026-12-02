"""Shared types and helpers for ATS job ingestion.

The ATS layer deliberately mirrors the existing ``JobPosting`` conventions in
``backend.providers.job_sources``: dataclasses for normalized rows, honest
``None`` dates, and no guessed fields.  It adds the persistence-oriented
``JobRecord`` shape required by the sync job.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, ClassVar
from urllib.parse import urlparse


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def slugify(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return text or "company"


def clean_html(value: Any, limit: int = 0) -> str:
    """Reduce HTML/XML-ish content to readable text without third-party deps."""
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] if limit else text


def parse_datetime(value: Any) -> datetime | None:
    """Parse ISO-8601, date-only, or unix-second/millisecond timestamps."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 10_000_000_000:  # milliseconds
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OSError, ValueError, OverflowError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{10,13}", text):
        return parse_datetime(int(text))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    normalized = text.replace("Z", "+00:00")
    normalized = re.sub(r"(\.\d{6})\d+", r"\1", normalized)
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "remote"}


def first(mapping: Any, *keys: str, default: Any = "") -> Any:
    if not isinstance(mapping, dict):
        return default
    for key in keys:
        value = mapping.get(key)
        if value not in (None, ""):
            return value
    return default


def nested(mapping: Any, *path: str, default: Any = "") -> Any:
    current = mapping
    for key in path:
        if not isinstance(current, dict):
            return default
        current = current.get(key)
        if current is None:
            return default
    return current if current not in (None, "") else default


def location_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        parts = [
            value.get("name"),
            value.get("fullLocation"),
            value.get("city"),
            value.get("addressLocality"),
            value.get("region"),
            value.get("state"),
            value.get("addressRegion"),
            value.get("country"),
            value.get("addressCountry"),
        ]
        seen: list[str] = []
        for part in parts:
            if isinstance(part, dict):
                part = part.get("name") or part.get("label") or ""
            text = str(part or "").strip()
            if text and text not in seen:
                seen.append(text)
        return ", ".join(seen)
    if isinstance(value, list):
        return "; ".join(filter(None, (location_text(item) for item in value)))
    return ""


def salary_text(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, str):
        return value.strip()[:500]
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        components = value.get("summaryComponents") or value.get("components")
        if isinstance(components, list):
            parts = []
            for item in components:
                if isinstance(item, dict):
                    parts.append(
                        " ".join(
                            str(item.get(key) or "").strip()
                            for key in ("compensationType", "interval", "currencyCode", "minValue", "maxValue")
                            if item.get(key) not in (None, "")
                        )
                    )
            text = "; ".join(p for p in parts if p)
            if text:
                return text[:500]
        minimum = value.get("min") or value.get("minValue")
        maximum = value.get("max") or value.get("maxValue")
        currency = value.get("currency") or value.get("currencyCode") or ""
        period = value.get("period") or value.get("interval") or ""
        if minimum or maximum:
            span = f"{minimum or ''}-{maximum or ''}".strip("-")
            return " ".join(str(x) for x in (currency, span, period) if x)[:500]
    if isinstance(value, list):
        text = "; ".join(filter(None, (salary_text(item) for item in value)))
        return text[:500]
    return json.dumps(value, ensure_ascii=False)[:500]


def looks_remote(*values: Any) -> bool:
    text = " ".join(str(value or "") for value in values).lower()
    if "hybrid" in text or "on-site" in text or "onsite" in text:
        return False
    return "remote" in text or "telecommut" in text


@dataclass
class JobRecord:
    """One normalized ATS posting, ready for persistence."""

    company: str
    company_slug: str
    ats: str
    ats_job_id: str
    title: str
    location: str = ""
    remote: bool = False
    department: str = ""
    employment_type: str = ""
    posted_at: datetime | None = None
    updated_at: datetime | None = None
    url: str = ""
    apply_url: str = ""
    description_text: str = ""
    salary: str = ""
    required_qualifications: str = ""
    preferred_qualifications: str = ""
    source: str = ""
    fetched_at: datetime = field(default_factory=utcnow)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        identity = f"{self.ats}:{self.company_slug}:{self.ats_job_id}".encode("utf-8")
        return hashlib.sha1(identity).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "company": self.company,
            "company_slug": self.company_slug,
            "ats": self.ats,
            "ats_job_id": self.ats_job_id,
            "title": self.title,
            "location": self.location,
            "remote": self.remote,
            "department": self.department,
            "employment_type": self.employment_type,
            "posted_at": self.posted_at.isoformat() if self.posted_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "url": self.url,
            "apply_url": self.apply_url,
            "description_text": self.description_text,
            "salary": self.salary,
            "required_qualifications": self.required_qualifications,
            "preferred_qualifications": self.preferred_qualifications,
            "fingerprint": self.fingerprint,
            "source": self.source,
            "fetched_at": self.fetched_at.isoformat(),
            "raw": self.raw,
        }


@dataclass
class CompanyConfig:
    """One row from ``companies.yaml``."""

    name: str
    domain: str = ""
    hint: str = ""
    slug: str = ""
    ats: str = ""
    board: str = ""
    careers_url: str = ""
    confirmed: bool = False
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.slug:
            self.slug = slugify(self.name)
        if not self.ats and ":" in self.hint:
            self.ats, _, self.board = self.hint.partition(":")
        elif not self.ats and self.hint and self.hint != "custom":
            self.ats = self.hint.strip()
        if not self.board and self.ats:
            self.board = self.slug

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CompanyConfig":
        known = {"name", "domain", "hint", "slug", "ats", "board", "careers_url", "confirmed", "notes"}
        return cls(
            name=str(data.get("name") or "").strip(),
            domain=str(data.get("domain") or "").strip(),
            hint=str(data.get("hint") or "").strip(),
            slug=str(data.get("slug") or "").strip(),
            ats=str(data.get("ats") or "").strip(),
            board=str(data.get("board") or "").strip(),
            careers_url=str(data.get("careers_url") or "").strip(),
            confirmed=bool(data.get("confirmed")),
            notes=str(data.get("notes") or "").strip(),
            extra={k: v for k, v in data.items() if k not in known},
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"name": self.name, "domain": self.domain}
        if self.hint:
            data["hint"] = self.hint
        if self.slug:
            data["slug"] = self.slug
        if self.ats:
            data["ats"] = self.ats
        if self.board:
            data["board"] = self.board
        if self.careers_url:
            data["careers_url"] = self.careers_url
        if self.confirmed:
            data["confirmed"] = True
        if self.notes:
            data["notes"] = self.notes
        data.update(self.extra)
        return data


class AtsProvider(ABC):
    """Interface every ATS provider implements."""

    ats: ClassVar[str] = ""

    @abstractmethod
    def fetch(
        self,
        company: CompanyConfig,
        client: Any,
        limit: int = 100,
    ) -> list[JobRecord]:
        """Return normalized records. Raise on a failed board; callers isolate it."""

    def make_record(self, company: CompanyConfig, **kwargs: Any) -> JobRecord:
        return JobRecord(
            company=company.name,
            company_slug=company.slug,
            ats=self.ats,
            source=kwargs.pop("source", f"{self.ats}:{company.board or company.slug}"),
            **kwargs,
        )


def board_from_url(url: str) -> str:
    """Best-effort host/path label used in notes."""
    parsed = urlparse(url or "")
    return parsed.netloc or url
