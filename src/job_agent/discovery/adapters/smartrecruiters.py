"""SmartRecruiters public postings adapter."""

from __future__ import annotations

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from ..http import HttpClient
from .common import DiscoveryAdapterError, optional_string, required_string


def _location(item: dict) -> str:
    loc = item.get("location") if isinstance(item.get("location"), dict) else {}
    return (
        optional_string(loc.get("fullLocation"))
        or ", ".join(str(part).strip() for part in (loc.get("city"), loc.get("region"), loc.get("country")) if part)
    )


class SmartRecruitersAdapter:
    name = "smartrecruiters"
    PAGE_SIZE = 100
    MAX_PAGES = 30

    def __init__(self, http: HttpClient, markets: MarketsConfig, max_pages: int | None = None):
        self.http = http
        self.normalizer = JobNormalizer(markets)
        self.max_pages = max_pages or self.MAX_PAGES
        self.last_errors: list[str] = []

    def fetch_board(self, slug: str, company: str | None = None) -> list[Job]:
        jobs: list[Job] = []
        self.last_errors = []
        total = None
        for page in range(self.max_pages):
            data = self.http.get_json(
                f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
                f"?limit={self.PAGE_SIZE}&offset={page * self.PAGE_SIZE}"
            )
            if not isinstance(data, dict) or not isinstance(data.get("content"), list):
                raise DiscoveryAdapterError("SmartRecruiters response is missing a content list")
            total = int(data.get("totalFound") or 0)
            for item in data["content"]:
                try:
                    if not isinstance(item, dict):
                        raise DiscoveryAdapterError("job is not an object")
                    job_id = required_string(str(item.get("id")), "id")
                    title = required_string(item.get("name"), "name")
                    company_name = (
                        optional_string((item.get("company") or {}).get("name"))
                        if isinstance(item.get("company"), dict)
                        else None
                    ) or company or slug
                    loc = item.get("location") if isinstance(item.get("location"), dict) else {}
                    department = item.get("department") if isinstance(item.get("department"), dict) else {}
                    employment = item.get("typeOfEmployment") if isinstance(item.get("typeOfEmployment"), dict) else {}
                    url = f"https://jobs.smartrecruiters.com/{slug}/{job_id}"
                    raw = {
                        "id": f"smartrecruiters:{slug}:{job_id}",
                        "source_job_id": job_id,
                        "company": company_name,
                        "title": title,
                        "description": f"{title} at {company_name}.",
                        "location": _location(item),
                        "apply_url": url,
                        "posting_url": url,
                        "ats_platform": "smartrecruiters",
                        "employment_type": employment.get("label"),
                        "work_arrangement": "remote" if loc.get("remote") is True else None,
                        "department": department.get("label"),
                        "posted_at": item.get("releasedDate"),
                        "smartrecruiters": item,
                    }
                    jobs.append(self.normalizer.normalize_job(raw, source="smartrecruiters", ats_platform="smartrecruiters"))
                except (DiscoveryAdapterError, ValueError) as exc:
                    self.last_errors.append(str(exc))
            if len(data["content"]) < self.PAGE_SIZE or (total and (page + 1) * self.PAGE_SIZE >= total):
                break
        return jobs
