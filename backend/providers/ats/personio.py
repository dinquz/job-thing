"""Personio public XML feed parser."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, looks_remote, parse_datetime, salary_text


def _text(node: ET.Element | None, tag: str) -> str:
    return (node.findtext(tag) or "").strip() if node is not None else ""


class PersonioProvider(AtsProvider):
    ats = "personio"
    BASE = "https://{token}.jobs.personio.de/xml"

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        token = company.board or company.slug
        xml_text = client.get_text(self.BASE.format(token=token))
        root = ET.fromstring(xml_text)
        records: list[JobRecord] = []
        for position in root.findall("position"):
            job_id = _text(position, "id")
            title = _text(position, "name")
            if not job_id or not title:
                continue
            offices = [node.text.strip() for node in position.findall("office") if node.text]
            offices.extend(
                node.text.strip()
                for node in position.findall("additionalOffices/office")
                if node.text
            )
            location = "; ".join(dict.fromkeys(offices))
            description = " ".join(
                clean_html(node.text or "")
                for node in position.findall("jobDescriptions/jobDescription/value")
            )
            salary_info = position.find("salaryInformation")
            salary = ""
            if salary_info is not None:
                salary = salary_text(
                    {
                        "min": _text(salary_info, "min"),
                        "max": _text(salary_info, "max"),
                        "currency": _text(salary_info, "currencyCode"),
                        "period": _text(salary_info, "type"),
                    }
                )
            records.append(
                self.make_record(
                    company,
                    ats_job_id=job_id,
                    title=title,
                    location=location,
                    remote=looks_remote(location),
                    department=_text(position, "department"),
                    employment_type=" ".join(
                        filter(
                            None,
                            (
                                _text(position, "employmentType"),
                                _text(position, "schedule"),
                            ),
                        )
                    ),
                    posted_at=parse_datetime(_text(position, "createdAt")),
                    url=f"https://{token}.jobs.personio.com/job/{job_id}",
                    apply_url=f"https://{token}.jobs.personio.com/job/{job_id}",
                    description_text=description[:20000],
                    salary=salary,
                    raw={"xml": ET.tostring(position, encoding="unicode")},
                )
            )
            if len(records) >= limit:
                break
        return records
