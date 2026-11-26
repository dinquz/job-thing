"""Oracle Recruiting Cloud (ORC) public requisitions parser."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, looks_remote, parse_datetime


class OracleOrcProvider(AtsProvider):
    ats = "oracle_orc"
    PATH = "/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
    FINDER = "findReqs"

    def _host_site(self, company: CompanyConfig) -> tuple[str, str]:
        board = (company.board or "").strip()
        if "@" in board:
            host, _, site = board.partition("@")
            return host.strip(), site.strip()
        if "/" in board and ".com" in board:
            host, _, site = board.partition("/")
            return host.strip(), site.strip().strip("/")
        parsed = urlparse(company.careers_url or board)
        match = re.search(r"sites/(CX_\d+)", parsed.path or "")
        if parsed.netloc and match:
            return parsed.netloc, match.group(1)
        raise ValueError(
            f"Oracle ORC board not confirmed for {company.name}: need host@CX_n or careers URL"
        )

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        host, site = self._host_site(company)
        records: list[JobRecord] = []
        offset = 0
        page_size = min(max(limit, 1), 40)
        while len(records) < limit:
            url = (
                f"https://{host}{self.PATH}?onlyData=true"
                "&expand=requisitionList.secondaryLocations"
                f"&finder={self.FINDER};siteNumber={site},limit={page_size},offset={offset}"
            )
            payload = client.get_json(url)
            items = payload.get("items", []) if isinstance(payload, dict) else []
            if not items:
                break
            container = items[0] if isinstance(items[0], dict) else {}
            rows = container.get("requisitionList", [])
            if not rows:
                break
            for row in rows:
                if not isinstance(row, dict) or not row.get("Title"):
                    continue
                locations = [str(row.get("PrimaryLocation") or "").strip()]
                for extra in row.get("secondaryLocations") or []:
                    if isinstance(extra, dict) and extra.get("Name"):
                        locations.append(str(extra["Name"]).strip())
                location = "; ".join(dict.fromkeys(part for part in locations if part))
                job_id = str(row.get("Id") or "")
                public_url = (
                    f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{job_id}"
                )
                description = " ".join(
                    filter(
                        None,
                        (
                            clean_html(row.get("ShortDescriptionStr")),
                            clean_html(row.get("ExternalResponsibilitiesStr")),
                            clean_html(row.get("ExternalQualificationsStr")),
                        ),
                    )
                )
                records.append(
                    self.make_record(
                        company,
                        source=f"oracle_orc:{site}",
                        ats_job_id=job_id,
                        title=str(row.get("Title") or "").strip(),
                        location=location,
                        remote=looks_remote(location, row.get("WorkplaceType")),
                        department=str(row.get("Department") or row.get("JobFamily") or "").strip(),
                        employment_type=str(row.get("JobType") or row.get("WorkerType") or "").strip(),
                        posted_at=parse_datetime(row.get("PostedDate")),
                        url=public_url,
                        apply_url=public_url,
                        description_text=description[:20000],
                        raw=row,
                    )
                )
                if len(records) >= limit:
                    break
            total = int(container.get("TotalJobsCount") or 0)
            offset += page_size
            if total and offset >= total:
                break
        return records
