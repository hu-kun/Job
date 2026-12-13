from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.fixtures import load_jobs
from job_agent.models import (
    CheckStatus,
    DocumentType,
    DocumentValidationStatus,
    EligibilityCheck,
    EligibilityResult,
    JobScore,
    PolicyDecision,
    SubmissionContext,
)
from job_agent.policies import SubmissionPolicyEngine
from job_agent.documents import DocumentClaim, DocumentValidationService
from job_agent.fixtures import load_candidate
from tests.support import ROOT, all_markets_verified_candidate, make_answer, make_application, make_document


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class DocumentValidationQATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.candidate = all_markets_verified_candidate()
        cls.job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_sg_data_001")
        cls.application = make_application(job=cls.job, candidate_id=cls.candidate.id)
        cls.answer = make_answer(
            application_id=cls.application.id,
            question_key="qa",
            question_text="QA question",
            answer_text="QA answer",
        )
        cls.score = JobScore(
            job_id=cls.job.id,
            stage_b_score=95,
            explanation="QA",
            scoring_model="qa",
            prompt_version="qa",
            scored_at="2026-12-13T00:00:00Z",
            job_description_snapshot=cls.job.description,
        )
        cls.eligibility = EligibilityResult((EligibilityCheck("qa", CheckStatus.PASS, "qa"),))

    def context(self, documents):
        return SubmissionContext(
            application=self.application,
            job=self.job,
            job_score=self.score,
            eligibility=self.eligibility,
            candidate=self.candidate,
            documents=documents,
            answers=(self.answer,),
            candidate_profile_complete=True,
            candidate_information_verified=True,
            duplicate_exists=False,
            monthly_submissions=0,
            daily_submissions=0,
            employer_submissions_today=0,
            now=NOW,
            explicit_authorization=True,
        )

    def decide(self, documents):
        return SubmissionPolicyEngine(self.config.submission_policy).evaluate(self.context(documents))

    def test_missing_documents_block(self) -> None:
        decision = self.decide(())
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertIn("unverified_information", decision.required_reviews)

    def test_failed_document_validation_blocks(self) -> None:
        document = make_document(
            candidate_id=self.candidate.id,
            application_id=self.application.id,
            job_id=self.job.id,
            validation_status=DocumentValidationStatus.FAILED,
        )
        decision = self.decide((document,))
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)

    def test_cover_letter_without_resume_blocks(self) -> None:
        document = make_document(
            candidate_id=self.candidate.id,
            application_id=self.application.id,
            job_id=self.job.id,
            document_type=DocumentType.COVER_LETTER,
        )
        decision = self.decide((document,))
        self.assertEqual(decision.decision, PolicyDecision.REVIEW_REQUIRED)

    def test_valid_resume_allows_supervised_preparation(self) -> None:
        document = make_document(
            candidate_id=self.candidate.id,
            application_id=self.application.id,
            job_id=self.job.id,
            document_type=DocumentType.RESUME,
        )
        decision = self.decide((document,))
        self.assertEqual(decision.decision, PolicyDecision.ALLOWED)
        self.assertTrue(decision.requires_human_approval)
        self.assertFalse(decision.auto_submit_allowed)

    def test_unsupported_resume_claims_are_rejected(self) -> None:
        candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        report = DocumentValidationService().validate(
            "Reduced cloud spend by 99%.",
            [DocumentClaim("bad", "achievement", "Reduced cloud spend by 99%", "ach_synthetic_001")],
            candidate,
        )
        self.assertFalse(report.passed)
        self.assertIn("not present", report.findings[0].reason)


if __name__ == "__main__":
    unittest.main()
