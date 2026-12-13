from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import unittest

from job_agent.eligibility import EligibilityEngine, ImmigrationRules
from job_agent.evaluation import JobEvaluationService
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.models import (
    CandidateProfile,
    Job,
    JobScore,
    Market,
    WorkPermitEligibility,
)


ROOT = Path(__file__).resolve().parents[1]


class FakeEvaluator:
    def __init__(self, score: float = 88):
        self.score = score
        self.calls = 0
        self.model_name = "fake-model"
        self.prompt_version = "fake-prompt-v1"

    def evaluate(self, job: Job, candidate: CandidateProfile) -> JobScore:
        self.calls += 1
        return JobScore(
            job_id=job.id,
            stage_b_score=self.score,
            explanation="Synthetic evaluation explanation.",
            scoring_model=self.model_name,
            prompt_version=self.prompt_version,
            scored_at="2026-12-13T00:00:00Z",
            job_description_snapshot=job.description,
        )


class FakeScoreRepository:
    def __init__(self):
        self.scores = []

    def create(self, score: JobScore) -> str:
        self.scores.append(score)
        return f"score-{len(self.scores)}"

    def latest_for_job(self, job_id: str) -> JobScore | None:
        for score in reversed(self.scores):
            if score.job_id == job_id:
                return score
        return None


def rules(human_review: bool = False) -> ImmigrationRules:
    return ImmigrationRules(
        version="test",
        employer_sponsorship_supported=True,
        work_permit_eligibility=WorkPermitEligibility.ELIGIBLE,
        human_review_required=human_review,
        notes="test",
    )


class EvaluationServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        cls.jobs = {job.id: job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json")}

    def test_hard_failure_skips_ai(self) -> None:
        evaluator = FakeEvaluator()
        repo = FakeScoreRepository()
        service = JobEvaluationService(EligibilityEngine(), evaluator, repo)
        outcome = service.evaluate(
            self.jobs["job_us_data_excluded_001"],
            self.candidate,
            rules(),
        )
        self.assertEqual(outcome.skipped_reason, "hard_eligibility_failed")
        self.assertIsNone(outcome.score)
        self.assertEqual(evaluator.calls, 0)
        self.assertEqual(repo.scores, [])

    def test_pass_scores_and_stores(self) -> None:
        profile = replace(
            self.candidate.immigration_for(Market.SG),
            work_permit_eligibility=WorkPermitEligibility.ELIGIBLE,
        )
        candidate = replace(
            self.candidate,
            immigration_profiles=tuple(
                profile if item.market is Market.SG else item
                for item in self.candidate.immigration_profiles
            ),
        )
        evaluator = FakeEvaluator(91)
        repo = FakeScoreRepository()
        service = JobEvaluationService(EligibilityEngine(), evaluator, repo)
        outcome = service.evaluate(
            self.jobs["job_sg_data_001"],
            candidate,
            rules(human_review=False),
        )
        self.assertIsNotNone(outcome.score)
        self.assertEqual(outcome.stage_a_passed, True)
        self.assertEqual(outcome.stage_b_band, "eligible")
        self.assertEqual(evaluator.calls, 1)
        self.assertEqual(len(repo.scores), 1)
        self.assertTrue(repo.scores[0].stage_a_passed)

    def test_review_scores_but_marks_stage_a_false(self) -> None:
        evaluator = FakeEvaluator(91)
        repo = FakeScoreRepository()
        service = JobEvaluationService(EligibilityEngine(), evaluator, repo)
        outcome = service.evaluate(
            self.jobs["job_sg_data_001"],
            self.candidate,
            rules(human_review=False),
        )
        self.assertIsNotNone(outcome.score)
        self.assertFalse(outcome.stage_a_passed)
        self.assertTrue(outcome.eligibility.review_required)
        self.assertEqual(evaluator.calls, 1)
        self.assertFalse(repo.scores[0].stage_a_passed)

    def test_store_score_false(self) -> None:
        profile = replace(
            self.candidate.immigration_for(Market.SG),
            work_permit_eligibility=WorkPermitEligibility.ELIGIBLE,
        )
        candidate = replace(
            self.candidate,
            immigration_profiles=tuple(
                profile if item.market is Market.SG else item
                for item in self.candidate.immigration_profiles
            ),
        )
        evaluator = FakeEvaluator()
        repo = FakeScoreRepository()
        service = JobEvaluationService(EligibilityEngine(), evaluator, repo)
        outcome = service.evaluate(
            self.jobs["job_sg_data_001"],
            candidate,
            rules(),
            store_score=False,
        )
        self.assertIsNotNone(outcome.score)
        self.assertEqual(repo.scores, [])


if __name__ == "__main__":
    unittest.main()
