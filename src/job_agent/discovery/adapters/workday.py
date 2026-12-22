"""Workday public CXS discovery adapter.

Workday is discovery-only. It is not a supported application-form adapter in
this project.
"""

from __future__ import annotations

from typing import Any
import re
from urllib.parse import urlsplit

from ...config import MarketsConfig
from ...models import Job
from ...discovery.normalization import JobNormalizer
from ..http import DiscoveryNotFoundError, HttpClient
from .common import DiscoveryAdapterError, optional_string, required_string, title_case_slug


PAGE_SIZE = 20
MAX_PAGES = 50
_HOST_RE = re.compile(r"^([a-z0-9-]+)((?:\.wd\d+)?)\.myworkdayjobs\.com$", re.IGNORECASE)
_LOCALE_RE = re.compile(r"^[a-z]{2}(?:-[A-Za-z]{2})?$")
_SITE_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def parse_workday_slug(raw: str) -> str | None:
    value = raw if re.match(r"^https?://", raw, re.IGNORECASE) else f"https://{raw}"
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    host = _HOST_RE.match(parts.hostname or "")
    if not host:
        return None
    segments = [part for part in parts.path.split("/") if part]
    if segments[:2] == ["wday", "cxs"]:
        segments = segments[3:]
    elif segments and _LOCALE_RE.match(segments[0]):
        segments = segments[1:]
    site = segments[0] if segments else ""
    return f"{host.group(1)}{host.group(2)}/{site}" if site and _SITE_RE.match(site) else None


def workday_parts(slug: str) -> tuple[str, str, str]:
    match = re.match(r"^([a-z0-9-]+)((?:\.wd\d+)?)/([A-Za-z0-9_-]+)$", slug)
    if not match:
        raise DiscoveryAdapterError("Workday slug must be tenant.wdN/site or tenant/site")
    return f"{match.group(1)}{match.group(2)}.myworkdayjobs.com", match.group(1), match.group(3)


def _posted_date(label: str, now=None) -> str | None:
    from datetime import datetime, timezone, timedelta

    now = now or datetime.now(timezone.utc)
    text = (label or "").lower()
    days = 0 if "today" in text else 1 if "yesterday" in text else None
    if days is None:
        found = re.search(r"(\d+)\+?\s+days?\s+ago", text)
        days = int(found.group(1)) if found else None
    if days is None:
        return None
    return (now - timedelta(days=days)).isoformat(timespec="seconds").replace("+00:00", "Z")


class WorkdayAdapter:
    name = "workday"

    def __init__(self, http: HttpClient, markets: MarketsConfig, max_pages: int | None = None):
        self.http = http
        self.normalizer = JobNormalizer(markets)
        self.max_pages = max_pages or MAX_PAGES
        self.last_errors: list[str] = []
        self.last_complete = True

    def fetch_board(self, slug: str, company: str | None = None, search_text: str = "") -> list[Job]:
        host, tenant, site = workday_parts(slug)
        jobs: list[Job] = []
        self.last_errors = []
        self.last_complete = True
        total = 0
        completed = False
        for page in range(self.max_pages):
            data = self.http.post_json(
                f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
                {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE, "searchText": search_text},
            )
            if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
                raise DiscoveryAdapterError("Workday response is missing a jobPostings list")
            if page == 0:
                total = int(data.get("total") or 0)
            for item in data["jobPostings"]:
                try:
                    if not isinstance(item, dict):
                        raise DiscoveryAdapterError("job is not an object")
                    path = required_string(item.get("externalPath"), "externalPath")
                    anchor = path.split("/")[-1]
                    if not anchor:
                        raise DiscoveryAdapterError("missing Workday anchor")
                    title = required_string(item.get("title"), "title")
                    location = optional_string(item.get("locationsText")) or ""
                    bullet_fields = item.get("bulletFields") if isinstance(item.get("bulletFields"), list) else []
                    description = ". ".join(
                        part for part in [title, location and f"Location: {location}.", bullet_fields and "Req: " + ", ".join(str(x) for x in bullet_fields)] if part
                    )
                    url = f"https://{host}/{site}{path}"
                    raw = {
                        "id": f"workday:{slug}:{anchor}",
                        "source_board": slug,
                        "source_job_id": anchor,
                        "company": company or title_case_slug(tenant),
                        "title": title,
                        "description": description,
                        "location": location,
                        "apply_url": url,
                        "posting_url": url,
                        "ats_platform": "workday",
                        "employment_type": None,
                        "work_arrangement": "remote" if "remote" in str(item.get("remoteType", "")).lower() else None,
                        "posted_at": _posted_date(str(item.get("postedOn", ""))),
                        "workday": item,
                    }
                    jobs.append(self.normalizer.normalize_job(raw, source="workday", ats_platform="workday"))
                except (DiscoveryAdapterError, ValueError) as exc:
                    self.last_errors.append(str(exc))
            if len(data["jobPostings"]) < PAGE_SIZE or (total and (page + 1) * PAGE_SIZE >= total):
                completed = True
                break
        if not completed or self.last_errors:
            self.last_complete = False
        return jobs
