"""Teamtailor public JSON Feed parser."""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, location_text, looks_remote, parse_datetime


class TeamtailorProvider(AtsProvider):
    ats = "teamtailor"
    BASE = "https://{token}.teamtailor.com/jobs.json"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        payload = client.get_json(self.BASE.format(token=token))
        rows = payload.get("items", []) if isinstance(payload, dict) else []
        records: list[JobRecord] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            jobposting = row.get("_jobposting") or {}
            locations = jobposting.get("jobLocation") or []
            location = "; ".join(
                filter(
                    None,
                    (
                        location_text(item.get("address") if isinstance(item, dict) else item)
                        for item in locations
                    ),
                )
            )
            records.append(
                self.make_record(
                    company,
                    ats_job_id=str(
                        (jobposting.get("identifier") or {}).get("value")
                        or row.get("id")
                        or ""
                    ),
                    title=str(row.get("title") or "").strip(),
                    location=location,
                    remote=looks_remote(location, jobposting.get("jobLocationType")),
                    employment_type=str(jobposting.get("employmentType") or "").replace("_", " ").strip(),
                    posted_at=parse_datetime(row.get("date_published") or jobposting.get("datePosted")),
                    url=str(row.get("url") or ""),
                    apply_url=str(row.get("url") or ""),
                    description_text=clean_html(row.get("content_html") or jobposting.get("description"), 20000),
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
