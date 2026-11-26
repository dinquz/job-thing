"""Workable public account jobs parser."""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, location_text, looks_remote, parse_datetime


class WorkableProvider(AtsProvider):
    ats = "workable"
    BASE = "https://apply.workable.com/api/v3/accounts"
    BODY = {"query": "", "location": [], "department": [], "worktype": [], "remote": []}

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        try:
            payload = client.post_json(f"{self.BASE}/{token}/jobs", dict(self.BODY))
        except Exception:
            # Documented fallback shape. The v3 endpoint is the live one for
            # accounts we verified; v1 keeps older boards working.
            payload = client.get_json(
                f"https://apply.workable.com/api/v1/widget/accounts/{token}?details=true"
            )
        rows = payload.get("results", []) if isinstance(payload, dict) else payload.get("jobs", [])
        records: list[JobRecord] = []
        for row in rows or []:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            locations = row.get("locations") or []
            location = "; ".join(
                dict.fromkeys(
                    location_text(item) for item in locations if location_text(item)
                )
            ) or location_text(row.get("location"))
            shortcode = str(row.get("shortcode") or row.get("id") or "")
            public_url = str(row.get("url") or f"https://apply.workable.com/{token}/j/{shortcode}")
            departments = row.get("department")
            if isinstance(departments, list):
                departments = "; ".join(str(item) for item in departments)
            records.append(
                self.make_record(
                    company,
                    ats_job_id=shortcode,
                    title=str(row.get("title") or "").strip(),
                    location=location,
                    remote=bool(row.get("remote")) or str(row.get("workplace") or "").lower() == "remote",
                    department=str(departments or "").strip(),
                    employment_type=str(row.get("type") or "").replace("_", " ").strip(),
                    posted_at=parse_datetime(row.get("published")),
                    updated_at=parse_datetime(row.get("updated_at")),
                    url=public_url,
                    apply_url=public_url,
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
