"""Import structured job listings from a local JSON file.

Accepted shapes: a list of job objects, or an object with ``jobs`` /
``postings`` / ``data`` holding that list.  Required fields are company and
title; a URL or a stable job id is needed for de-duplication.  Invalid rows are
reported and skipped rather than guessed at.
"""

from __future__ import annotations

import json
from typing import Any

from backend.providers.ats.base import as_bool, clean_html, parse_datetime, salary_text, slugify
from backend.providers.importing import (
    ImportBatch,
    ImportIssue,
    JobImportProvider,
    fingerprint_for,
    normalize_url,
    validate_public_job_url,
)
from backend.providers.job_sources import JobPosting


def _text(row: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _list_text(row: dict[str, Any], *keys: str) -> list[str]:
    for key in keys:
        value = row.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, str):
            return [item.strip() for item in value.replace(";", ",").split(",") if item.strip()]
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()]
    return []


def _salary(row: dict[str, Any]) -> str:
    explicit = _text(row, "salary", "salary_range", "compensation", "pay")
    if explicit:
        return salary_text(explicit)
    minimum = row.get("salary_min")
    maximum = row.get("salary_max")
    if minimum not in (None, "") or maximum not in (None, ""):
        span = f"{minimum or ''}-{maximum or ''}".strip("-")
        currency = str(row.get("salary_currency") or "").strip()
        period = str(row.get("salary_period") or "").strip()
        return " ".join(part for part in (currency, span, period) if part)[:500]
    return ""


def _workplace(row: dict[str, Any]) -> tuple[bool, str]:
    workplace = _text(row, "workplace_type", "workplace", "work_mode").lower()
    remote_value = row.get("remote")
    if remote_value is None and workplace:
        remote_value = "remote" in workplace
    remote = as_bool(remote_value)
    if not workplace:
        if remote:
            workplace = "remote"
        elif "hybrid" in _text(row, "location").lower():
            workplace = "hybrid"
    return remote, workplace


def row_to_posting(row: dict[str, Any]) -> tuple[JobPosting | None, list[ImportIssue]]:
    """Convert one JSON object, returning readable issues for bad fields."""
    source = _text(row, "source", "provider") or "local_json"
    company = _text(row, "company", "employer", "company_name", "organization")
    title = _text(row, "title", "role", "position", "job_title")
    if not company or not title:
        return None, [
            ImportIssue(
                source,
                _text(row, "url", "link"),
                "missing_fields",
                "A job needs both a company and a title; row skipped.",
            )
        ]

    issues: list[ImportIssue] = []
    raw_url = _text(row, "url", "apply_url", "link", "application_url")
    url = ""
    if raw_url:
        try:
            url = validate_public_job_url(raw_url)
        except ValueError as exc:
            return None, [ImportIssue(source, raw_url, "invalid_url", str(exc))]

    job_id = _text(row, "job_id", "id", "source_job_id", "ats_job_id", "requisition_id")
    if not url and not job_id:
        return None, [
            ImportIssue(
                source,
                "",
                "missing_identity",
                "A job needs a URL or a stable job id; row skipped.",
            )
        ]

    posted_raw = _text(row, "posted_at", "date_posted", "posted", "date", "published_at")
    posted_at = parse_datetime(posted_raw)
    if posted_raw and posted_at is None:
        issues.append(
            ImportIssue(
                source,
                posted_raw,
                "invalid_date",
                "The posting date could not be parsed; it was stored as unknown.",
            )
        )

    description = _text(row, "description", "description_text", "summary", "details")
    if "<" in description:
        description = clean_html(description, 20000)

    remote, workplace = _workplace(row)
    date_kind = _text(row, "date_kind") or "posted"
    if date_kind not in {"posted", "updated"}:
        date_kind = "posted"

    posting = JobPosting(
        source=source,
        title=title,
        company=company,
        url=url,
        location=_text(row, "location", "locations", "city"),
        remote=remote,
        posted_at=posted_at,
        date_kind=date_kind,
        description=description,
        tags=_list_text(row, "tags", "skills"),
        job_id=job_id or normalize_url(url),
        employment_type=_text(row, "employment_type", "job_type", "type"),
        workplace_type=workplace,
        salary_min=None,
        salary_max=None,
        salary_text=_salary(row),
        required_qualifications=_text(
            row, "required_qualifications", "requirements", "qualifications"
        ),
        preferred_qualifications=_text(
            row, "preferred_qualifications", "preferred", "nice_to_have"
        ),
        department=_text(row, "department", "team"),
        date_label=_text(row, "date_label"),
        date_precision=_text(row, "date_precision"),
    )
    return posting, issues


class LocalJsonProvider(JobImportProvider):
    """Parse an uploaded JSON document into normalized postings."""

    name = "local_json"

    def load(self, payload: Any) -> ImportBatch:
        batch = ImportBatch(source=self.name)
        if isinstance(payload, dict):
            rows = payload.get("jobs") or payload.get("postings") or payload.get("data")
        else:
            rows = payload
        if not isinstance(rows, list):
            batch.issues.append(
                ImportIssue(
                    self.name,
                    "",
                    "invalid_shape",
                    "JSON must be a list of jobs or an object with a jobs list.",
                )
            )
            return batch

        seen: set[str] = set()
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                batch.issues.append(
                    ImportIssue(
                        self.name,
                        f"row {index}",
                        "invalid_row",
                        "Each job must be a JSON object; row skipped.",
                    )
                )
                continue
            posting, issues = row_to_posting(row)
            batch.issues.extend(issues)
            if posting is None:
                continue
            company_slug = slugify(posting.company)
            fingerprint = fingerprint_for(
                posting.source,
                company_slug,
                posting.job_id,
                normalize_url(posting.url),
            )
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            batch.postings.append(posting)
        return batch

    def load_text(self, text: str, filename: str = "jobs.json") -> ImportBatch:
        try:
            payload = json.loads(text)
        except ValueError as exc:
            return ImportBatch(
                source=self.name,
                issues=[
                    ImportIssue(
                        self.name,
                        filename,
                        "invalid_json",
                        f"Could not parse JSON: {exc}",
                    )
                ],
            )
        return self.load(payload)
