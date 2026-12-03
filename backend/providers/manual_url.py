"""Import one job posting from a manually supplied URL.

Only public pages are fetched, robots.txt is honoured, and the page must expose
schema.org ``JobPosting`` data.  If it does not, the import reports a readable
error instead of guessing fields from arbitrary markup.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urljoin

from backend.providers.ats.base import clean_html, looks_remote, parse_datetime, salary_text
from backend.providers.ats.jsonld import (
    _iter_jobpostings,
    _place_text,
    _requirements_text,
    extract_jsonld_scripts,
)
from backend.providers.importing import (
    ImportBatch,
    ImportIssue,
    JobImportProvider,
    normalize_url,
    validate_public_job_url,
)
from backend.providers.job_sources import JobPosting


def _identifier(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("value") or value.get("name") or "")
    if isinstance(value, list) and value:
        return _identifier(value[0])
    return str(value or "")


def jobposting_to_posting(data: dict[str, Any], page_url: str) -> JobPosting | None:
    """Map schema.org JobPosting JSON to the normalized posting shape."""
    title = str(data.get("title") or "").strip()
    organization = data.get("hiringOrganization")
    company = ""
    if isinstance(organization, dict):
        company = str(organization.get("name") or "").strip()
    elif isinstance(organization, str):
        company = organization.strip()
    if not title or not company:
        return None

    raw_url = str(data.get("url") or data.get("sameAs") or page_url).strip()
    url = urljoin(page_url, raw_url)
    job_id = _identifier(data.get("identifier")).strip() or normalize_url(url)
    location = _place_text(data.get("jobLocation"))
    remote = looks_remote(location, data.get("jobLocationType"))

    employment = data.get("employmentType")
    if isinstance(employment, list):
        employment = ", ".join(str(item) for item in employment)

    posted_at = parse_datetime(data.get("datePosted"))
    updated_at = parse_datetime(data.get("dateModified"))
    date_kind = "posted" if posted_at else ("updated" if updated_at else "")

    workplace = ""
    if data.get("jobLocationType"):
        workplace = str(data["jobLocationType"]).strip()
    elif "hybrid" in location.lower():
        workplace = "hybrid"
    elif remote:
        workplace = "remote"

    return JobPosting(
        source="manual_url",
        title=title,
        company=company,
        url=url,
        location=location,
        remote=remote,
        posted_at=posted_at or updated_at,
        date_kind=date_kind,
        description=clean_html(data.get("description"), 20000),
        employment_type=str(employment or "").strip(),
        salary_min=None,
        salary_max=None,
        salary_text=salary_text(data.get("baseSalary")),
        job_id=job_id,
        workplace_type=workplace,
        required_qualifications=_requirements_text(
            data.get("qualifications"),
            data.get("experienceRequirements"),
            data.get("educationRequirements"),
        ),
        preferred_qualifications=_requirements_text(
            data.get("preferredQualifications"),
        ),
    )


class ManualUrlProvider(JobImportProvider):
    """Fetch one public job page and parse its JSON-LD JobPosting."""

    name = "manual_url"

    def load(self, url: str, client: Any) -> ImportBatch:
        batch = ImportBatch(source=self.name)
        try:
            validate_public_job_url(url)
        except ValueError as exc:
            batch.issues.append(
                ImportIssue(self.name, url, "invalid_url", str(exc))
            )
            return batch

        if hasattr(client, "robots_allowed") and not client.robots_allowed(url):
            batch.issues.append(
                ImportIssue(
                    self.name,
                    url,
                    "robots_disallowed",
                    "robots.txt disallows fetching this URL; nothing was imported.",
                )
            )
            return batch

        try:
            html_text = client.get_text(url)
        except Exception as exc:  # noqa: BLE001 - reported, not fatal
            batch.issues.append(
                ImportIssue(
                    self.name,
                    url,
                    type(exc).__name__,
                    f"Could not fetch the job page: {exc}",
                )
            )
            return batch

        for script in extract_jsonld_scripts(html_text):
            try:
                payload = json.loads(script, strict=False)
            except (TypeError, ValueError):
                continue
            for item in _iter_jobpostings(payload):
                posting = jobposting_to_posting(item, url)
                if posting is not None:
                    batch.postings.append(posting)

        if not batch.postings:
            batch.issues.append(
                ImportIssue(
                    self.name,
                    url,
                    "no_jobposting",
                    "The page has no schema.org JobPosting data. "
                    "Fields were not guessed from the page.",
                )
            )
        return batch
