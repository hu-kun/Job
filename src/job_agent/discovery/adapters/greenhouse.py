"""Greenhouse public job-board adapter."""

from __future__ import annotations

from typing import Any

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from ..http import HttpClient
from .common import DiscoveryAdapterError, html_to_text, optional_string, required_string, title_case_slug


class GreenhouseAdapter:
    name = "greenhouse"

    def __init__(self, http: HttpClient, markets: MarketsConfig):
        self.http = http
        self.normalizer = JobNormalizer(markets)
        self.last_errors: list[str] = []
        self.last_complete = True

    def fetch_board(self, slug: str, company: str | None = None) -> list[Job]:
        data = self.http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise DiscoveryAdapterError("Greenhouse response is missing a jobs list")
        try:
            board = self.http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
        except Exception:
            board = {}
        board_name = board.get("name") if isinstance(board, dict) else None
        jobs: list[Job] = []
        self.last_errors = []
        self.last_complete = True
        for item in data["jobs"]:
            try:
                if not isinstance(item, dict):
                    raise DiscoveryAdapterError("job is not an object")
                raw_native_id = item.get("id")
                if raw_native_id is None or not str(raw_native_id).strip():
                    raise DiscoveryAdapterError("missing or invalid id")
                native_id = str(raw_native_id)
                title = required_string(item.get("title"), "title")
                location = item.get("location") if isinstance(item.get("location"), dict) else {}
                location_name = optional_string(location.get("name")) or ""
                workplace = next(
                    (
                        metadata.get("value")
                        for metadata in (item.get("metadata") or [])
                        if isinstance(metadata, dict) and "workplace" in str(metadata.get("name", "")).lower()
                    ),
                    None,
                )
                salary_range = next(
                    (r for r in (item.get("pay_input_ranges") or []) if isinstance(r, dict) and r.get("min_cents")),
                    None,
                )
                salary = None
                if salary_range:
                    salary = {
                        "min": salary_range["min_cents"] / 100,
                        "max": salary_range.get("max_cents", 0) / 100 if salary_range.get("max_cents") else None,
                        "currency": salary_range.get("currency_type") or "USD",
                        "period": "year",
                    }
                raw = {
                    "id": f"greenhouse:{slug}:{native_id}",
                    "source_board": slug,
                    "source_job_id": native_id,
                    "company": company or board_name or item.get("company_name") or title_case_slug(slug),
                    "title": title,
                    "description": html_to_text(item.get("content")),
                    "location": location_name,
                    "apply_url": required_string(item.get("absolute_url"), "absolute_url"),
                    "posting_url": item.get("absolute_url"),
                    "ats_platform": "greenhouse",
                    "employment_type": None,
                    "work_arrangement": "remote" if str(workplace).lower() == "remote" else None,
                    "posted_at": item.get("first_published") or item.get("updated_at"),
                    "greenhouse": item,
                }
                if salary:
                    raw.update({
                        "salary_min": salary["min"],
                        "salary_max": salary["max"],
                        "salary_currency": salary["currency"],
                        "salary_period": salary["period"],
                    })
                jobs.append(self.normalizer.normalize_job(raw, source="greenhouse", ats_platform="greenhouse"))
            except (DiscoveryAdapterError, ValueError) as exc:
                self.last_errors.append(str(exc))
        if self.last_errors:
            self.last_complete = False
        return jobs
