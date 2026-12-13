from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from job_agent.agents import WorkflowOptions, WorkflowOrchestrator
from job_agent.applications.submission_service import SubmissionService
from job_agent.config import load_project_config
from job_agent.database import (
    ApplicationRepository,
    CandidateRepository,
    DocumentRepository,
    JobRepository,
    JobScoreRepository,
)
from job_agent.documents import DocumentClaim, DocumentGenerationError, DocumentValidationReport, GeneratedDocument
from job_agent.fixtures import load_jobs
from job_agent.models import (
    ApplicationStatus,
    DocumentType,
    DocumentValidationStatus,
    Market,
    VerificationStatus,
)
from tests.fakes import DeterministicEvaluator
from tests.support import (
    ROOT,
    all_markets_verified_candidate,
    make_document,
    seed_submitted_application,
    temporary_database,
)


class StaticSource:
    name = "static-test-source"

    def __init__(self, jobs):
        self._jobs = list(jobs)

    def discover(self):
        return list(self._jobs)


class WorkflowOrchestratorM5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-m5-workflow-")
        self.output = Path(self.tmp.name)
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(ROOT)
        self.candidate = all_markets_verified_candidate()
        CandidateRepository(self.db).save(self.candidate)
        self.all_jobs = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")
        self.job = replace(
            next(job for job in self.all_jobs if job.id == "job_cn_data_001"),
            ats_platform="greenhouse",
        )
        self.evaluator = DeterministicEvaluator(default_score=88.0)

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def orchestrator(self, *, source=None):
        return WorkflowOrchestrator(
            self.db,
            self.config,
            output_dir=self.output,
            evaluator=self.evaluator,
            discovery_sources=(source,) if source is not None else (),
        )

    def run_workflow(self, jobs=None, **options):
        return self.orchestrator().run(
            self.candidate.id,
            jobs=[self.job] if jobs is None else jobs,
            options=WorkflowOptions(**options),
        )

    def test_full_synthetic_pipeline_persists_ready_application_and_documents(self) -> None:
        result = self.run_workflow(dry_run=False)
        self.assertTrue(result.candidate_valid)
        self.assertEqual(result.discovered, 1)
        self.assertEqual(result.unique, 1)
        self.assertEqual(result.persisted, 1)
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "ready_for_human_review")
        self.assertTrue(outcome.eligible_for_human_review)
        self.assertEqual(outcome.submission_decision, "allowed")
        self.assertEqual(outcome.application_status, "ready")
        self.assertEqual(len(outcome.documents), 2)
        self.assertTrue(all(document.passed for document in outcome.documents))
        application = ApplicationRepository(self.db).get(outcome.application_id)
        self.assertIsNotNone(application)
        self.assertEqual(application.status, ApplicationStatus.READY)
        self.assertNotEqual(application.status, ApplicationStatus.SUBMITTED)
        documents = DocumentRepository(self.db).list_for_application(application.id)
        self.assertEqual(len(documents), 2)
        self.assertTrue(all(document.validation_status is DocumentValidationStatus.PASSED for document in documents))
        self.assertTrue(all(Path(document.file_path).exists() for document in documents))
        self.assertTrue(all(document.validation_report["candidate_version"] == self.candidate.version for document in documents))
        self.assertEqual(JobScoreRepository(self.db).latest_for_job(self.job.id).stage_b_score, 88.0)
        self.assertFalse(any(record.event_type == "submitted" for record in SubmissionService(self.db, self.config).audit.list_for_application(application.id)))
        self.assertEqual(result.documents_generated, 2)

    def test_dry_run_generates_valid_documents_without_application_or_document_rows(self) -> None:
        result = self.run_workflow(dry_run=True)
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "dry_run_ready")
        self.assertEqual(len(outcome.documents), 2)
        self.assertTrue(all(document.passed for document in outcome.documents))
        self.assertTrue(all(Path(document.pdf_path).exists() for document in outcome.documents))
        self.assertEqual(ApplicationRepository(self.db).list_for_candidate(self.candidate.id), [])
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM documents").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT count(*) FROM submission_permissions").fetchone()[0], 0)
        self.assertIn("policy_evaluation", outcome.skipped_steps)

    def test_discovery_source_is_used(self) -> None:
        source = StaticSource([self.job])
        result = self.orchestrator(source=source).run(
            self.candidate.id,
            options=WorkflowOptions(dry_run=False),
        )
        self.assertEqual(result.discovered, 1)
        self.assertEqual(result.persisted, 1)
        self.assertEqual(result.job_outcomes[0].job_id, self.job.id)

    def test_ineligible_job_is_excluded(self) -> None:
        closed = replace(self.job, id="job_closed_m5", source_job_id="closed-m5", is_open=False)
        result = self.run_workflow([closed], dry_run=False)
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "excluded")
        self.assertFalse(outcome.eligibility_passed)
        self.assertTrue(any("job_availability" in reason for reason in outcome.reasons))
        self.assertEqual(ApplicationRepository(self.db).list_for_candidate(self.candidate.id), [])

    def test_unknown_immigration_eligibility_requires_review(self) -> None:
        profiles = []
        for profile in self.candidate.immigration_profiles:
            if profile.market is Market.SG:
                profiles.append(replace(
                    profile,
                    work_permit_eligibility=None,
                    employer_sponsorship_available=None,
                    verification_status=VerificationStatus.VERIFIED,
                ))
            else:
                profiles.append(profile)
        candidate = replace(self.candidate, immigration_profiles=tuple(profiles))
        CandidateRepository(self.db).save(candidate)
        sg_job = next(job for job in self.all_jobs if job.id == "job_sg_data_001")
        result = self.orchestrator().run(
            candidate.id,
            jobs=[sg_job],
            options=WorkflowOptions(dry_run=False),
        )
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "review_required")
        self.assertTrue(outcome.eligibility_review_required)
        self.assertIn("immigration", " ".join(outcome.reasons))
        self.assertEqual(ApplicationRepository(self.db).list_for_candidate(candidate.id), [])

    def test_incomplete_candidate_profile_requires_review(self) -> None:
        salary = tuple(item for item in self.candidate.preferences.salary_expectations if item.market is not Market.CN)
        candidate = replace(
            self.candidate,
            preferences=replace(self.candidate.preferences, salary_expectations=salary),
        )
        CandidateRepository(self.db).save(candidate)
        result = self.orchestrator().run(
            candidate.id,
            jobs=[self.job],
            options=WorkflowOptions(dry_run=False),
        )
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "candidate_review")
        self.assertIn("salary_expectation.CN", " ".join(outcome.reasons))
        self.assertEqual(ApplicationRepository(self.db).list_for_candidate(candidate.id), [])

    def test_conflicted_candidate_facts_block_workflow(self) -> None:
        duplicate = replace(
            self.candidate.achievements[0],
            id="conflict-achievement-m5",
            evidence="other-evidence",
            verification_status=VerificationStatus.UNVERIFIED,
        )
        candidate = replace(self.candidate, achievements=tuple(self.candidate.achievements) + (duplicate,))
        CandidateRepository(self.db).save(candidate)
        result = self.orchestrator().run(
            candidate.id,
            jobs=[self.job],
            options=WorkflowOptions(dry_run=False),
        )
        self.assertFalse(result.candidate_valid)
        self.assertEqual(result.job_outcomes[0].outcome, "candidate_review")
        self.assertTrue(result.candidate_issues)
        self.assertEqual(ApplicationRepository(self.db).list_for_candidate(candidate.id), [])

    def test_duplicate_job_is_ingested_once(self) -> None:
        duplicate = replace(self.job, id="duplicate-source-m5", source="other-source", source_job_id="duplicate-m5")
        result = self.run_workflow([self.job, duplicate], dry_run=False)
        self.assertEqual(result.discovered, 2)
        self.assertEqual(result.unique, 1)
        self.assertEqual(len(result.job_outcomes), 1)
        self.assertEqual(len(ApplicationRepository(self.db).list_for_candidate(self.candidate.id)), 1)

    def test_missing_document_evidence_blocks_candidate_and_documents(self) -> None:
        achievement = replace(self.candidate.achievements[0], evidence=None)
        candidate = replace(
            self.candidate,
            achievements=(achievement,) + tuple(self.candidate.achievements[1:]),
        )
        CandidateRepository(self.db).save(candidate)
        result = self.orchestrator().run(
            candidate.id,
            jobs=[self.job],
            options=WorkflowOptions(dry_run=False),
        )
        self.assertFalse(result.candidate_valid)
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "candidate_review")
        self.assertEqual(outcome.documents, ())
        self.assertEqual(ApplicationRepository(self.db).list_for_candidate(candidate.id), [])

    def test_document_generation_failure_is_persisted_as_review(self) -> None:
        def fail_resume(*args, **kwargs):
            raise DocumentGenerationError("simulated production document failure")

        with patch("job_agent.agents.orchestrator.DocumentGenerationService.generate_resume", side_effect=fail_resume):
            result = self.run_workflow(dry_run=False)
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "review_required")
        self.assertEqual(outcome.application_status, "review_required")
        self.assertTrue(any(not document.passed for document in outcome.documents))
        application = ApplicationRepository(self.db).get(outcome.application_id)
        self.assertEqual(application.status, ApplicationStatus.REVIEW_REQUIRED)

    def test_failed_document_validation_marks_application_for_review(self) -> None:
        failed_report = DocumentValidationReport(
            passed=False,
            claims_checked=1,
            evidence_ids=("ach_synthetic_001",),
            candidate_version=self.candidate.version,
            job_id=self.job.id,
        )
        failed_document = GeneratedDocument(
            document_type=DocumentType.RESUME,
            version=1,
            text="unsupported claim",
            claims=(DocumentClaim("bad", "achievement", "unsupported claim", "ach_synthetic_001"),),
            validation_report=failed_report,
            pdf_path="",
            docx_path="",
        )

        with patch(
            "job_agent.agents.orchestrator.DocumentGenerationService.generate_resume",
            return_value=failed_document,
        ):
            result = self.run_workflow(dry_run=False)
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "review_required")
        self.assertTrue(any(document.document_type == "resume" and not document.passed for document in outcome.documents))
        application = ApplicationRepository(self.db).get(outcome.application_id)
        self.assertEqual(application.status, ApplicationStatus.REVIEW_REQUIRED)

    def test_document_regeneration_preserves_versions(self) -> None:
        first = self.run_workflow(dry_run=False)
        app_id = first.job_outcomes[0].application_id
        first_docs = DocumentRepository(self.db).list_for_application(app_id)
        self.assertEqual({document.version for document in first_docs}, {1})

        second = self.run_workflow(dry_run=False, regenerate_documents=True)
        second_docs = DocumentRepository(self.db).list_for_application(app_id)
        self.assertEqual(len(second_docs), 4)
        self.assertEqual({document.version for document in second_docs}, {1, 2})
        self.assertTrue(all(Path(document.file_path).exists() for document in first_docs))
        self.assertTrue(all(Path(document.file_path).exists() for document in second_docs))

    def test_candidate_evidence_change_invalidates_old_versions_and_requires_review(self) -> None:
        first = self.run_workflow(dry_run=False)
        app_id = first.job_outcomes[0].application_id
        CandidateRepository(self.db).save(replace(self.candidate, version=2))
        second = self.run_workflow(dry_run=False)
        documents = DocumentRepository(self.db).list_for_application(app_id)
        versions = sorted(document.version for document in documents)
        self.assertEqual(versions, [1, 1, 2, 2])
        old = [document for document in documents if document.version == 1]
        new = [document for document in documents if document.version == 2]
        self.assertTrue(all(document.validation_status is DocumentValidationStatus.PENDING for document in old))
        self.assertTrue(all(document.validation_status is DocumentValidationStatus.PASSED for document in new))
        self.assertEqual(second.job_outcomes[0].outcome, "review_required")
        self.assertFalse(second.job_outcomes[0].eligible_for_human_review)

    def test_application_version_change_after_approval_invalidates_human_authorization(self) -> None:
        first = self.run_workflow(dry_run=False)
        app_id = first.job_outcomes[0].application_id
        service = SubmissionService(self.db, self.config)
        evaluation = service.evaluate(app_id)
        self.assertTrue(evaluation.eligible_for_human_approval)
        service.authorize(
            app_id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        self.assertTrue(service.evaluate(app_id).human_authorized)
        self.run_workflow(dry_run=False, regenerate_documents=True)
        self.assertFalse(service.evaluate(app_id).human_authorized)

    def test_application_creation_failure_is_structured_and_not_partial(self) -> None:
        orchestrator = self.orchestrator()

        def fail_create(*args, **kwargs):
            raise RuntimeError("simulated application insert failure")

        with patch.object(orchestrator.applications, "create", side_effect=fail_create):
            result = orchestrator.run(
                self.candidate.id,
                jobs=[self.job],
                options=WorkflowOptions(dry_run=False),
            )
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.outcome, "failed")
        self.assertIn("Application creation failed", " ".join(outcome.reasons))
        self.assertEqual(ApplicationRepository(self.db).list_for_candidate(self.candidate.id), [])

    def test_interrupted_workflow_can_restart_and_complete(self) -> None:
        with patch(
            "job_agent.agents.orchestrator.DocumentGenerationService.generate_resume",
            side_effect=DocumentGenerationError("simulated interruption"),
        ):
            interrupted = self.run_workflow(dry_run=False)
        app_id = interrupted.job_outcomes[0].application_id
        self.assertEqual(interrupted.job_outcomes[0].outcome, "review_required")
        self.assertIsNotNone(ApplicationRepository(self.db).get(app_id))

        resumed = self.run_workflow(dry_run=False)
        self.assertEqual(resumed.job_outcomes[0].application_id, app_id)
        self.assertEqual(resumed.job_outcomes[0].outcome, "ready_for_human_review")
        self.assertEqual(ApplicationRepository(self.db).get(app_id).status, ApplicationStatus.READY)
        self.assertEqual(len(DocumentRepository(self.db).list_for_application(app_id)), 2)

    def test_repeated_execution_is_idempotent(self) -> None:
        first = self.run_workflow(dry_run=False)
        app_id = first.job_outcomes[0].application_id
        first_docs = DocumentRepository(self.db).list_for_application(app_id)
        second = self.run_workflow(dry_run=False)
        self.assertEqual(second.job_outcomes[0].application_id, app_id)
        second_docs = DocumentRepository(self.db).list_for_application(app_id)
        self.assertEqual(len(second_docs), len(first_docs))
        self.assertEqual({document.version for document in second_docs}, {1})
        self.assertTrue(all(document.reused for document in second.job_outcomes[0].documents))

    def test_monthly_limit_of_300_blocks_eligibility_for_human_review(self) -> None:
        jobs_repo = JobRepository(self.db)
        submitted_at = datetime.now(timezone.utc).replace(day=1, hour=12).isoformat()
        for index in range(300):
            source_job = replace(
                self.job,
                id=f"monthly-limit-{index}",
                source="monthly-limit",
                source_job_id=f"monthly-limit-{index}",
                employer=f"Monthly Employer {index}",
                apply_url=f"https://example.test/monthly/{index}",
            )
            jobs_repo.upsert(source_job)
            seed_submitted_application(
                self.db,
                job=source_job,
                candidate_id=self.candidate.id,
                submitted_at=submitted_at,
            )
        result = self.run_workflow(dry_run=False)
        outcome = result.job_outcomes[0]
        self.assertEqual(outcome.submission_decision, "denied")
        self.assertFalse(outcome.eligible_for_human_review)
        self.assertTrue(any("monthly" in reason.lower() for reason in outcome.reasons))
        self.assertNotEqual(ApplicationRepository(self.db).get(outcome.application_id).status, ApplicationStatus.SUBMITTED)

    def test_no_workflow_path_submits_or_contacts_an_employer(self) -> None:
        result = self.run_workflow(dry_run=False)
        outcome = result.job_outcomes[0]
        application = ApplicationRepository(self.db).get(outcome.application_id)
        self.assertNotEqual(application.status, ApplicationStatus.SUBMITTED)
        service = SubmissionService(self.db, self.config)
        self.assertFalse(any(record.event_type == "submitted" for record in service.audit.list_for_application(application.id)))
        permission = service.permissions.get(application.id, str(self.config.submission_policy.version))
        self.assertFalse(permission.human_approved)
        self.assertFalse(hasattr(service, "submit"))


if __name__ == "__main__":
    unittest.main()
