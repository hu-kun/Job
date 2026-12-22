from __future__ import annotations

from tests.support import seed_candidate

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from job_agent.applications.outcomes import SubmissionOutcome, SubmissionProtectionError
from job_agent.applications.submission_service import (
    SubmissionNotAuthorized,
    SubmissionService,
    SubmissionServiceError,
)
from job_agent.config import load_project_config
from job_agent.database import (
    ApplicationAnswerRepository,
    ApplicationRepository,
    CandidateRepository,
    DocumentRepository,
    JobRepository,
    JobScoreRepository,
)
from job_agent.fixtures import load_jobs
from job_agent.models import (
    ApplicationStatus,
    AnswerCategory,
    JobScore,
    PolicyDecision,
)
from tests.fakes import SyntheticDocumentGenerator
from tests.support import (
    ROOT,
    all_markets_verified_candidate,
    make_answer,
    make_application,
    seed_submitted_application,
    temporary_database,
)


class SubmissionServiceQATests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-qa-submission-")
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(ROOT)
        self.candidate = all_markets_verified_candidate()
        seed_candidate(self.db, self.candidate)
        self.job = replace(
            next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_cn_data_001"),
            ats_platform="greenhouse",
        )
        JobRepository(self.db).upsert(self.job)
        JobScoreRepository(self.db).create(
            JobScore(
                job_id=self.job.id,
                stage_b_score=95,
                explanation="QA submission-service score",
                scoring_model="qa",
                prompt_version="qa-v1",
                scored_at="2026-12-13T00:00:00Z",
                job_description_snapshot=self.job.description,
            )
        )
        self.app = make_application(job=self.job, candidate_id=self.candidate.id)
        ApplicationRepository(self.db).create(self.app)
        generator = SyntheticDocumentGenerator()
        output = Path(self.tmp.name)
        for document in (
            generator.generate_resume(self.candidate, self.job, output),
            generator.generate_cover_letter(self.candidate, self.job, output),
        ):
            DocumentRepository(self.db).create(replace(document, application_id=self.app.id))
        self.answer_repo = ApplicationAnswerRepository(self.db)
        self.answer_repo.create(
            make_answer(
                application_id=self.app.id,
                question_key="qa-required",
                question_text="QA required question",
                answer_text="QA verified answer",
            )
        )

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def service(self) -> SubmissionService:
        return SubmissionService(self.db, self.config)

    def test_evaluate_normal_and_human_authorization(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.app.id)
        self.assertTrue(evaluation.eligible_for_human_approval)
        self.assertFalse(evaluation.human_authorized)
        self.assertEqual(evaluation.decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertEqual(evaluation.preview_decision.decision, PolicyDecision.ALLOWED)
        self.assertIsNotNone(evaluation.authorization_fingerprint)

        authorized = service.authorize(
            self.app.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        self.assertTrue(authorized.human_authorized)
        self.assertEqual(authorized.decision.decision, PolicyDecision.ALLOWED)
        permission = service.permissions.get(self.app.id, str(self.config.submission_policy.version))
        assert permission is not None
        self.assertTrue(permission.human_approved)
        self.assertEqual(permission.approved_by, "qa-human")
        self.assertIsNotNone(permission.audit_ref)
        audit = service.audit.list_for_application(self.app.id)
        self.assertTrue(any(record.event_type == "human_authorization" for record in audit))
        self.assertTrue(service.audit.verify_chain())

    def test_authorization_rejects_ai_source_and_wrong_fingerprint(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.app.id)
        with self.assertRaises(SubmissionNotAuthorized):
            service.authorize(
                self.app.id,
                actor="AI",
                source="deepseek",
                expected_fingerprint=evaluation.authorization_fingerprint,
            )
        with self.assertRaises(SubmissionNotAuthorized):
            service.authorize(
                self.app.id,
                actor="qa-human",
                source="human_cli",
                expected_fingerprint="wrong",
            )

    def test_materials_change_invalidates_authorization(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.app.id)
        service.authorize(
            self.app.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        self.assertTrue(service.evaluate(self.app.id).human_authorized)

        self.answer_repo.create(
            make_answer(
                application_id=self.app.id,
                question_key="qa-new-required",
                question_text="New required question",
                answer_text="New answer",
            )
        )
        invalidated = service.evaluate(self.app.id)
        self.assertFalse(invalidated.human_authorized)
        self.assertEqual(invalidated.decision.decision, PolicyDecision.REVIEW_REQUIRED)
        service.begin_submission(self.app.id)
        with self.assertRaises(SubmissionNotAuthorized):
            service.record_submission_outcome(
                self.app.id,
                SubmissionOutcome.SUBMITTED,
                confirmation_evidence="qa-confirmation",
            )

    def test_missing_score_blocks_evaluation(self) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM job_scores WHERE job_id = ?", (self.job.id,))
        evaluation = self.service().evaluate(self.app.id)
        self.assertEqual(evaluation.decision.decision, PolicyDecision.DENIED)
        self.assertIn("No job score", evaluation.reasons[0])

    def test_invalid_document_report_blocks_even_if_status_is_passed(self) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE documents SET validation_report_json = '{\"validated\": true}' WHERE application_id = ?",
                (self.app.id,),
            )
        evaluation = self.service().evaluate(self.app.id)
        self.assertEqual(evaluation.decision.decision, PolicyDecision.REVIEW_REQUIRED)
        self.assertFalse(evaluation.eligible_for_human_approval)

    def test_unverified_required_answer_blocks_human_approval(self) -> None:
        self.answer_repo.create(
            make_answer(
                application_id=self.app.id,
                question_key="qa-criminal",
                question_text="Criminal history",
                answer_text=None,
                category=AnswerCategory.CRIMINAL_HISTORY,
                verified=False,
                review_required=True,
            )
        )
        evaluation = self.service().evaluate(self.app.id)
        self.assertFalse(evaluation.eligible_for_human_approval)
        self.assertEqual(evaluation.decision.decision, PolicyDecision.REVIEW_REQUIRED)

    def test_direct_submitted_creation_and_transition_are_forbidden(self) -> None:
        with self.assertRaises(SubmissionProtectionError):
            ApplicationRepository(self.db).create(
                make_application(
                    job=self.job,
                    candidate_id=self.candidate.id,
                    status=ApplicationStatus.SUBMITTED,
                )
            )
        with self.assertRaises(SubmissionProtectionError):
            ApplicationRepository(self.db).update_status(self.app.id, ApplicationStatus.SUBMITTED)

    def test_failed_and_captcha_outcomes_never_submit(self) -> None:
        service = self.service()
        service.begin_submission(self.app.id)
        failed = service.record_submission_outcome(
            self.app.id,
            SubmissionOutcome.FAILED,
            confirmation_evidence="form error",
        )
        self.assertEqual(failed.status, ApplicationStatus.FAILED)
        self.assertNotEqual(failed.status, ApplicationStatus.SUBMITTED)

        service2 = self.service()
        with self.assertRaises(SubmissionServiceError):
            # Already failed, cannot begin from FAILED.
            service2.begin_submission(self.app.id)

    def test_captcha_outcome_requires_human_review(self) -> None:
        service = self.service()
        service.begin_submission(self.app.id)
        result = service.record_submission_outcome(self.app.id, SubmissionOutcome.CAPTCHA)
        self.assertEqual(result.status, ApplicationStatus.REVIEW_REQUIRED)

    def test_interrupted_operation_recovers_authorization(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.app.id)
        service.authorize(
            self.app.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        service.begin_submission(self.app.id)
        restarted = self.service()
        recovered = restarted.evaluate(self.app.id)
        self.assertTrue(recovered.human_authorized)
        result = restarted.record_submission_outcome(
            self.app.id,
            SubmissionOutcome.SUBMITTED,
            confirmation_evidence="qa-thanks-page",
        )
        self.assertEqual(result.status, ApplicationStatus.SUBMITTED)
        self.assertIsNotNone(result.submitted_at)
        self.assertTrue(restarted.audit.verify_chain())

    def test_submitted_application_cannot_be_reopened(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.app.id)
        service.authorize(
            self.app.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        service.begin_submission(self.app.id)
        service.record_submission_outcome(
            self.app.id,
            SubmissionOutcome.SUBMITTED,
            confirmation_evidence="qa-thanks-page",
        )
        with self.assertRaises(Exception):
            service.begin_submission(self.app.id)

    def test_repeated_success_outcome_does_not_submit_twice(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.app.id)
        service.authorize(
            self.app.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        service.begin_submission(self.app.id)
        service.record_submission_outcome(
            self.app.id,
            SubmissionOutcome.SUBMITTED,
            confirmation_evidence="qa-thanks-page",
        )
        with self.assertRaises(SubmissionNotAuthorized):
            service.record_submission_outcome(
                self.app.id,
                SubmissionOutcome.SUBMITTED,
                confirmation_evidence="qa-second-confirmation",
            )
        stored = ApplicationRepository(self.db).get(self.app.id)
        assert stored is not None
        self.assertEqual(stored.status, ApplicationStatus.SUBMITTED)

    def test_limit_is_read_from_database_not_callers(self) -> None:
        # Seed exactly 300 prior submissions with unique jobs using the test-only
        # historical fixture, then verify the service reads the DB counter.
        for index in range(300):
            job = replace(
                self.job,
                id=f"qa_limit_{index}",
                source="qa_limit",
                source_job_id=f"limit-{index}",
                employer=f"QA Limit Employer {index}",
                title="Data Engineer",
                apply_url=f"https://qa-limit.example.test/jobs/{index}",
                posting_url=f"https://qa-limit.example.test/jobs/{index}",
                ats_platform="greenhouse",
            )
            JobRepository(self.db).upsert(job)
            seed_submitted_application(
                self.db,
                job=job,
                candidate_id=self.candidate.id,
                submitted_at="2026-12-13T01:00:00Z",
            )
        evaluation = self.service().evaluate(self.app.id)
        self.assertFalse(evaluation.eligible_for_human_approval)
        self.assertEqual(evaluation.decision.decision, PolicyDecision.DENIED)


if __name__ == "__main__":
    unittest.main()
