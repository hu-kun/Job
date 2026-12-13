"""OpenApply discovery adapter.

OpenApply is treated as an external discovery source. It returns job metadata;
Python normalizes and validates it, persists jobs in Python's SQLite database,
and remains the owner of candidate/immigration/submission policy.

Only read-only discovery tools are used here: search_jobs, get_job and
index_stats. No profile, pack, fill, submit or dashboard tool is called.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ...config import MarketsConfig
from ...discovery.normalization import JobNormalizer
from ...models import Job
from .mcp_client import McpError, OpenApplyMcpClient, ToolResult


class OpenApplyDiscoveryError(RuntimeError):
    pass


class OpenApplyValidationError(OpenApplyDiscoveryError):
    pass


@dataclass(frozen=True)
class OpenApplySearchResult:
    total: int
    jobs: tuple[Job, ...]
    errors: tuple[str, ...] = ()


_KNOWN_ATS = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "workday"}


class OpenApplyDiscoveryAdapter:
    def __init__(self, client: OpenApplyMcpClient, markets: MarketsConfig):
        self.client = client
        self.normalizer = JobNormalizer(markets)

    async def search(
        self,
        *,
        query: str | None = None,
        company: str | None = None,
        location: str | None = None,
        remote: bool | None = None,
        posted_within_days: int | None = None,
        min_salary: int | None = None,
        limit: int = 50,
        offset: int = 0,
        hydrate: bool = False,
        timeout: float | None = None,
    ) -> OpenApplySearchResult:
        arguments: dict[str, Any] = {"limit": limit, "offset": offset}
        if query:
            arguments["query"] = query
        if company:
            arguments["company"] = company
        if location:
            arguments["location"] = location
        if remote is not None:
            arguments["remote"] = remote
        if posted_within_days is not None:
            arguments["postedWithinDays"] = posted_within_days
        if min_salary is not None:
            arguments["minSalary"] = min_salary
        result = await self.client.call_tool("search_jobs", arguments, timeout=timeout)
        payload = self._payload(result)
        total = payload.get("total")
        raw_jobs = payload.get("jobs")
        if not isinstance(total, int) or total < 0:
            raise OpenApplyValidationError("search_jobs returned an invalid total")
        if not isinstance(raw_jobs, list):
            raise OpenApplyValidationError("search_jobs returned a non-list jobs field")
        jobs: list[Job] = []
        errors: list[str] = []
        for item in raw_jobs:
            try:
                job = self._normalize_brief(item)
                if hydrate:
                    job = await self._hydrate(job, timeout=timeout)
                jobs.append(job)
            except (OpenApplyValidationError, ValueError) as exc:
                errors.append(str(exc))
        return OpenApplySearchResult(total=total, jobs=tuple(jobs), errors=tuple(errors))

    async def get_job(self, job_id: str, *, timeout: float | None = None) -> Job:
        result = await self.client.call_tool("get_job", {"job_id": job_id}, timeout=timeout)
        payload = self._payload(result)
        job = payload.get("job")
        if not isinstance(job, dict):
            raise OpenApplyValidationError("get_job returned no job object")
        return self._normalize_full(job)

    async def index_stats(self, *, timeout: float | None = None) -> dict[str, Any]:
        result = await self.client.call_tool("index_stats", {}, timeout=timeout)
        payload = self._payload(result)
        if not isinstance(payload, dict):
            raise OpenApplyValidationError("index_stats returned a non-object")
        return payload

    def _payload(self, result: ToolResult) -> dict[str, Any]:
        if result.is_error:
            raise OpenApplyDiscoveryError(result.text or "OpenApply tool returned an error")
        try:
            payload = result.json()
        except ValueError as exc:
            raise OpenApplyValidationError(f"OpenApply returned non-JSON tool content: {exc}") from exc
        if not isinstance(payload, dict):
            raise OpenApplyValidationError("OpenApply returned a non-object tool payload")
        return payload

    async def _hydrate(self, job: Job, *, timeout: float | None) -> Job:
        return await self.get_job(job.id, timeout=timeout)

    def _normalize_brief(self, item: Any) -> Job:
        if not isinstance(item, dict):
            raise OpenApplyValidationError("search_jobs returned a non-object job")
        job_id = item.get("id")
        title = item.get("title")
        company = item.get("company")
        url = item.get("url")
        for field, value in (("id", job_id), ("title", title), ("company", company), ("url", url)):
            if not isinstance(value, str) or not value.strip():
                raise OpenApplyValidationError(f"search_jobs job is missing {field}")
        snippet = item.get("snippet") if isinstance(item.get("snippet"), str) else ""
        location = item.get("location") if isinstance(item.get("location"), str) else ""
        salary = item.get("salary") if isinstance(item.get("salary"), str) else None
        posted = item.get("posted") if isinstance(item.get("posted"), str) else None
        ats = job_id.split(":", 1)[0] if ":" in job_id else "other"
        if ats not in _KNOWN_ATS:
            ats = "other"
        raw: dict[str, Any] = {
            "id": job_id,
            "source_job_id": job_id,
            "company": company,
            "title": title,
            "description": snippet,
            "location": location,
            "apply_url": url,
            "posting_url": url,
            "ats_platform": ats,
            "employment_type": None,
            "work_arrangement": None,
            "salary_text": salary,
            "posted_at": posted,
            "remote": item.get("remote"),
            "openapply": item,
        }
        return self.normalizer.normalize_job(raw, source="openapply", ats_platform=ats)

    def _normalize_full(self, item: dict[str, Any]) -> Job:
        job_id = item.get("id")
        if not isinstance(job_id, str) or not job_id:
            raise OpenApplyValidationError("get_job job is missing id")
        raw = {
            "id": job_id,
            "source_job_id": job_id,
            "company": item.get("company"),
            "title": item.get("title"),
            "description": item.get("description"),
            "location": item.get("location"),
            "city": item.get("city"),
            "country_code": None,
            "apply_url": item.get("applyUrl") or item.get("url"),
            "posting_url": item.get("url"),
            "ats_platform": item.get("ats") or "other",
            "employment_type": item.get("employmentType"),
            "work_arrangement": None,
            "seniority": item.get("seniority"),
            "salary_min": item.get("salaryMin"),
            "salary_max": item.get("salaryMax"),
            "salary_currency": item.get("salaryCurrency"),
            "salary_period": item.get("salaryPeriod"),
            "posted_at": item.get("postedAt"),
            "required_qualifications": item.get("requiredQualifications") or [],
            "openapply": item,
        }
        return self.normalizer.normalize_job(raw, source="openapply", ats_platform=raw["ats_platform"])
