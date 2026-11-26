"""Generic RSS/Atom job-feed fallback provider."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from typing import Any

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, looks_remote, parse_datetime


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(node: ET.Element, names: set[str]) -> str:
    for child in node:
        if _local(child.tag) in names:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


class RssProvider(AtsProvider):
    ats = "rss"
    URL_TEMPLATE = ""

    def listing_url(self, company: CompanyConfig) -> str:
        if company.board.startswith("http"):
            return company.board
        if company.careers_url:
            return company.careers_url
        if self.URL_TEMPLATE:
            return self.URL_TEMPLATE.format(token=company.board or company.slug)
        raise ValueError(f"no RSS URL configured for {company.name}")

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        url = self.listing_url(company)
        if hasattr(client, "robots_allowed") and not client.robots_allowed(url):
            raise RuntimeError(f"robots.txt disallows {url}")
        xml_text = client.get_text(url)
        root = ET.fromstring(xml_text)
        records: list[JobRecord] = []
        for node in root.iter():
            if _local(node.tag) not in {"item", "entry"}:
                continue
            title = _child_text(node, {"title"})
            link = _child_text(node, {"link"})
            if not link:
                for child in node:
                    if _local(child.tag) == "link" and child.attrib.get("href"):
                        link = child.attrib["href"]
                        break
            if not title:
                continue
            description = _child_text(node, {"description", "summary", "content", "encoded"})
            published = _child_text(node, {"pubdate", "published", "updated", "date"})
            guid = _child_text(node, {"guid", "id"}) or hashlib.sha1(link.encode()).hexdigest()
            records.append(
                JobRecord(
                    company=company.name,
                    company_slug=company.slug,
                    ats=self.ats,
                    ats_job_id=guid,
                    title=title,
                    location="",
                    remote=looks_remote(description, title),
                    department=_child_text(node, {"category"}),
                    employment_type="",
                    posted_at=parse_datetime(published),
                    url=link,
                    apply_url=link,
                    description_text=clean_html(description, 20000),
                    source=f"{self.ats}:{company.board or company.slug}",
                    raw={"title": title, "link": link, "description": description[:5000]},
                )
            )
            if len(records) >= limit:
                break
        return records
