from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.models import (
    AnswerCategory,
    ApplicationAnswerRecord,
    ApplicationRecord,
    ApplicationStatus,
    CheckStatus,
    DocumentFormat,
    DocumentRecord,
    DocumentType,
    DocumentValidationStatus,
    EligibilityCheck,
    EligibilityResult,
    JobScore,
    PolicyDecision,
    SubmissionContext,
    SubmissionMode,
)
from job_agent.policies import SubmissionPolicyEngine


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class SubmissionPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        cls.job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_sg_data_001")
        cls.application = ApplicationRecord(
            id="app_test",
            job_id=cls.job.id,
            candidate_id=cls.candidate.id,
            status=ApplicationStatus.READY,
            application_url=cls.job.apply_url,
            ats_platform=cls.job.ats_platform,
        )
        cls.document = DocumentRecord(
            id="doc_test",
            application_id=cls.application.id,
            job_id=cls.job.id,
            candidate_id=cls.candidate.id,
            document_type=DocumentType.RESUME,
            version=1,
            file_path="data/generated/resume.md",
            file_format=DocumentFormat.MD,
            content_hash="hash",
            validation_status=DocumentValidationStatus.PASSED,
        )
        cls.answer = ApplicationAnswerRecord(
            id="answer_test",
            application_id=cls.application.id,
            question_key="sg_work_authorization",
            question_text="Are you authorized to work in Singapore?",
            answer_text="No; I require Employment Pass sponsorship",
            source="verified_candidate_record",
            verified=True,
            policy_category=AnswerCategory.IMMIGRATION,
        )

    def score(self, value: float) -> JobScore:
        return JobScore(
            job_id=self.job.id,
            stage_b_score=value,
            explanation="synthetic",
            scoring_model="synthetic-model-v1",
            prompt_version="synthetic-prompt-v1",
            scored_at="2026-12-13T00:00:00Z",
            job_description_snapshot=self.job.description,
        )

    def eligibility(self, status: CheckStatus = CheckStatus.PASS) -> EligibilityResult:
        return EligibilityResult((EligibilityCheck("test", status, "synthetic"),))

    def context(self, **overrides) -> SubmissionContext:
        base = SubmissionContext(
            application=self.application,
            job=self.job,
            job_score=self.score(91),
            eligibility=self.eligibility(),
            candidate=self.candidate,
            documents=(self.document,),
            answers=(self.answer,),
            candidate_profile_complete=True,
            candidate_information_verified=True,
            duplicate_exists=False,
            monthly_submissions=0,
            daily_submissions=0,
            employer_submissions_today=0,
            last_submission_at=None,
            last_employer_submission_at=None,
            now=NOW,
            explicit_authorization=True,
        )
        return replace(base, **overrides)

    def decide(self, context: SubmissionContext | None = None, policy=None):
        engine = SubmissionPolicyEngine(policy or self.config.submission_policy)
        return engine.evaluate(context or self.context())

    def test_supervised_pass_requires_human(self) -> None:
        decision = self.decide()
        self.assertEqual(decision.decision, PolicyDecision.ALLOWED)
        self.assertTrue(decision.eligible)
        self.assertFalse(decision.auto_submit_allowed)
        self.assertTrue(decision.requires_human_approval)
        self.assertEqual(decision.mode, SubmissionMode.SUPERVISED)

    def test_selective_auto_can_approve_with_explicit_authorization(self) -> None:
        policy = replace(
            self.config.submission_policy,
            mode=SubmissionMode.SELECTIVE_AUTO,
            auto_submit_enabled=True,
        )
        decision = self.decide(policy=policy)
        self.assertEqual(decision.decision, PolicyDecision.ALLOWED)
        self.assertTrue(decision.auto_submit_allowed)
        self.assertFalse(decision.requires_human_approval)

    def test_selective_auto_without_explicit_authorization_reviews(self) -> None:
        policy = replace(
            self.config.submission_policy,
            mode=SubmissionMode.SELECTIVE_AUTO,
            auto_submit_enabled=True,
        )
        decision = self.decide(self.context(explicit_authorization=False), policy=policy)
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertFalse(decision.auto_submit_allowed)
        self.assertIn("explicit_authorization", decision.required_reviews)

    def test_score_review_and_reject_bands(self) -> None:
        review = self.decide(self.context(job_score=self.score(84)))
        self.assertEqual(review.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertIn("score_review", review.required_reviews)

        rejected = self.decide(self.context(job_score=self.score(69)))
        self.assertEqual(rejected.decision, PolicyDecision.DENIED)

    def test_high_priority_is_not_auto_authorized_in_supervised_mode(self) -> None:
        decision = self.decide(self.context(job_score=self.score(97)))
        self.assertEqual(decision.decision, PolicyDecision.ALLOWED)
        self.assertTrue(decision.requires_human_approval)
        self.assertFalse(decision.auto_submit_allowed)

    def test_hard_eligibility_failure_denies(self) -> None:
        decision = self.decide(self.context(eligibility=self.eligibility(CheckStatus.FAIL)))
        self.assertEqual(decision.decision, PolicyDecision.DENIED)

    def test_eligibility_review_requires_review(self) -> None:
        decision = self.decide(self.context(eligibility=self.eligibility(CheckStatus.REVIEW)))
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)

    def test_incomplete_or_unverified_candidate_reviews(self) -> None:
        self.assertEqual(
            self.decide(self.context(candidate_profile_complete=False)).decision,
            PolicyDecision.REVIEW_REQUIRED,
        )
        self.assertEqual(
            self.decide(self.context(candidate_information_verified=False)).decision,
            PolicyDecision.REVIEW_REQUIRED,
        )

    def test_missing_or_failed_documents_review(self) -> None:
        self.assertEqual(
            self.decide(self.context(documents=())).decision,
            PolicyDecision.REVIEW_REQUIRED,
        )
        failed = replace(self.document, validation_status=DocumentValidationStatus.FAILED)
        self.assertEqual(
            self.decide(self.context(documents=(failed,))).decision,
            PolicyDecision.REVIEW_REQUIRED,
        )

    def test_duplicate_denies(self) -> None:
        decision = self.decide(self.context(duplicate_exists=True))
        self.assertEqual(decision.decision, PolicyDecision.DENIED)

    def test_unsupported_ats_reviews(self) -> None:
        job = replace(self.job, ats_platform="workday")
        decision = self.decide(self.context(job=job))
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertIn("unsupported_ats", decision.required_reviews)

    def test_unverified_mandatory_answer_reviews_with_category(self) -> None:
        answer = replace(
            self.answer,
            answer_text=None,
            verified=False,
            review_required=True,
            policy_category=AnswerCategory.CRIMINAL_HISTORY,
        )
        decision = self.decide(self.context(answers=(answer,)))
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertIn("criminal_history", decision.required_reviews)

    def test_monthly_limit_denies(self) -> None:
        decision = self.decide(self.context(monthly_submissions=300))
        self.assertEqual(decision.decision, PolicyDecision.DENIED)

    def test_daily_limit_denies(self) -> None:
        decision = self.decide(self.context(daily_submissions=15))
        self.assertEqual(decision.decision, PolicyDecision.DENIED)

    def test_employer_daily_limit_denies(self) -> None:
        decision = self.decide(self.context(employer_submissions_today=1))
        self.assertEqual(decision.decision, PolicyDecision.DENIED)

    def test_employer_cooldown_denies(self) -> None:
        decision = self.decide(
            self.context(last_employer_submission_at=NOW - timedelta(days=5))
        )
        self.assertEqual(decision.decision, PolicyDecision.DENIED)

    def test_minimum_spacing_denies(self) -> None:
        decision = self.decide(self.context(last_submission_at=NOW - timedelta(seconds=10)))
        self.assertEqual(decision.decision, PolicyDecision.DENIED)

    def test_negative_counter_denies(self) -> None:
        decision = self.decide(self.context(monthly_submissions=-1))
        self.assertEqual(decision.decision, PolicyDecision.DENIED)


if __name__ == "__main__":
    unittest.main()
