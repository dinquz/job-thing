"""Recruitee public offers parser."""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, location_text, looks_remote, parse_datetime, salary_text


class RecruiteeProvider(AtsProvider):
    ats = "recruitee"
    BASE = "https://{token}.recruitee.com/api/offers/"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        payload = client.get_json(self.BASE.format(token=token))
        rows = payload.get("offers", []) if isinstance(payload, dict) else []
        records: list[JobRecord] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            locations = row.get("locations") or []
            location = location_text(locations) or str(row.get("location") or "").strip()
            employment = str(row.get("employment_type_code") or "").replace("_", " ").strip()
            records.append(
                self.make_record(
                    company,
                    ats_job_id=str(row.get("id") or row.get("guid") or ""),
                    title=str(row.get("title") or "").strip(),
                    location=location,
                    remote=bool(row.get("remote")) or str(row.get("location") or "").lower() == "remote job",
                    department=str(row.get("department") or "").strip(),
                    employment_type=employment,
                    posted_at=parse_datetime(row.get("published_at") or row.get("created_at")),
                    updated_at=parse_datetime(row.get("updated_at")),
                    url=str(row.get("careers_url") or ""),
                    apply_url=str(row.get("careers_apply_url") or row.get("careers_url") or ""),
                    description_text=clean_html(
                        row.get("description") or row.get("requirements") or row.get("sharing_description"),
                        20000,
                    ),
                    salary=salary_text(row.get("salary")),
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
