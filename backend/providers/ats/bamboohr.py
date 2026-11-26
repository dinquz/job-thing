"""BambooHR public careers-list parser."""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, location_text, looks_remote, parse_datetime


class BambooHrProvider(AtsProvider):
    ats = "bamboohr"
    BASE = "https://{token}.bamboohr.com/careers/list"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        payload = client.get_json(self.BASE.format(token=token))
        rows = payload.get("result", []) if isinstance(payload, dict) else []
        records: list[JobRecord] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("jobOpeningName"):
                continue
            location = location_text(row.get("location") or row.get("atsLocation"))
            job_id = str(row.get("id") or "")
            public_url = f"https://{token}.bamboohr.com/careers/{job_id}"
            records.append(
                self.make_record(
                    company,
                    ats_job_id=job_id,
                    title=str(row.get("jobOpeningName") or "").strip(),
                    location=location,
                    remote=bool(row.get("isRemote")) or looks_remote(location),
                    department=str(row.get("departmentLabel") or "").strip(),
                    employment_type=str(
                        row.get("employmentStatusLabel") or row.get("employmentType") or ""
                    ).strip(),
                    posted_at=parse_datetime(row.get("postedDate") or row.get("datePosted")),
                    url=public_url,
                    apply_url=public_url,
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
