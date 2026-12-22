"""Ashby public job-board adapter."""

from __future__ import annotations

from typing import Any

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from ..http import HttpClient
from .common import DiscoveryAdapterError, optional_string, required_string, title_case_slug


class AshbyAdapter:
    name = "ashby"

    def __init__(self, http: HttpClient, markets: MarketsConfig):
        self.http = http
        self.normalizer = JobNormalizer(markets)
        self.last_errors: list[str] = []
        self.last_complete = True

    def fetch_board(self, slug: str, company: str | None = None) -> list[Job]:
        data = self.http.get_json(
            f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
        )
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise DiscoveryAdapterError("Ashby response is missing a jobs list")
        company_name = optional_string(data.get("organizationName")) or company or title_case_slug(slug)
        jobs: list[Job] = []
        self.last_errors = []
        self.last_complete = True
        for item in data["jobs"]:
            try:
                if not isinstance(item, dict):
                    raise DiscoveryAdapterError("job is not an object")
                if item.get("isListed") is False:
                    continue
                job_id = required_string(str(item.get("id")), "id")
                title = required_string(item.get("title"), "title")
                names = [str(item.get("location") or "")]
                for secondary in item.get("secondaryLocations") or []:
                    if isinstance(secondary, dict) and secondary.get("location"):
                        names.append(str(secondary["location"]))
                location = "; ".join(dict.fromkeys(part for part in names if part))
                compensation = item.get("compensation") if isinstance(item.get("compensation"), dict) else {}
                salary_component = next(
                    (
                        part
                        for part in compensation.get("summaryComponents", [])
                        if isinstance(part, dict)
                        and part.get("compensationType") == "Salary"
                        and part.get("minValue")
                        and "year" in str(part.get("interval", "")).lower()
                    ),
                    None,
                )
                salary = None
                if salary_component:
                    salary = {
                        "min": salary_component["minValue"],
                        "max": salary_component.get("maxValue"),
                        "currency": salary_component.get("currencyCode") or "USD",
                        "period": "year",
                    }
                raw = {
                    "id": f"ashby:{slug}:{job_id}",
                    "source_board": slug,
                    "source_job_id": job_id,
                    "company": company_name,
                    "title": title,
                    "description": item.get("descriptionPlain") or item.get("descriptionHtml") or "",
                    "location": location,
                    "apply_url": optional_string(item.get("applyUrl")) or required_string(item.get("jobUrl"), "jobUrl"),
                    "posting_url": item.get("jobUrl"),
                    "ats_platform": "ashby",
                    "employment_type": item.get("employmentType"),
                    "work_arrangement": "remote" if item.get("isRemote") is True or str(item.get("workplaceType", "")).lower() == "remote" else None,
                    "department": item.get("department"),
                    "posted_at": item.get("publishedAt"),
                    "ashby": item,
                }
                if salary:
                    raw.update({
                        "salary_min": salary["min"],
                        "salary_max": salary["max"],
                        "salary_currency": salary["currency"],
                        "salary_period": salary["period"],
                    })
                jobs.append(self.normalizer.normalize_job(raw, source="ashby", ats_platform="ashby"))
            except (DiscoveryAdapterError, ValueError) as exc:
                self.last_errors.append(str(exc))
        if self.last_errors:
            self.last_complete = False
        return jobs
