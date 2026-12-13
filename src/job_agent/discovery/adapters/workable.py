"""Workable public widget adapter."""

from __future__ import annotations

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from ..http import HttpClient
from .common import DiscoveryAdapterError, optional_string, required_string


class WorkableAdapter:
    name = "workable"

    def __init__(self, http: HttpClient, markets: MarketsConfig):
        self.http = http
        self.normalizer = JobNormalizer(markets)
        self.last_errors: list[str] = []

    def fetch_board(self, slug: str, company: str | None = None) -> list[Job]:
        data = self.http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise DiscoveryAdapterError("Workable response is missing a jobs list")
        company_name = optional_string(data.get("name")) or company or slug
        jobs: list[Job] = []
        self.last_errors = []
        for item in data["jobs"]:
            try:
                if not isinstance(item, dict):
                    raise DiscoveryAdapterError("job is not an object")
                job_id = required_string(str(item.get("shortcode")), "shortcode")
                title = required_string(item.get("title"), "title")
                location = ", ".join(
                    str(part).strip()
                    for part in (item.get("city"), item.get("state"), item.get("country"))
                    if part
                )
                url = optional_string(item.get("url")) or f"https://apply.workable.com/j/{job_id}"
                description = ". ".join(
                    str(part).strip()
                    for part in (item.get("function"), item.get("industry"), item.get("experience"))
                    if part
                )
                raw = {
                    "id": f"workable:{slug}:{job_id}",
                    "source_job_id": job_id,
                    "company": company_name,
                    "title": title,
                    "description": description,
                    "location": location,
                    "apply_url": optional_string(item.get("application_url")) or url,
                    "posting_url": url,
                    "ats_platform": "workable",
                    "employment_type": item.get("employment_type"),
                    "work_arrangement": "remote" if item.get("telecommuting") is True else None,
                    "department": item.get("department"),
                    "posted_at": item.get("published_on"),
                    "workable": item,
                }
                jobs.append(self.normalizer.normalize_job(raw, source="workable", ats_platform="workable"))
            except (DiscoveryAdapterError, ValueError) as exc:
                self.last_errors.append(str(exc))
        return jobs
