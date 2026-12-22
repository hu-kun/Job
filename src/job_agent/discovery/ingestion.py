"""Discovery ingestion: normalize/deduplicate jobs and persist them in Python SQLite.

OpenApply and other sources are adapters. Python's SQLite database remains the
authoritative job store. Ambiguous identity matches are persisted as separate
source records and flagged for human review rather than silently merged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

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
    new: int = 0
    refreshed: int = 0
    unchanged: int = 0
    newly_stale: int = 0
    reconciliation_complete: bool = False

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

    def ingest(
        self,
        jobs: Iterable[Job],
        *,
        observed_by_board: Mapping[str, Iterable[Job]] | None = None,
        source: str | None = None,
        markets: Iterable[str] = (),
        complete_run: bool = False,
    ) -> IngestionResult:
        items = list(jobs)
        observations_by_board = {
            board: list(observations)
            for board, observations in (observed_by_board or {}).items()
        }
        dedupe = self.deduplicator.deduplicate(items)
        persisted = 0
        errors: list[str] = []
        counts = {"new": 0, "refreshed": 0, "unchanged": 0}
        for job in dedupe.jobs:
            try:
                _, state = self.repository.upsert_with_status(job)
                counts[state] += 1
                persisted += 1
            except Exception as exc:
                errors.append(f"{job.id}: {exc}")
        newly_stale = 0
        reconciliation_complete = False
        if observations_by_board:
            market_values = set(markets)
            imported_identities = {
                (job.source, job.source_job_id) for job in dedupe.jobs
            }
            # Returned jobs excluded by local title filtering still count as
            # observed; refresh an existing matching row without importing a new one.
            for board, observations in observations_by_board.items():
                try:
                    observed_counts = self.repository.refresh_seen(
                        observations, source=source or "", board=board, markets=market_values,
                        excluded_identities=imported_identities,
                    )
                    counts["refreshed"] += observed_counts["refreshed"]
                    counts["unchanged"] += observed_counts["unchanged"]
                except Exception as exc:
                    errors.append(f"{board}: could not refresh seen jobs: {exc}")
            can_reconcile = (
                complete_run
                and not errors
                and persisted == len(dedupe.jobs)
                and bool(source)
            )
            if can_reconcile:
                try:
                    scopes = [
                        (
                            source or "",
                            board,
                            market_values,
                            {job.source_job_id for job in observations if job.source == source},
                        )
                        for board, observations in observations_by_board.items()
                    ]
                    newly_stale = self.repository.reconcile_boards(scopes, complete_run=True)
                    reconciliation_complete = True
                except Exception as exc:
                    errors.append(f"reconciliation failed: {exc}")
        return IngestionResult(
            discovered=len(items),
            unique=len(dedupe.jobs),
            persisted=persisted,
            duplicates=dedupe,
            errors=tuple(errors),
            new=counts["new"],
            refreshed=counts["refreshed"],
            unchanged=counts["unchanged"],
            newly_stale=newly_stale,
            reconciliation_complete=reconciliation_complete,
        )
