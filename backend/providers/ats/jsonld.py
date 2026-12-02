"""Generic JSON-LD JobPosting fallback provider.

Used for Tier-2 platforms whose public pages expose schema.org JobPosting
data but no dedicated parser.  When a listing page has no JSON-LD, the
provider falls back to the site's robots.txt sitemap(s) and parses detail
pages, bounded to a small number of requests.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, location_text, looks_remote, parse_datetime, salary_text


class _ScriptCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_ld = False
        self.buffer: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "script":
            return
        attrs_dict = {key.lower(): (value or "") for key, value in attrs}
        if "ld+json" in attrs_dict.get("type", "").lower():
            self.in_ld = True
            self.buffer = []

    def handle_data(self, data: str) -> None:
        if self.in_ld:
            self.buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self.in_ld:
            self.scripts.append("".join(self.buffer))
            self.in_ld = False


class _AnchorCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.href: str | None = None
        self.text: list[str] = []
        self.anchors: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            self.href = dict(attrs).get("href") or ""
            self.text = []

    def handle_data(self, data: str) -> None:
        if self.href is not None:
            self.text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self.href is not None:
            self.anchors.append((self.href, " ".join(self.text).strip()))
            self.href = None
            self.text = []


def _detail_links(html_text: str, base_url: str) -> list[str]:
    """Collect likely job-detail links from a listing page."""
    parser = _AnchorCollector()
    try:
        parser.feed(html_text or "")
    except Exception:
        return []
    links: list[str] = []
    seen: set[str] = set()
    for href, text in parser.anchors:
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        if absolute in seen or absolute.rstrip("/") == base_url.rstrip("/"):
            continue
        haystack = f"{absolute} {text}".lower()
        if not re.search(r"job|career|position|opening|apply|posting|vacanc", haystack):
            continue
        seen.add(absolute)
        links.append(absolute)
    return links



def extract_jsonld_scripts(html_text: str) -> list[str]:
    parser = _ScriptCollector()
    try:
        parser.feed(html_text or "")
    except Exception:
        return []
    return parser.scripts


def _iter_jobpostings(value: Any):
    if isinstance(value, list):
        for item in value:
            yield from _iter_jobpostings(item)
    elif isinstance(value, dict):
        types = value.get("@type")
        types = types if isinstance(types, list) else [types]
        if any(str(item).lower() == "jobposting" for item in types):
            yield value
        if "@graph" in value:
            yield from _iter_jobpostings(value["@graph"])


def _identifier(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("value") or value.get("name") or "")
    if isinstance(value, list) and value:
        return _identifier(value[0])
    return str(value or "")


def _requirements_text(*values: Any) -> str:
    """Join stated qualification fields without inventing anything."""
    parts: list[str] = []
    for value in values:
        if value in (None, ""):
            continue
        if isinstance(value, list):
            text = "; ".join(
                clean_html(item) if not isinstance(item, str) else item.strip()
                for item in value
            )
        elif isinstance(value, dict):
            text = clean_html(value.get("description") or value.get("name") or value)
        else:
            text = clean_html(value) if "<" in str(value) else str(value).strip()
        text = re.sub(r"\s+", " ", text).strip()
        if text and text not in parts:
            parts.append(text)
    return "; ".join(parts)[:5000]


def _place_text(value: Any) -> str:
    if isinstance(value, list):
        return "; ".join(dict.fromkeys(filter(None, (_place_text(item) for item in value))))
    if isinstance(value, dict):
        address = value.get("address")
        if isinstance(address, dict):
            parts = [
                address.get("addressLocality"),
                address.get("addressRegion"),
                address.get("addressCountry"),
            ]
            text = ", ".join(str(part) for part in parts if part)
            if text:
                return text
        return location_text(value)
    return str(value or "").strip()


def jobposting_to_record(
    data: dict[str, Any],
    company: CompanyConfig,
    base_url: str,
    ats: str,
) -> JobRecord | None:
    title = str(data.get("title") or "").strip()
    if not title:
        return None
    url = str(data.get("url") or data.get("sameAs") or base_url)
    job_id = _identifier(data.get("identifier"))
    if not job_id:
        job_id = re.sub(r"[^a-zA-Z0-9]+", "-", url).strip("-")[-120:]
    location = _place_text(data.get("jobLocation"))
    remote = looks_remote(location, data.get("jobLocationType"))
    employment = data.get("employmentType")
    if isinstance(employment, list):
        employment = ", ".join(str(item) for item in employment)
    org = data.get("hiringOrganization")
    company_name = company.name
    if isinstance(org, dict) and org.get("name"):
        company_name = str(org["name"])
    record = JobRecord(
        company=company_name,
        company_slug=company.slug,
        ats=ats,
        ats_job_id=job_id,
        title=title,
        location=location,
        remote=remote,
        department=str(data.get("occupationalCategory") or data.get("industry") or "").strip(),
        employment_type=str(employment or "").strip(),
        posted_at=parse_datetime(data.get("datePosted")),
        updated_at=parse_datetime(data.get("dateModified")),
        url=url,
        apply_url=url,
        description_text=clean_html(data.get("description"), 20000),
        salary=salary_text(data.get("baseSalary")),
        required_qualifications=_requirements_text(
            data.get("qualifications"),
            data.get("experienceRequirements"),
            data.get("educationRequirements"),
        ),
        preferred_qualifications=_requirements_text(
            data.get("preferredQualifications"),
        ),
        source=f"{ats}:{company.board or company.slug}",
        raw=data,
    )
    return record


class JsonLdProvider(AtsProvider):
    ats = "jsonld"
    URL_TEMPLATE = ""

    def listing_url(self, company: CompanyConfig) -> str:
        if company.board.startswith("http"):
            return company.board
        if company.careers_url:
            return company.careers_url
        if self.URL_TEMPLATE:
            return self.URL_TEMPLATE.format(token=company.board or company.slug)
        raise ValueError(f"no JSON-LD URL configured for {company.name}")

    def fetch(self, company: CompanyConfig, client: Any, limit: int = 100) -> list[JobRecord]:
        listing = self.listing_url(company)
        if hasattr(client, "robots_allowed") and not client.robots_allowed(listing):
            raise RuntimeError(f"robots.txt disallows {listing}")
        html_text = client.get_text(listing)
        records = self._from_html(html_text, company, listing)
        if records:
            return records[:limit]
        # Many boards (JazzHR, iCIMS, Jobvite) put schema.org data only on
        # detail pages, so follow a bounded number of job-looking links.
        for url in _detail_links(html_text, listing)[: max(1, min(limit, 15))]:
            if hasattr(client, "robots_allowed") and not client.robots_allowed(url):
                continue
            try:
                records.extend(self._from_html(client.get_text(url), company, url))
            except Exception:
                continue
            if len(records) >= limit:
                return records[:limit]
        if records:
            return records[:limit]
        return self._from_sitemaps(client, company, listing, limit)

    def _from_html(self, html_text: str, company: CompanyConfig, base_url: str) -> list[JobRecord]:
        records: list[JobRecord] = []
        for script in extract_jsonld_scripts(html_text):
            try:
                payload = json.loads(script, strict=False)
            except (TypeError, ValueError):
                continue
            for item in _iter_jobpostings(payload):
                record = jobposting_to_record(item, company, base_url, self.ats)
                if record:
                    records.append(record)
        return records

    def _sitemap_urls(self, client: Any, base_url: str) -> list[str]:
        parsed = urlparse(base_url)
        root = f"{parsed.scheme}://{parsed.netloc}"
        urls: list[str] = []
        try:
            robots = client.get_text(f"{root}/robots.txt")
            urls.extend(re.findall(r"(?im)^sitemap:\s*(\S+)", robots))
        except Exception:
            pass
        if not urls:
            urls = [f"{root}/sitemap.xml"]
        return list(dict.fromkeys(urls))[:5]

    def _from_sitemaps(self, client: Any, company: CompanyConfig, base_url: str, limit: int) -> list[JobRecord]:
        records: list[JobRecord] = []
        seen: set[str] = set()
        for sitemap in self._sitemap_urls(client, base_url):
            if hasattr(client, "robots_allowed") and not client.robots_allowed(sitemap):
                continue
            try:
                xml_text = client.get_text(sitemap)
                root = ET.fromstring(xml_text)
            except Exception:
                continue
            locations = [
                (node.text or "").strip()
                for node in root.iter()
                if node.tag.endswith("loc") and (node.text or "").strip()
            ]
            candidates = [
                url for url in locations
                if url not in seen and re.search(r"job|career|position|opening", url, re.I)
            ]
            for url in candidates[: max(1, min(limit, 20))]:
                seen.add(url)
                if hasattr(client, "robots_allowed") and not client.robots_allowed(url):
                    continue
                try:
                    records.extend(self._from_html(client.get_text(url), company, url))
                except Exception:
                    continue
                if len(records) >= limit:
                    return records[:limit]
        return records[:limit]
