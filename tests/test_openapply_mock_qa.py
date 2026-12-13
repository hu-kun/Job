from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.database import JobRepository
from job_agent.fixtures import load_jobs
from tests.fakes import MockOpenApplyClient
from tests.support import ROOT, temporary_database


class OpenApplyMockQATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.jobs = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")
        cls.client = MockOpenApplyClient(cls.jobs)

    def test_mocked_search_and_get(self) -> None:
        results = self.client.search_jobs("Data Engineer", location="Singapore", limit=10)
        self.assertTrue(results)
        self.assertTrue(all("Data Engineer" in job.title for job in results))
        self.assertTrue(all("Singapore" in job.location_text for job in results))
        job = self.client.get_job(results[0].id)
        self.assertIsNotNone(job)
        self.assertIsNone(self.client.get_job("missing-job"))

    def test_mocked_pack_save_and_close(self) -> None:
        job = self.jobs[0]
        result = self.client.save_application_pack(job.id, {"resume": "qa", "answers": {}})
        self.assertTrue(result["saved"])
        self.assertEqual(self.client.saved_packs[0][0], job.id)
        self.client.close()
        self.assertTrue(self.client.closed)

    def test_mocked_jobs_persist_to_sqlite(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            for job in self.client.search_jobs("Data Engineer", limit=20):
                repo.upsert(job)
            self.assertGreater(repo.count(), 0)

    def test_openapply_is_disabled_in_test_configuration(self) -> None:
        self.assertFalse(self.config.settings.openapply.enabled)

    @unittest.skip("Real OpenApply MCP process is not started in the mocked suite; use the opt-in live test.")
    def test_real_openapply_mcp_is_not_started(self) -> None:
        raise AssertionError("Do not start a real OpenApply MCP process in the QA suite.")


if __name__ == "__main__":
    unittest.main()
