from __future__ import annotations

from tests.support import seed_candidate

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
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
from job_agent.models import ApplicationStatus, JobScore
from tests.fakes import SyntheticDocumentGenerator
from tests.support import (
    ROOT,
    all_markets_verified_candidate,
    make_answer,
    make_application,
    temporary_database,
)


class TransactionIntegrityM5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-m5-txn-")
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
                explanation="M5 transaction score",
                scoring_model="qa",
                prompt_version="qa-v1",
                scored_at="2026-12-13T00:00:00Z",
                job_description_snapshot=self.job.description,
            )
        )
        self.application = make_application(job=self.job, candidate_id=self.candidate.id)
        ApplicationRepository(self.db).create(self.application)
        output = Path(self.tmp.name)
        generator = SyntheticDocumentGenerator()
        for document in (
            generator.generate_resume(self.candidate, self.job, output),
            generator.generate_cover_letter(self.candidate, self.job, output),
        ):
            DocumentRepository(self.db).create(replace(document, application_id=self.application.id))
        ApplicationAnswerRepository(self.db).create(
            make_answer(
                application_id=self.application.id,
                question_key="qa-required",
                question_text="QA required question",
                answer_text="QA verified answer",
            )
        )
        self.application_version = ApplicationRepository(self.db).get(self.application.id).version

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def service(self) -> SubmissionService:
        return SubmissionService(self.db, self.config)

    def _authorize(self, service: SubmissionService):
        evaluation = service.evaluate(self.application.id)
        return service.authorize(
            self.application.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        ), evaluation

    def test_authorization_rolls_back_permission_when_audit_write_fails(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.application.id)
        original_append = service.audit.append
        original_audit_count = len(service.audit.list_for_application(self.application.id))

        def fail_audit(*args, **kwargs):
            raise RuntimeError("simulated audit failure")

        service.audit.append = fail_audit  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            service.authorize(
                self.application.id,
                actor="qa-human",
                source="human_cli",
                expected_fingerprint=evaluation.authorization_fingerprint,
            )
        service.audit.append = original_append  # type: ignore[method-assign]

        permission = service.permissions.get(self.application.id, str(self.config.submission_policy.version))
        self.assertIsNotNone(permission)
        self.assertFalse(permission.human_approved)
        self.assertIsNone(permission.audit_ref)
        self.assertEqual(len(service.audit.list_for_application(self.application.id)), original_audit_count)
        self.assertTrue(service.audit.verify_chain())
        self.assertEqual(service.apps.get(self.application.id).version, self.application_version)

    def test_submission_confirmation_rolls_back_status_when_audit_write_fails(self) -> None:
        service = self.service()
        self._authorize(service)
        service.begin_submission(self.application.id)
        applying_version = service.apps.get(self.application.id).version
        original_append = service.audit.append

        def fail_audit(*args, **kwargs):
            raise RuntimeError("simulated audit failure")

        service.audit.append = fail_audit  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            service.record_submission_outcome(
                self.application.id,
                SubmissionOutcome.SUBMITTED,
                confirmation_evidence="local synthetic confirmation",
            )
        service.audit.append = original_append  # type: ignore[method-assign]

        current = service.apps.get(self.application.id)
        self.assertEqual(current.status, ApplicationStatus.APPLYING)
        self.assertEqual(current.version, applying_version)
        self.assertFalse(any(record.event_type == "submitted" for record in service.audit.list_for_application(self.application.id)))
        self.assertTrue(service.audit.verify_chain())

        # The interrupted operation is recoverable after the injected failure.
        recovered = service.record_submission_outcome(
            self.application.id,
            SubmissionOutcome.SUBMITTED,
            confirmation_evidence="local synthetic confirmation",
        )
        self.assertEqual(recovered.status, ApplicationStatus.SUBMITTED)
        self.assertEqual(
            sum(1 for record in service.audit.list_for_application(self.application.id) if record.event_type == "submitted"),
            1,
        )
        self.assertTrue(service.audit.verify_chain())

    def test_repeated_authorization_with_same_fingerprint_is_idempotent(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.application.id)
        first = service.authorize(
            self.application.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        second = service.authorize(
            self.application.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        self.assertTrue(first.human_authorized)
        self.assertTrue(second.human_authorized)
        self.assertEqual(
            sum(1 for record in service.audit.list_for_application(self.application.id) if record.event_type == "human_authorization"),
            1,
        )
        permission = service.permissions.get(self.application.id, str(self.config.submission_policy.version))
        self.assertIsNotNone(permission)
        self.assertTrue(permission.human_approved)
        self.assertTrue(service.audit.verify_chain())

    def test_authorization_cannot_be_overwritten_by_a_different_actor(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.application.id)
        service.authorize(
            self.application.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        with self.assertRaises(SubmissionNotAuthorized):
            service.authorize(
                self.application.id,
                actor="another-human",
                source="human_cli",
                expected_fingerprint=evaluation.authorization_fingerprint,
            )
        permission = service.permissions.get(self.application.id, str(self.config.submission_policy.version))
        self.assertIsNotNone(permission)
        self.assertEqual(permission.approved_by, "qa-human")
        self.assertTrue(service.audit.verify_chain())

    def test_concurrent_authorizations_create_one_consistent_approval(self) -> None:
        def authorize_once() -> str:
            service = SubmissionService(self.db, self.config)
            evaluation = service.evaluate(self.application.id)
            result = service.authorize(
                self.application.id,
                actor="qa-human",
                source="human_cli",
                expected_fingerprint=evaluation.authorization_fingerprint,
            )
            return result.authorization_fingerprint or ""

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(authorize_once) for _ in range(2)]
            results = [future.result(timeout=20) for future in futures]

        self.assertEqual(len([value for value in results if value]), 2)
        service = self.service()
        permission = service.permissions.get(self.application.id, str(self.config.submission_policy.version))
        self.assertIsNotNone(permission)
        self.assertTrue(permission.human_approved)
        self.assertEqual(
            sum(1 for record in service.audit.list_for_application(self.application.id) if record.event_type == "human_authorization"),
            1,
        )
        self.assertTrue(service.audit.verify_chain())

    def test_concurrent_submission_confirmation_confirms_once(self) -> None:
        service = self.service()
        self._authorize(service)
        service.begin_submission(self.application.id)

        def submit_once():
            worker = SubmissionService(self.db, self.config)
            try:
                application = worker.record_submission_outcome(
                    self.application.id,
                    SubmissionOutcome.SUBMITTED,
                    confirmation_evidence="local synthetic confirmation",
                )
                return application.status
            except (SubmissionNotAuthorized, SubmissionProtectionError, SubmissionServiceError) as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(submit_once) for _ in range(2)]
            results = [future.result(timeout=20) for future in futures]

        self.assertTrue(any(result == ApplicationStatus.SUBMITTED for result in results))
        self.assertTrue(any(isinstance(result, Exception) for result in results))
        service = self.service()
        self.assertEqual(service.apps.get(self.application.id).status, ApplicationStatus.SUBMITTED)
        self.assertEqual(
            sum(1 for record in service.audit.list_for_application(self.application.id) if record.event_type == "submitted"),
            1,
        )
        self.assertTrue(service.audit.verify_chain())

    def test_audit_chain_survives_rollback_and_remains_append_only(self) -> None:
        service = self.service()
        evaluation = service.evaluate(self.application.id)
        original_append = service.audit.append

        def fail_audit(*args, **kwargs):
            raise RuntimeError("simulated audit failure")

        service.audit.append = fail_audit  # type: ignore[method-assign]
        with self.assertRaises(RuntimeError):
            service.authorize(
                self.application.id,
                actor="qa-human",
                source="human_cli",
                expected_fingerprint=evaluation.authorization_fingerprint,
            )
        service.audit.append = original_append  # type: ignore[method-assign]
        self.assertTrue(service.audit.verify_chain())
        self.assertEqual(service.apps.get(self.application.id).version, self.application_version)
        self.assertEqual(service.apps.get(self.application.id).status, self.application.status)


if __name__ == "__main__":
    unittest.main()
