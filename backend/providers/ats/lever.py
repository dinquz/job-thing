"""Lever public postings parser."""

from __future__ import annotations

import re
from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, location_text, looks_remote, parse_datetime, salary_text


def _lever_salary(row: dict[str, Any]) -> str:
    text = " ".join(
        str(row.get(key) or "")
        for key in ("descriptionPlain", "additionalPlain", "openingPlain")
    )
    match = re.search(r"\$\s?\d[\d,]*(?:\.\d+)?\s*(?:-|–|to)\s*\$?\s?\d[\d,]*(?:\.\d+)?", text)
    return match.group(0) if match else ""


class LeverProvider(AtsProvider):
    ats = "lever"
    BASE = "https://api.lever.co/v0/postings"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        payload = client.get_json(f"{self.BASE}/{token}?mode=json")
        rows = payload if isinstance(payload, list) else []
        records: list[JobRecord] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("text"):
                continue
            categories = row.get("categories") or {}
            location = location_text(categories.get("location") or categories.get("allLocations"))
            workplace = str(row.get("workplaceType") or "").strip()
            department = "; ".join(
                str(categories.get(key) or "").strip()
                for key in ("team", "department")
                if categories.get(key)
            )
            records.append(
                self.make_record(
                    company,
                    ats_job_id=str(row.get("id") or ""),
                    title=str(row.get("text") or "").strip(),
                    location=location,
                    remote=workplace.lower() == "remote" or looks_remote(location, workplace),
                    department=department,
                    employment_type=str(categories.get("commitment") or "").strip(),
                    posted_at=parse_datetime(row.get("createdAt")),
                    url=str(row.get("hostedUrl") or row.get("applyUrl") or ""),
                    apply_url=str(row.get("applyUrl") or row.get("hostedUrl") or ""),
                    description_text=clean_html(row.get("descriptionPlain") or row.get("description"), 20000),
                    salary=_lever_salary(row),
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
