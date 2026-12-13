"""Chinese recruitment-platform import adapter.

No scraping, login, CAPTCHA bypass or unofficial API use. The adapter accepts
records the user has exported or obtained through an authorized official API
and normalizes them into the shared Job schema.
"""

from __future__ import annotations

from typing import Any

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from .common import DiscoveryAdapterError, optional_string, required_string


PLATFORMS = {"51job", "boss", "liepin", "lagou", "moka", "beisen"}


class ChinesePlatformImportAdapter:
    name = "chinese_platforms"

    def __init__(self, platform: str, records: list[dict[str, Any]], markets: MarketsConfig):
        if platform not in PLATFORMS:
            raise DiscoveryAdapterError(f"unsupported Chinese platform: {platform}")
        self.platform = platform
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
                    "id": f"china_{self.platform}:{source_id}",
                    "source_job_id": source_id,
                    "company": employer,
                    "title": title,
                    "description": item.get("description") or "",
                    "location": item.get("location") or item.get("city") or "",
                    "apply_url": url,
                    "posting_url": url,
                    "ats_platform": "other",
                    "employment_type": item.get("employment_type"),
                    "work_arrangement": item.get("work_arrangement"),
                    "salary_text": item.get("salary") or item.get("salary_text"),
                    "posted_at": item.get("posted_at"),
                    "chinese_platform": {"platform": self.platform, "record": item},
                }
                jobs.append(self.normalizer.normalize_job(raw, source=f"china_{self.platform}", ats_platform="other"))
            except (DiscoveryAdapterError, ValueError) as exc:
                self.last_errors.append(str(exc))
        return jobs
