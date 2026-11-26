"""SmartRecruiters public postings parser."""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, location_text, looks_remote, parse_datetime


class SmartRecruitersProvider(AtsProvider):
    ats = "smartrecruiters"
    BASE = "https://api.smartrecruiters.com/v1/companies"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        records: list[JobRecord] = []
        offset = 0
        page_size = min(max(limit, 1), 100)
        while len(records) < limit:
            payload = client.get_json(
                f"{self.BASE}/{token}/postings?limit={page_size}&offset={offset}"
            )
            rows = payload.get("content", []) if isinstance(payload, dict) else []
            if not rows:
                break
            for row in rows:
                if not isinstance(row, dict) or not row.get("name"):
                    continue
                location = row.get("location") or {}
                location_name = location_text(location)
                job_id = str(row.get("id") or "")
                public_url = f"https://jobs.smartrecruiters.com/{token}/{job_id}"
                records.append(
                    self.make_record(
                        company,
                        ats_job_id=job_id,
                        title=str(row.get("name") or "").strip(),
                        location=location_name,
                        remote=bool(location.get("remote")) or looks_remote(location_name),
                        department=str((row.get("department") or {}).get("label") or "").strip(),
                        employment_type=str((row.get("typeOfEmployment") or {}).get("label") or "").strip(),
                        posted_at=parse_datetime(row.get("releasedDate")),
                        url=public_url,
                        apply_url=public_url,
                        raw=row,
                    )
                )
                if len(records) >= limit:
                    break
            total = int(payload.get("totalFound") or 0) if isinstance(payload, dict) else 0
            offset += page_size
            if total and offset >= total:
                break
        return records
