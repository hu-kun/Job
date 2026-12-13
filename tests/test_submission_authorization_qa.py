from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.fixtures import load_jobs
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
from tests.support import all_markets_verified_candidate


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class SubmissionAuthorizationQATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.candidate = all_markets_verified_candidate()
        cls.job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_sg_data_001")
        cls.application = ApplicationRecord(
            id="qa-app",
            job_id=cls.job.id,
            candidate_id=cls.candidate.id,
            status=ApplicationStatus.READY,
            application_url=cls.job.apply_url,
            ats_platform=cls.job.ats_platform,
        )
        cls.document = DocumentRecord(
            id="qa-doc",
            application_id=cls.application.id,
            job_id=cls.job.id,
            candidate_id=cls.candidate.id,
            document_type=DocumentType.RESUME,
            version=1,
            file_path="data/generated/qa-resume.md",
            file_format=DocumentFormat.MD,
            content_hash="qa-hash",
            validation_status=DocumentValidationStatus.PASSED,
        )
        cls.answer = ApplicationAnswerRecord(
            id="qa-answer",
            application_id=cls.application.id,
            question_key="sg_work_authorization",
            question_text="Are you authorized to work in Singapore?",
            answer_text="No; require Employment Pass sponsorship",
            source="verified_candidate_record",
            verified=True,
            policy_category=AnswerCategory.IMMIGRATION,
        )

    def score(self, value: float = 95) -> JobScore:
        return JobScore(
            job_id=self.job.id,
            stage_b_score=value,
            explanation="QA high score",
            scoring_model="qa-model",
            prompt_version="qa-prompt-v1",
            scored_at="2026-12-13T00:00:00Z",
            job_description_snapshot=self.job.description,
        )

    def eligibility(self, status: CheckStatus = CheckStatus.PASS) -> EligibilityResult:
        return EligibilityResult((EligibilityCheck("qa", status, "QA check"),))

    def context(self, **overrides) -> SubmissionContext:
        base = SubmissionContext(
            application=self.application,
            job=self.job,
            job_score=self.score(),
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

    def decide(self, context: SubmissionContext, policy=None):
        return SubmissionPolicyEngine(policy or self.config.submission_policy).evaluate(context)

    def test_high_ai_score_alone_cannot_authorize(self) -> None:
        decision = self.decide(self.context(explicit_authorization=False))
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertFalse(decision.eligible)
        self.assertFalse(decision.auto_submit_allowed)
        self.assertIn("explicit_authorization", decision.required_reviews)

    def test_supervised_mode_requires_human_even_when_all_checks_pass(self) -> None:
        decision = self.decide(self.context())
        self.assertEqual(decision.decision, PolicyDecision.ALLOWED)
        self.assertTrue(decision.eligible)
        self.assertFalse(decision.auto_submit_allowed)
        self.assertTrue(decision.requires_human_approval)
        self.assertEqual(decision.mode, SubmissionMode.SUPERVISED)

    def test_selective_mode_requires_explicit_authorization(self) -> None:
        policy = replace(
            self.config.submission_policy,
            mode=SubmissionMode.SELECTIVE_AUTO,
            auto_submit_enabled=True,
        )
        no_auth = self.decide(self.context(explicit_authorization=False), policy=policy)
        self.assertEqual(no_auth.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertFalse(no_auth.auto_submit_allowed)

        authorized = self.decide(self.context(explicit_authorization=True), policy=policy)
        self.assertTrue(authorized.auto_submit_allowed)
        self.assertFalse(authorized.requires_human_approval)

    def test_unknown_immigration_blocks_automatic_submission(self) -> None:
        # The production synthetic candidate intentionally has an unverified/unknown SG profile.
        from job_agent.fixtures import load_candidate

        unknown_candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        context = self.context(
            candidate=unknown_candidate,
            eligibility=EligibilityResult((EligibilityCheck("immigration", CheckStatus.REVIEW, "unknown"),)),
        )
        decision = self.decide(context)
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertFalse(decision.auto_submit_allowed)
        self.assertIn("immigration_uncertainty", decision.required_reviews)

    def test_missing_candidate_information_blocks(self) -> None:
        decision = self.decide(self.context(candidate_profile_complete=False))
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertFalse(decision.eligible)

    def test_duplicate_blocks(self) -> None:
        decision = self.decide(self.context(duplicate_exists=True))
        self.assertEqual(decision.decision, PolicyDecision.DENIED)

    def test_unsupported_ats_blocks_auto_submission(self) -> None:
        job = replace(self.job, ats_platform="workday")
        decision = self.decide(self.context(job=job))
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertIn("unsupported_ats", decision.required_reviews)

    def test_limits_cannot_be_bypassed(self) -> None:
        self.assertEqual(
            self.decide(self.context(monthly_submissions=300)).decision,
            PolicyDecision.DENIED,
        )
        self.assertEqual(
            self.decide(self.context(daily_submissions=15)).decision,
            PolicyDecision.DENIED,
        )
        self.assertEqual(
            self.decide(self.context(monthly_submissions=-1)).decision,
            PolicyDecision.DENIED,
        )

    def test_test_configuration_keeps_real_submission_disabled(self) -> None:
        self.assertEqual(self.config.submission_policy.mode, SubmissionMode.SUPERVISED)
        self.assertFalse(self.config.submission_policy.auto_submit_enabled)
        self.assertFalse(self.config.settings.browser.captcha_bypass)
        self.assertFalse(self.config.settings.deepseek.allow_submission_authorization)


if __name__ == "__main__":
    unittest.main()
