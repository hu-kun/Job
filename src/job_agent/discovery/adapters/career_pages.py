"""Company career-page adapter using public JSON-LD JobPosting data.

This adapter fetches only user-supplied public career-page URLs and reads
structured JSON-LD. It does not crawl links, bypass authentication/CAPTCHA, or
use unauthorized scraping.
"""

from __future__ import annotations

from html.parser import HTMLParser
import hashlib
import json
from typing import Any
from urllib.parse import urljoin

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from ..http import HttpClient
from .common import DiscoveryAdapterError, html_to_text, optional_string, required_string, title_case_slug


class _JsonLdParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks: list[str] = []
        self._inside = False
        self._buffer: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "script":
            return
        attrs = dict(attrs)
        if str(attrs.get("type", "")).lower() == "application/ld+json":
            self._inside = True
            self._buffer = []

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._inside:
            self.blocks.append("".join(self._buffer))
            self._inside = False

    def handle_data(self, data):
        if self._inside:
            self._buffer.append(data)


def _json_ld_objects(html: str) -> list[dict[str, Any]]:
    parser = _JsonLdParser()
    parser.feed(html)
    objects: list[dict[str, Any]] = []
    for block in parser.blocks:
        try:
            value = json.loads(block)
        except json.JSONDecodeError:
            continue
        candidates = value if isinstance(value, list) else [value]
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            graph = candidate.get("@graph")
            if isinstance(graph, list):
                objects.extend(item for item in graph if isinstance(item, dict))
            else:
                objects.append(candidate)
    return objects


def _job_postings(html: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in _json_ld_objects(html):
        types = item.get("@type")
        type_list = types if isinstance(types, list) else [types]
        if any(str(kind).lower() == "jobposting" for kind in type_list):
            out.append(item)
    return out


def _address(item: Any) -> str:
    if isinstance(item, list):
        item = item[0] if item else {}
    if not isinstance(item, dict):
        return ""
    address = item.get("address") if isinstance(item.get("address"), dict) else {}
    country = address.get("addressCountry")
    if isinstance(country, dict):
        country = country.get("name") or country.get("addressCountry")
    return ", ".join(
        str(part).strip()
        for part in (
            address.get("addressLocality"),
            address.get("addressRegion"),
            country,
        )
        if part
    )


def _organization(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("name") or "").strip()
    return str(item or "").strip()


class CareerPageAdapter:
    name = "company_career"

    def __init__(self, http: HttpClient, markets: MarketsConfig):
        self.http = http
        self.normalizer = JobNormalizer(markets)
        self.last_errors: list[str] = []

    def fetch_page(self, page_url: str, company: str | None = None) -> list[Job]:
        html = self.http.get_text(page_url)
        postings = _job_postings(html)
        jobs: list[Job] = []
        self.last_errors = []
        for posting in postings:
            try:
                title = required_string(posting.get("title"), "title")
                description = html_to_text(posting.get("description"))
                organization = _organization(posting.get("hiringOrganization")) or company or ""
                if not organization:
                    raise DiscoveryAdapterError("JobPosting is missing hiringOrganization")
                url = optional_string(posting.get("url")) or page_url
                identifier = posting.get("identifier")
                if isinstance(identifier, dict):
                    source_job_id = optional_string(identifier.get("value"))
                else:
                    source_job_id = optional_string(identifier)
                source_job_id = source_job_id or hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
                employment = posting.get("employmentType")
                if isinstance(employment, list):
                    employment = employment[0] if employment else None
                salary = posting.get("baseSalary") if isinstance(posting.get("baseSalary"), dict) else {}
                value = salary.get("value") if isinstance(salary.get("value"), dict) else {}
                salary_min = value.get("minValue") or value.get("value")
                salary_max = value.get("maxValue") or value.get("value")
                currency = salary.get("currency") or value.get("currency")
                raw = {
                    "id": f"company_career:{title_case_slug(organization)}:{source_job_id}",
                    "source_job_id": source_job_id,
                    "company": organization,
                    "title": title,
                    "description": description,
                    "location": _address(posting.get("jobLocation")),
                    "apply_url": urljoin(page_url, url),
                    "posting_url": urljoin(page_url, url),
                    "ats_platform": "company_career",
                    "employment_type": employment,
                    "work_arrangement": None,
                    "posted_at": posting.get("datePosted"),
                    "required_qualifications": [],
                    "career_page": {"page_url": page_url, "json_ld": posting},
                }
                if salary_min is not None or salary_max is not None:
                    raw.update({
                        "salary_min": salary_min,
                        "salary_max": salary_max,
                        "salary_currency": currency,
                        "salary_period": "year",
                    })
                jobs.append(self.normalizer.normalize_job(raw, source="company_career", ats_platform="company_career"))
            except (DiscoveryAdapterError, ValueError) as exc:
                self.last_errors.append(str(exc))
        return jobs
