"""LinkedIn-assisted discovery import adapter.

This adapter does not scrape LinkedIn, log in, bypass CAPTCHA or automate a
browser. It accepts records the user has exported or copied from permitted
LinkedIn surfaces and normalizes them for review/manual application.
"""

from __future__ import annotations

from typing import Any

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from .common import DiscoveryAdapterError, required_string


class LinkedInAssistedAdapter:
    name = "linkedin_assisted"

    def __init__(self, records: list[dict[str, Any]], markets: MarketsConfig):
        self.records = records
        self.normalizer = JobNormalizer(markets)
        self.last_errors: list[str] = []

    def fetch_records(self, company: str | None = None) -> list[Job]:
        jobs: list[Job] = []
        self.last_errors = []
        for item in self.records:
            try:
                if not isinstance(item, dict):
                    raise DiscoveryAdapterError("record is not an object")
                source_id = required_string(str(item.get("id") or item.get("job_id")), "id")
                title = required_string(item.get("title"), "title")
                employer = required_string(item.get("company") or company, "company")
                url = required_string(item.get("url") or item.get("apply_url"), "url")
                raw = {
                    "id": f"linkedin_assisted:{source_id}",
                    "source_job_id": source_id,
                    "company": employer,
                    "title": title,
                    "description": item.get("description") or "",
                    "location": item.get("location") or item.get("city") or "",
                    "apply_url": url,
                    "posting_url": url,
                    "ats_platform": "linkedin",
                    "employment_type": item.get("employment_type"),
                    "work_arrangement": item.get("work_arrangement"),
                    "salary_text": item.get("salary") or item.get("salary_text"),
                    "posted_at": item.get("posted_at"),
                    "linkedin_assisted": {"record": item},
                }
                jobs.append(self.normalizer.normalize_job(raw, source="linkedin_assisted", ats_platform="linkedin"))
            except (DiscoveryAdapterError, ValueError) as exc:
                self.last_errors.append(str(exc))
        return jobs
