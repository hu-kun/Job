from __future__ import annotations

from tests.support import seed_candidate

from dataclasses import replace
import json
from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.database import CandidateRepository, JobRepository, JobScoreRepository
from job_agent.eligibility import EligibilityEngine
from job_agent.evaluation import JobEvaluationService
from job_agent.fixtures import load_jobs
from job_agent.integrations.deepseek import DeepSeekClient
from tests.fakes import FakeDeepSeekTransport
from tests.support import ROOT, all_markets_verified_candidate, known_rules, temporary_database


CONTENT = json.dumps({
    "subscores": {
        "technical_skills": 92,
        "role_responsibilities": 88,
        "seniority_career": 85,
        "compensation": 80,
        "location_work_arrangement": 90,
        "industry_company": 84,
    },
    "explanation": "QA synthetic explanation based on verified facts.",
})


class DeepSeekSQLiteIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(ROOT)
        self.deepseek_config = replace(self.config.settings.deepseek, enabled=True)
        self.candidate = all_markets_verified_candidate()
        seed_candidate(self.db, self.candidate)
        self.jobs = {job.id: job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json")}
        for job in self.jobs.values():
            JobRepository(self.db).upsert(job)

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)

    def test_scoring_persists_to_sqlite(self) -> None:
        transport = FakeDeepSeekTransport(CONTENT)
        client = DeepSeekClient(self.deepseek_config, api_key="qa-key", transport=transport, allow_direct_api_key=True)
        service = JobEvaluationService(
            EligibilityEngine(),
            client,
            JobScoreRepository(self.db),
        )
        outcome = service.evaluate(
            self.jobs["job_sg_data_001"],
            self.candidate,
            known_rules(),
        )
        self.assertIsNotNone(outcome.score)
        self.assertTrue(outcome.stage_a_passed)
        stored = JobScoreRepository(self.db).latest_for_job("job_sg_data_001")
        assert stored is not None
        self.assertEqual(stored.stage_b_score, 87.35)
        self.assertEqual(stored.scoring_model, self.deepseek_config.model)
        self.assertEqual(stored.prompt_version, "job-fit-v1")
        self.assertNotIn("qa-key", json.dumps(transport.calls[0]["payload"]))
        self.assertEqual(transport.calls[0]["headers"]["Authorization"], "Bearer qa-key")

    def test_hard_eligibility_failure_skips_deepseek(self) -> None:
        transport = FakeDeepSeekTransport(CONTENT)
        client = DeepSeekClient(self.deepseek_config, api_key="qa-key", transport=transport, allow_direct_api_key=True)
        service = JobEvaluationService(
            EligibilityEngine(),
            client,
            JobScoreRepository(self.db),
        )
        outcome = service.evaluate(
            self.jobs["job_us_data_excluded_001"],
            self.candidate,
            known_rules(),
        )
        self.assertIsNone(outcome.score)
        self.assertEqual(outcome.skipped_reason, "hard_eligibility_failed")
        self.assertEqual(transport.calls, [])


if __name__ == "__main__":
    unittest.main()
