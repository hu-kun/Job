from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
import zipfile

from job_agent.applications.submission_service import SubmissionService
from job_agent.config import load_project_config
from job_agent.database import (
    ApplicationAnswerRepository,
    ApplicationRepository,
    CandidateRepository,
    DocumentRepository,
    JobRepository,
    JobScoreRepository,
)
from job_agent.documents import (
    DocumentClaim,
    DocumentGenerationError,
    DocumentGenerationService,
    DocumentValidationService,
    InsufficientEvidenceError,
)
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.models import (
    ApplicationStatus,
    DocumentValidationStatus,
    JobScore,
    VerificationStatus,
)
from tests.support import make_application, make_answer, temporary_database


ROOT = Path(__file__).resolve().parents[1]


class DocumentGeneration4BTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-4b-doc-")
        self.output = Path(self.tmp.name)
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(ROOT)
        self.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        CandidateRepository(self.db).save(self.candidate)
        self.job = replace(
            next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_cn_data_001"),
            ats_platform="greenhouse",
        )
        JobRepository(self.db).upsert(self.job)
        JobScoreRepository(self.db).create(
            JobScore(
                job_id=self.job.id,
                stage_b_score=95,
                explanation="QA generation score",
                scoring_model="qa",
                prompt_version="qa-v1",
                scored_at="2026-12-13T00:00:00Z",
                job_description_snapshot=self.job.description,
            )
        )
        self.application = make_application(job=self.job, candidate_id=self.candidate.id)
        ApplicationRepository(self.db).create(self.application)
        self.docs = DocumentRepository(self.db)
        self.generator = DocumentGenerationService(self.output, self.docs)

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_resume_generation_creates_docx_pdf_and_validated_record(self) -> None:
        generated = self.generator.generate_resume(
            self.candidate,
            self.job,
            application_id=self.application.id,
        )
        self.assertTrue(Path(generated.pdf_path).exists())
        self.assertTrue(Path(generated.docx_path).exists())
        self.assertTrue(Path(generated.pdf_path).read_bytes().startswith(b"%PDF-1.4"))
        self.assertIn(b"Alex Chen", Path(generated.pdf_path).read_bytes())
        with zipfile.ZipFile(generated.docx_path) as archive:
            self.assertIn("word/document.xml", archive.namelist())
            self.assertIn("Dragon Synthetic Data", archive.read("word/document.xml").decode("utf-8"))
        self.assertTrue(generated.validation_report.passed)
        self.assertEqual(generated.validation_report.candidate_version, self.candidate.version)
        self.assertEqual(generated.claims[0].evidence_id, generated.claims[0].evidence_id)
        self.assertTrue(all(claim.evidence_id for claim in generated.claims))
        stored = self.docs.list_for_application(self.application.id)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0].validation_status, DocumentValidationStatus.PASSED)
        self.assertTrue(stored[0].validation_report["validated"])
        self.assertEqual(stored[0].validation_report["docx_path"], generated.docx_path)

    def test_cover_letter_generation(self) -> None:
        generated = self.generator.generate_cover_letter(
            self.candidate,
            self.job,
            application_id=self.application.id,
        )
        self.assertTrue(generated.validation_report.passed)
        self.assertIn(self.job.employer, generated.text)
        self.assertTrue(Path(generated.pdf_path).exists())
        self.assertTrue(Path(generated.docx_path).exists())

    def test_unsupported_claim_and_number_are_rejected(self) -> None:
        text = "Reduced cloud spend by 99%."
        claim = DocumentClaim(
            "bad",
            "achievement",
            "Reduced cloud spend by 99%",
            "ach_synthetic_001",
        )
        report = DocumentValidationService().validate(text, [claim], self.candidate)
        self.assertFalse(report.passed)
        self.assertIn("not present", report.findings[0].reason)

    def test_candidate_validation_failure_blocks_generation(self) -> None:
        invalid = replace(self.candidate, identity=replace(self.candidate.identity, email="bad-email"))
        with self.assertRaises(DocumentGenerationError):
            self.generator.generate_resume(invalid, self.job)

    def test_claim_validation_is_reproducible(self) -> None:
        first = self.generator.generate_resume(self.candidate, self.job)
        second = self.generator.generate_resume(self.candidate, self.job)
        self.assertEqual(first.text, second.text)
        self.assertEqual(Path(first.pdf_path).read_bytes(), Path(second.pdf_path).read_bytes())
        self.assertEqual(Path(first.docx_path).read_bytes(), Path(second.docx_path).read_bytes())

    def test_insufficient_evidence_raises(self) -> None:
        employment = tuple(
            replace(item, verification_status=VerificationStatus.UNVERIFIED)
            for item in self.candidate.employment
        )
        achievements = tuple(
            replace(item, verification_status=VerificationStatus.UNVERIFIED, evidence=None)
            for item in self.candidate.achievements
        )
        skills = tuple(
            replace(item, verification_status=VerificationStatus.UNVERIFIED, evidence=None)
            for item in self.candidate.skills
        )
        education = tuple(replace(item, verification_status=VerificationStatus.UNVERIFIED) for item in self.candidate.education)
        research = tuple(replace(item, verification_status=VerificationStatus.UNVERIFIED) for item in self.candidate.research)
        candidate = replace(
            self.candidate,
            employment=employment,
            achievements=achievements,
            skills=skills,
            education=education,
            research=research,
        )
        with self.assertRaises(InsufficientEvidenceError):
            self.generator.generate_resume(candidate, self.job)

    def test_document_versions_are_preserved(self) -> None:
        first = self.generator.generate_resume(
            self.candidate,
            self.job,
            application_id=self.application.id,
        )
        second = self.generator.generate_resume(
            self.candidate,
            self.job,
            application_id=self.application.id,
        )
        self.assertEqual(first.version, 1)
        self.assertEqual(second.version, 2)
        stored = self.docs.list_for_application(self.application.id)
        self.assertEqual(len(stored), 2)
        self.assertEqual({item.version for item in stored}, {1, 2})

    def test_full_synthetic_application_preparation(self) -> None:
        self.generator.generate_resume(self.candidate, self.job, application_id=self.application.id)
        self.generator.generate_cover_letter(self.candidate, self.job, application_id=self.application.id)
        answer_repo = ApplicationAnswerRepository(self.db)
        answer_repo.create(
            make_answer(
                application_id=self.application.id,
                question_key="qa",
                question_text="QA",
                answer_text="Verified answer",
            )
        )
        service = SubmissionService(self.db, self.config)
        evaluation = service.evaluate(self.application.id)
        self.assertTrue(evaluation.eligible_for_human_approval)
        self.assertEqual(evaluation.preview_decision.decision.value, "allowed")
        service.authorize(
            self.application.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        service.begin_submission(self.application.id)
        result = service.record_submission_outcome(self.application.id, "captcha")
        self.assertEqual(result.status.value, "review_required")

    def test_candidate_evidence_change_invalidates_document_validation(self) -> None:
        self.generator.generate_resume(
            self.candidate,
            self.job,
            application_id=self.application.id,
        )
        updated = replace(self.candidate, version=2)
        CandidateRepository(self.db).save(updated)
        invalidated = self.docs.invalidate_for_candidate_version(self.candidate.id, 2)
        self.assertEqual(invalidated, 1)
        stored = self.docs.list_for_application(self.application.id)
        self.assertEqual(stored[0].validation_status, DocumentValidationStatus.PENDING)
        self.assertFalse(stored[0].validation_report["validated"])

    def test_document_change_invalidates_previous_human_approval(self) -> None:
        answer_repo = ApplicationAnswerRepository(self.db)
        answer_repo.create(
            make_answer(
                application_id=self.application.id,
                question_key="qa",
                question_text="QA",
                answer_text="Verified answer",
            )
        )
        self.generator.generate_resume(self.candidate, self.job, application_id=self.application.id)
        self.generator.generate_cover_letter(self.candidate, self.job, application_id=self.application.id)
        service = SubmissionService(self.db, self.config)
        evaluation = service.evaluate(self.application.id)
        self.assertTrue(evaluation.eligible_for_human_approval)
        service.authorize(
            self.application.id,
            actor="qa-human",
            source="human_cli",
            expected_fingerprint=evaluation.authorization_fingerprint,
        )
        self.assertTrue(service.evaluate(self.application.id).human_authorized)

        self.generator.generate_resume(self.candidate, self.job, application_id=self.application.id)
        after = service.evaluate(self.application.id)
        self.assertFalse(after.human_authorized)
        self.assertEqual(after.decision.decision.value, "review_required")


if __name__ == "__main__":
    unittest.main()
