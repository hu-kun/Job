from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.discovery import JobDeduplicator
from job_agent.discovery.ingestion import DiscoveryIngestionService
from job_agent.models import EmploymentType, Job, Market, WorkArrangement
from tests.fakes import RawDiscoverySource
from tests.support import project_config, qa_raw_jobs, temporary_database


ROOT = Path(__file__).resolve().parents[1]


def make_job(**overrides) -> Job:
    base = Job(
        id="base",
        source="greenhouse",
        source_job_id="base-1",
        employer="Synthetic Co",
        title="Data Engineer",
        description="Synthetic",
        location_text="Singapore",
        country_code=Market.SG,
        employment_type=EmploymentType.FULL_TIME,
        work_arrangement=WorkArrangement.HYBRID,
        apply_url="https://example.test/jobs/base",
        ats_platform="greenhouse",
    )
    return Job(**{**base.__dict__, **overrides})


class IngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = project_config()

    def test_ambiguous_source_records_are_persisted_separately(self) -> None:
        jobs = RawDiscoverySource("qa_raw", qa_raw_jobs(), self.config.markets).discover()
        with temporary_database() as db:
            result = DiscoveryIngestionService(db).ingest(jobs)
            self.assertEqual(result.discovered, 17)
            self.assertEqual(result.unique, 17)
            self.assertEqual(result.persisted, 17)
            self.assertEqual(result.duplicate_count, 0)
            self.assertEqual(len(result.ambiguous_groups), 2)
            self.assertIn("qa_sg_data_dup", result.ambiguous_job_ids)
            from job_agent.database import JobRepository
            self.assertEqual(JobRepository(db).count(), 17)

    def test_definite_url_duplicate_is_merged_and_persisted_once(self) -> None:
        first = make_job(id="a", source="greenhouse", source_job_id="a", apply_url="https://example.test/jobs/1")
        second = make_job(id="b", source="lever", source_job_id="b", apply_url="https://example.test/jobs/1?utm_source=x")
        with temporary_database() as db:
            result = DiscoveryIngestionService(db).ingest([first, second])
            self.assertEqual(result.unique, 1)
            self.assertEqual(result.persisted, 1)
            self.assertEqual(result.duplicate_count, 1)
            from job_agent.database import JobRepository
            self.assertEqual(JobRepository(db).count(), 1)

    def test_identity_match_is_ambiguous_not_merged(self) -> None:
        first = make_job(id="a", source="greenhouse", source_job_id="a", apply_url="https://example.test/jobs/a")
        second = make_job(id="b", source="lever", source_job_id="b", apply_url="https://example.test/jobs/b")
        result = JobDeduplicator().deduplicate([first, second])
        self.assertEqual(len(result.jobs), 2)
        self.assertEqual(result.groups, ())
        self.assertEqual(len(result.ambiguous_groups), 1)
        self.assertEqual(result.ambiguous_groups[0].candidate_ids, ("a", "b"))


if __name__ == "__main__":
    unittest.main()
