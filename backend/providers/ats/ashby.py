"""Ashby public job-board parser."""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, location_text, looks_remote, parse_datetime, salary_text


class AshbyProvider(AtsProvider):
    ats = "ashby"
    BASE = "https://api.ashbyhq.com/posting-api/job-board"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        payload = client.get_json(f"{self.BASE}/{token}?includeCompensation=true")
        rows = payload.get("jobs", []) if isinstance(payload, dict) else []
        records: list[JobRecord] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("title") or row.get("isListed") is False:
                continue
            secondary = row.get("secondaryLocations") or []
            locations = [location_text(row.get("location"))]
            locations.extend(
                location_text(item.get("location") if isinstance(item, dict) else item)
                for item in secondary
            )
            location = "; ".join(dict.fromkeys(part for part in locations if part))
            workplace = str(row.get("workplaceType") or "").strip()
            records.append(
                self.make_record(
                    company,
                    ats_job_id=str(row.get("id") or ""),
                    title=str(row.get("title") or "").strip(),
                    location=location,
                    remote=bool(row.get("isRemote")) or workplace.lower() == "remote",
                    department="; ".join(
                        str(row.get(key) or "").strip()
                        for key in ("department", "team")
                        if row.get(key)
                    ),
                    employment_type=str(row.get("employmentType") or "").replace("_", " ").strip(),
                    posted_at=parse_datetime(row.get("publishedAt")),
                    url=str(row.get("jobUrl") or row.get("applyUrl") or ""),
                    apply_url=str(row.get("applyUrl") or row.get("jobUrl") or ""),
                    description_text=clean_html(
                        row.get("descriptionPlain") or row.get("descriptionHtml"), 20000
                    ),
                    salary=salary_text(row.get("compensation")),
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
