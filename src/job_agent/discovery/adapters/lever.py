"""Lever public postings adapter."""

from __future__ import annotations

from typing import Any

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from ..http import DiscoveryNotFoundError, HttpClient
from .common import DiscoveryAdapterError, html_to_text, optional_string, required_string, title_case_slug


def _lever_text(item: dict[str, Any]) -> str:
    parts: list[str] = []
    if isinstance(item.get("descriptionPlain"), str):
        parts.append(item["descriptionPlain"])
    elif isinstance(item.get("description"), str):
        parts.append(html_to_text(item["description"]))
    for section in item.get("lists") or []:
        if not isinstance(section, dict):
            continue
        heading = optional_string(section.get("text"))
        body = html_to_text(section.get("content"))
        if heading or body:
            parts.append("\n".join(filter(None, [heading, body])))
    if isinstance(item.get("additionalPlain"), str):
        parts.append(item["additionalPlain"])
    elif isinstance(item.get("additional"), str):
        parts.append(html_to_text(item["additional"]))
    return "\n\n".join(part.strip() for part in parts if part and part.strip())


class LeverAdapter:
    name = "lever"

    def __init__(self, http: HttpClient, markets: MarketsConfig):
        self.http = http
        self.normalizer = JobNormalizer(markets)
        self.last_errors: list[str] = []
        self.last_complete = True

    def fetch_board(self, slug: str, company: str | None = None) -> list[Job]:
        data = None
        for host in ("https://api.lever.co", "https://api.eu.lever.co"):
            try:
                data = self.http.get_json(f"{host}/v0/postings/{slug}?mode=json")
                break
            except DiscoveryNotFoundError:
                continue
        if data is None:
            raise DiscoveryAdapterError(f"Lever board not found: {slug}")
        if not isinstance(data, list):
            raise DiscoveryAdapterError("Lever response is not a list")
        jobs: list[Job] = []
        self.last_errors = []
        self.last_complete = True
        for item in data:
            try:
                if not isinstance(item, dict):
                    raise DiscoveryAdapterError("job is not an object")
                job_id = required_string(str(item.get("id")), "id")
                title = required_string(item.get("text"), "text")
                categories = item.get("categories") if isinstance(item.get("categories"), dict) else {}
                location = optional_string(categories.get("location")) or ""
                all_locations = categories.get("allLocations")
                if not location and isinstance(all_locations, list) and all_locations:
                    location = "; ".join(str(part) for part in all_locations if part)
                hosted = required_string(item.get("hostedUrl"), "hostedUrl")
                salary_range = item.get("salaryRange") if isinstance(item.get("salaryRange"), dict) else None
                salary = None
                if salary_range and salary_range.get("min") and "year" in str(salary_range.get("interval", "")).lower():
                    salary = {
                        "min": salary_range["min"],
                        "max": salary_range.get("max"),
                        "currency": salary_range.get("currency") or "USD",
                        "period": "year",
                    }
                raw = {
                    "id": f"lever:{slug}:{job_id}",
                    "source_board": slug,
                    "source_job_id": job_id,
                    "company": company or title_case_slug(slug),
                    "title": title,
                    "description": _lever_text(item),
                    "location": location,
                    "apply_url": optional_string(item.get("applyUrl")) or f"{hosted.rstrip('/')}/apply",
                    "posting_url": hosted,
                    "ats_platform": "lever",
                    "employment_type": optional_string(categories.get("commitment")),
                    "work_arrangement": "remote" if str(item.get("workplaceType", "")).lower() == "remote" else None,
                    "posted_at": item.get("createdAt"),
                    "lever": item,
                }
                if salary:
                    raw.update({
                        "salary_min": salary["min"],
                        "salary_max": salary["max"],
                        "salary_currency": salary["currency"],
                        "salary_period": salary["period"],
                    })
                jobs.append(self.normalizer.normalize_job(raw, source="lever", ats_platform="lever"))
            except (DiscoveryAdapterError, ValueError) as exc:
                self.last_errors.append(str(exc))
        if self.last_errors:
            self.last_complete = False
        return jobs
