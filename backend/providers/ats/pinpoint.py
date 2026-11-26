"""Pinpoint public postings feed parser.

Pinpoint publishes a documented, no-auth JSON feed at
``https://{tenant}.pinpointhq.com/postings.json``.  Verified live against
the Tabby board before this parser was written.
"""

from __future__ import annotations

from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, looks_remote, parse_datetime, salary_text


class PinpointProvider(AtsProvider):
    ats = "pinpoint"
    BASE = "https://{token}.pinpointhq.com/postings.json"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        payload = client.get_json(self.BASE.format(token=token))
        rows = payload.get("data", []) if isinstance(payload, dict) else payload
        records: list[JobRecord] = []
        for row in rows or []:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            job = row.get("job") or {}
            location = row.get("location") or {}
            location_name = ", ".join(
                str(part).strip()
                for part in (location.get("city"), location.get("province"), location.get("name"))
                if part
            )
            workplace = str(row.get("workplace_type") or "").strip()
            salary = ""
            if row.get("compensation_visible") and (
                row.get("compensation_minimum") or row.get("compensation_maximum")
            ):
                salary = salary_text(
                    {
                        "min": row.get("compensation_minimum"),
                        "max": row.get("compensation_maximum"),
                        "currency": row.get("compensation_currency"),
                        "period": row.get("compensation_frequency"),
                    }
                )
            records.append(
                self.make_record(
                    company,
                    ats_job_id=str(row.get("id") or ""),
                    title=str(row.get("title") or "").strip(),
                    location=location_name,
                    remote=workplace.lower() == "remote" or looks_remote(workplace, location_name),
                    department=str((job.get("department") or {}).get("name") or "").strip(),
                    employment_type=str(
                        row.get("employment_type_text") or row.get("employment_type") or ""
                    ).replace("_", " ").strip(),
                    posted_at=parse_datetime(row.get("published_at") or row.get("created_at")),
                    updated_at=parse_datetime(row.get("updated_at")),
                    url=str(row.get("url") or ""),
                    apply_url=str(row.get("url") or ""),
                    description_text=clean_html(
                        " ".join(
                            filter(
                                None,
                                (
                                    row.get("description"),
                                    row.get("key_responsibilities"),
                                    row.get("skills_knowledge_expertise"),
                                ),
                            )
                        ),
                        20000,
                    ),
                    salary=salary,
                    raw=row,
                )
            )
            if len(records) >= limit:
                break
        return records
