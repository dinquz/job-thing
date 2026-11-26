"""Workday CXS public jobs parser."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from .base import AtsProvider, CompanyConfig, JobRecord, looks_remote


def _posted_on(value: Any) -> datetime | None:
    text = str(value or "").lower()
    now = datetime.now(timezone.utc)
    if "today" in text:
        return now
    if "yesterday" in text:
        return now - timedelta(days=1)
    match = re.search(r"(\d+)\s*\+?\s*day", text)
    if match:
        return now - timedelta(days=int(match.group(1)))
    match = re.search(r"(\d+)\s*\+?\s*hour", text)
    if match:
        return now - timedelta(hours=int(match.group(1)))
    return None


class WorkdayBoard:
    def __init__(self, tenant: str, host: str, site: str) -> None:
        self.tenant = tenant
        self.host = host
        self.site = site

    @classmethod
    def parse(cls, company: CompanyConfig) -> "WorkdayBoard":
        board = (company.board or "").strip()
        if "@" in board and "/" in board:
            tenant, _, rest = board.partition("@")
            host, _, site = rest.partition("/")
            if tenant and host and site:
                return cls(tenant.strip(), host.strip(), site.strip())
        url = (company.careers_url or board or "").strip()
        parsed = urlparse(url)
        host = parsed.netloc or ""
        site = parsed.path.strip("/").split("/")[0] if parsed.path.strip("/") else ""
        tenant = host.split(".")[0] if host else (company.slug or "")
        if host and site and ".myworkdayjobs.com" in host:
            return cls(tenant, host, site)
        raise ValueError(
            f"Workday board not confirmed for {company.name}: need tenant@host/site or careers URL"
        )


class WorkdayProvider(AtsProvider):
    ats = "workday"
    PAGE_SIZE = 20

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        board = WorkdayBoard.parse(company)
        url = f"https://{board.host}/wday/cxs/{board.tenant}/{board.site}/jobs"
        records: list[JobRecord] = []
        offset = 0
        page_size = min(self.PAGE_SIZE, max(limit, 1))
        while len(records) < limit:
            payload = client.post_json(
                url,
                {"appliedFacets": {}, "limit": page_size, "offset": offset, "searchText": ""},
            )
            rows = payload.get("jobPostings", []) if isinstance(payload, dict) else []
            if not rows:
                break
            for row in rows:
                if not isinstance(row, dict) or not row.get("title"):
                    continue
                path = str(row.get("externalPath") or "")
                bullets = row.get("bulletFields") or []
                job_id = str(bullets[0]).strip() if bullets else ""
                if not job_id:
                    match = re.search(r"(JR[-_]?\d+)", path, re.IGNORECASE)
                    job_id = match.group(1) if match else path
                location = str(row.get("locationsText") or "").strip()
                records.append(
                    self.make_record(
                        company,
                        source=f"workday:{board.tenant}",
                        ats_job_id=job_id,
                        title=str(row.get("title") or "").strip(),
                        location=location,
                        remote=looks_remote(location),
                        posted_at=_posted_on(row.get("postedOn")),
                        url=f"https://{board.host}/en/{board.site}{path}" if path else "",
                        apply_url=f"https://{board.host}/en/{board.site}{path}" if path else "",
                        raw=row,
                    )
                )
                if len(records) >= limit:
                    break
            offset += page_size
            total = int(payload.get("total") or 0) if isinstance(payload, dict) else 0
            if total and offset >= total:
                break
        return records
