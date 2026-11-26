"""Greenhouse public board parser."""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, location_text, looks_remote, parse_datetime


class GreenhouseProvider(AtsProvider):
    ats = "greenhouse"
    BASE = "https://boards-api.greenhouse.io/v1/boards"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        payload = client.get_json(f"{self.BASE}/{token}/jobs?content=true")
        rows = payload.get("jobs", []) if isinstance(payload, dict) else []
        records: list[JobRecord] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            location = location_text(row.get("location"))
            departments = row.get("departments")
            department = "; ".join(
                str(item.get("name") or "").strip()
                for item in (departments if isinstance(departments, list) else [])
                if isinstance(item, dict) and item.get("name")
            )
            posted = parse_datetime(row.get("first_published") or row.get("updated_at"))
            records.append(
                self.make_record(
                    company,
                    ats_job_id=str(row.get("id") or ""),
                    title=str(row.get("title") or "").strip(),
                    location=location,
                    remote=looks_remote(location),
                    department=department,
                    posted_at=posted,
                    updated_at=parse_datetime(row.get("updated_at")),
                    url=str(row.get("absolute_url") or ""),
                    apply_url=str(row.get("absolute_url") or ""),
                    description_text=clean_html(row.get("content"), 20000),
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
