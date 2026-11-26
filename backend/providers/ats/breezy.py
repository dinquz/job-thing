"""Breezy HR public JSON feed parser."""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, location_text, looks_remote, parse_datetime, salary_text


class BreezyProvider(AtsProvider):
    ats = "breezy"
    BASE = "https://{token}.breezy.hr/json"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        payload = client.get_json(self.BASE.format(token=token))
        rows = payload if isinstance(payload, list) else payload.get("jobs", [])
        records: list[JobRecord] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            location = row.get("location") or {}
            location_name = location_text(location)
            records.append(
                self.make_record(
                    company,
                    ats_job_id=str(row.get("id") or row.get("friendly_id") or ""),
                    title=str(row.get("name") or "").strip(),
                    location=location_name,
                    remote=bool(location.get("is_remote")) or looks_remote(location_name),
                    department=str(row.get("department") or "").strip(),
                    employment_type=str((row.get("type") or {}).get("name") or "").strip(),
                    posted_at=parse_datetime(row.get("published_date")),
                    url=str(row.get("url") or ""),
                    apply_url=str(row.get("url") or ""),
                    description_text="",
                    salary=salary_text(row.get("salary")),
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
