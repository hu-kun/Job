"""Discovery ingestion: normalize/deduplicate jobs and persist them in Python SQLite.

OpenApply and other sources are adapters. Python's SQLite database remains the
authoritative job store. Ambiguous identity matches are persisted as separate
source records and flagged for human review rather than silently merged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from ..database.connection import Database
from ..database.repositories import JobRepository
from ..models import Job
from .deduplication import AmbiguousGroup, DedupeResult, JobDeduplicator


@dataclass(frozen=True)
class IngestionResult:
    discovered: int
    unique: int
    persisted: int
    duplicates: DedupeResult
    errors: tuple[str, ...] = ()

    @property
    def duplicate_count(self) -> int:
        return self.duplicates.duplicate_count

    @property
    def ambiguous_groups(self) -> tuple[AmbiguousGroup, ...]:
        return self.duplicates.ambiguous_groups

    @property
    def ambiguous_job_ids(self) -> frozenset[str]:
        return frozenset(
            job_id
            for group in self.duplicates.ambiguous_groups
            for job_id in group.candidate_ids
        )


class DiscoveryIngestionService:
    def __init__(self, db: Database):
        self.db = db
        self.repository = JobRepository(db)
        self.deduplicator = JobDeduplicator()

    def ingest(self, jobs: Iterable[Job]) -> IngestionResult:
        items = list(jobs)
        dedupe = self.deduplicator.deduplicate(items)
        persisted = 0
        errors: list[str] = []
        for job in dedupe.jobs:
            try:
                self.repository.upsert(job)
                persisted += 1
            except Exception as exc:
                errors.append(f"{job.id}: {exc}")
        return IngestionResult(
            discovered=len(items),
            unique=len(dedupe.jobs),
            persisted=persisted,
            duplicates=dedupe,
            errors=tuple(errors),
        )
