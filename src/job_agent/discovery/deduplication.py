"""Job deduplication across discovery sources.

Definite duplicate signals:
- same canonical application URL
- same source + source job identifier

Employer/title/location matches across different source records are
**ambiguous**, not definite. Ambiguous records remain separate so distinct
positions at the same employer are not silently merged, and the group is
returned for human review. Original source records remain traceable in
``Job.raw`` and in Python's ``jobs`` table.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable

from ..models import EmploymentType, Job, WorkArrangement
from .normalization import canonical_url


_DIRECT_ATS = {"greenhouse", "lever", "ashby"}
_SOURCE_PRIORITY = {
    "openapply": 0,
    "greenhouse": 0,
    "lever": 0,
    "ashby": 0,
    "workday": 1,
    "company_career": 2,
    "company_careers": 2,
    "linkedin": 3,
    "linkedin_assisted": 3,
    "indeed": 4,
    "other": 9,
}


@dataclass(frozen=True)
class DuplicateGroup:
    primary_id: str
    duplicate_ids: tuple[str, ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class AmbiguousGroup:
    primary_id: str
    candidate_ids: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class DedupeResult:
    jobs: tuple[Job, ...]
    groups: tuple[DuplicateGroup, ...]
    ambiguous_groups: tuple[AmbiguousGroup, ...] = ()

    @property
    def duplicate_count(self) -> int:
        return sum(len(group.duplicate_ids) for group in self.groups)

    @property
    def ambiguous_count(self) -> int:
        return len(self.ambiguous_groups)


@dataclass
class _Group:
    jobs: list[Job]
    keys: set[tuple[str, ...]]
    reasons: set[str]


def _keys(job: Job) -> set[tuple[str, ...]]:
    keys: set[tuple[str, ...]] = {
        ("source_identifier", job.source, job.source_job_id),
    }
    url = canonical_url(job.apply_url)
    if url:
        keys.add(("application_url", url))
    return keys


def _reason_for_key(key: tuple[str, ...]) -> str:
    return {
        "source_identifier": "source_job_identifier",
        "application_url": "application_url",
    }.get(key[0], key[0])


def _primary_rank(job: Job) -> tuple:
    direct = job.ats_platform.strip().lower() in _DIRECT_ATS
    source_priority = _SOURCE_PRIORITY.get(job.source.strip().lower(), 8)
    return (job.is_open, direct, len(job.description), -source_priority, job.id)


def _merge(primary: Job, others: list[Job]) -> Job:
    all_jobs = [primary, *others]
    descriptions = [job.description for job in all_jobs if job.description]
    description = max(descriptions, key=len) if descriptions else ""
    salary_job = next(
        (job for job in all_jobs if job.salary_min is not None and job.salary_max is not None),
        next(
            (job for job in all_jobs if job.salary_min is not None or job.salary_max is not None),
            None,
        ),
    )

    def first(attr: str):
        for job in all_jobs:
            value = getattr(job, attr)
            if value is not None and value != "":
                return value
        return getattr(primary, attr)

    qualifications: list[str] = []
    for job in all_jobs:
        for item in job.required_qualifications:
            if item not in qualifications:
                qualifications.append(item)

    posted = [job.posted_at for job in all_jobs if job.posted_at]
    discovered = [job.discovered_at for job in all_jobs if job.discovered_at]
    last_seen = [job.last_seen_at for job in all_jobs if job.last_seen_at]

    return replace(
        primary,
        description=description,
        location_text=primary.location_text or first("location_text"),
        city=primary.city or first("city"),
        country_code=primary.country_code or first("country_code"),
        employment_type=(
            primary.employment_type
            if primary.employment_type is not EmploymentType.UNKNOWN
            else next(
                (job.employment_type for job in all_jobs if job.employment_type is not EmploymentType.UNKNOWN),
                primary.employment_type,
            )
        ),
        work_arrangement=(
            primary.work_arrangement
            if primary.work_arrangement is not WorkArrangement.UNKNOWN
            else next(
                (job.work_arrangement for job in all_jobs if job.work_arrangement is not WorkArrangement.UNKNOWN),
                primary.work_arrangement,
            )
        ),
        seniority=primary.seniority or first("seniority"),
        salary_min=salary_job.salary_min if salary_job else None,
        salary_max=salary_job.salary_max if salary_job else None,
        salary_currency=salary_job.salary_currency if salary_job else None,
        salary_period=salary_job.salary_period if salary_job else None,
        posting_url=primary.posting_url or first("posting_url"),
        required_qualifications=tuple(qualifications),
        posted_at=min(posted) if posted else None,
        discovered_at=min(discovered) if discovered else primary.discovered_at,
        last_seen_at=max(last_seen) if last_seen else primary.last_seen_at,
        is_open=any(job.is_open for job in all_jobs),
        employer_sponsors_visa=(
            primary.employer_sponsors_visa
            if primary.employer_sponsors_visa is not None
            else next(
                (job.employer_sponsors_visa for job in all_jobs if job.employer_sponsors_visa is not None),
                None,
            )
        ),
        raw=primary.raw,
    )


class JobDeduplicator:
    def deduplicate(self, jobs: Iterable[Job]) -> DedupeResult:
        groups: list[_Group] = []
        for job in jobs:
            keys = _keys(job)
            matched = [group for group in groups if group.keys & keys]
            if not matched:
                groups.append(_Group(jobs=[job], keys=set(keys), reasons=set()))
                continue
            primary_group = matched[0]
            reasons = {_reason_for_key(key) for key in primary_group.keys & keys}
            for other in matched[1:]:
                shared = primary_group.keys & other.keys
                primary_group.jobs.extend(other.jobs)
                reasons.update(_reason_for_key(key) for key in shared)
                primary_group.keys |= other.keys
                primary_group.reasons |= other.reasons
                groups.remove(other)
            primary_group.jobs.append(job)
            primary_group.keys |= keys
            primary_group.reasons |= reasons

        unique: list[Job] = []
        definite: list[DuplicateGroup] = []
        representatives: list[Job] = []
        for group in groups:
            if len(group.jobs) == 1:
                representative = group.jobs[0]
            else:
                primary = max(group.jobs, key=_primary_rank)
                others = [job for job in group.jobs if job is not primary]
                representative = _merge(primary, others)
                definite.append(
                    DuplicateGroup(
                        primary_id=primary.id,
                        duplicate_ids=tuple(job.id for job in others),
                        reasons=tuple(sorted(group.reasons)),
                    )
                )
            unique.append(representative)
            representatives.append(representative)

        by_identity: dict[str, list[Job]] = {}
        for job in representatives:
            by_identity.setdefault(job.identity_key, []).append(job)
        ambiguous: list[AmbiguousGroup] = []
        for identity, candidates in by_identity.items():
            if len(candidates) < 2:
                continue
            primary = max(candidates, key=_primary_rank)
            ambiguous.append(
                AmbiguousGroup(
                    primary_id=primary.id,
                    candidate_ids=tuple(sorted(job.id for job in candidates)),
                    reason="employer_title_location",
                )
            )
        return DedupeResult(
            jobs=tuple(unique),
            groups=tuple(definite),
            ambiguous_groups=tuple(ambiguous),
        )
