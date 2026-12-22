from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from job_agent.candidate.provenance import EvidenceIntegrityError, EvidenceService
from job_agent.config import load_project_config
from job_agent.database import ApplicationRepository, CandidateRepository, JobRepository
from job_agent.documents import document_is_current
from job_agent.evaluation.assessment import job_content_hash
from job_agent.fixtures import load_jobs
from job_agent.models import DocumentValidationStatus
from tests.support import ROOT, all_markets_verified_candidate, make_application, seed_candidate, temporary_database

PDF = b"%PDF-1.4\nenforcement\n%%EOF\n"


class Phase64EnforcementTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-64-")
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
        self.evidence = EvidenceService(self.db, Path(self.tmp.name) / "evidence")

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def source(self, name: str = "artifact.pdf") -> Path:
        path = Path(self.tmp.name) / name
        path.write_bytes(PDF)
        return path

    def test_orchestrator_constructs_with_evidence_service(self) -> None:
        from job_agent.agents import WorkflowOrchestrator
        from tests.fakes import DeterministicEvaluator
        orchestrator = WorkflowOrchestrator(
            self.db, self.config, output_dir=Path(self.tmp.name) / "out",
            evaluator=DeterministicEvaluator(default_score=88.0),
        )
        self.assertIsInstance(orchestrator.evidence_service, EvidenceService)

    def test_evidence_link_failure_rolls_back_link_and_version(self) -> None:
        evidence = self.evidence.ingest_file(self.candidate.id, self.source())
        before = CandidateRepository(self.db).get(self.candidate.id).version
        with patch.object(self.evidence, "invalidate_for_evidence_change", side_effect=RuntimeError("forced")):
            with self.assertRaises(RuntimeError):
                self.evidence.link_evidence(
                    self.candidate.id, evidence.id, "achievement",
                    self.candidate.achievements[0].id, fact_key="description",
                )
        self.assertEqual(CandidateRepository(self.db).get(self.candidate.id).version, before)
        self.assertEqual(
            self.evidence.repo.list_links_for_record(
                self.candidate.id, "achievement", self.candidate.achievements[0].id
            ),
            [],
        )

    def test_invalid_artifact_is_rejected_before_link(self) -> None:
        evidence = self.evidence.ingest_file(self.candidate.id, self.source())
        (self.evidence.storage.root / evidence.relative_path).write_bytes(b"corrupt")
        with self.assertRaises(EvidenceIntegrityError):
            self.evidence.link_evidence(
                self.candidate.id, evidence.id, "achievement",
                self.candidate.achievements[0].id, fact_key="description",
            )


    def test_package_injects_evidence_service_into_generator(self) -> None:
        from job_agent.applications.package import ApplicationPackageService
        service = ApplicationPackageService(
            self.db, self.config, output_dir=Path(self.tmp.name) / "package"
        )
        self.assertIsInstance(service.evidence_service, EvidenceService)
        application = make_application(job=self.job, candidate_id=self.candidate.id)
        ApplicationRepository(self.db).create(application)
        captured = {}

        class FakeGenerator:
            def __init__(self, *args, **kwargs):
                captured.update(kwargs)

            def generate_resume(self, *args, **kwargs):
                return type("R", (), {"document_record": None})()

            def generate_cover_letter(self, *args, **kwargs):
                return type("R", (), {"document_record": None})()

        with patch("job_agent.applications.package.DocumentGenerationService", FakeGenerator):
            service._prepare_documents(
                self.candidate, self.job, application, regenerate_documents=True
            )
        self.assertIsInstance(captured.get("evidence_service"), EvidenceService)

    def test_queue_document_task_injects_evidence_service(self) -> None:
        from job_agent.queue.preparation import PreparationService
        from tests.fakes import DeterministicEvaluator
        application = make_application(job=self.job, candidate_id=self.candidate.id)
        ApplicationRepository(self.db).create(application)
        service = PreparationService(
            self.db, self.config,
            evaluator=DeterministicEvaluator(default_score=88.0),
            output_dir=str(Path(self.tmp.name) / "queue"),
        )
        captured = {}

        class FakeGenerator:
            def __init__(self, *args, **kwargs):
                captured.update(kwargs)

            def generate_resume(self, *args, **kwargs):
                return type("R", (), {"version": 1, "pdf_path": "a", "docx_path": "b"})()

            def generate_cover_letter(self, *args, **kwargs):
                return type("R", (), {"version": 1, "pdf_path": "a", "docx_path": "b"})()

        task = type("Task", (), {
            "application_id": application.id,
            "candidate_id": self.candidate.id,
            "job_id": self.job.id,
        })()
        with patch("job_agent.queue.preparation.DocumentGenerationService", FakeGenerator):
            service._generate_documents(task)
        self.assertIsInstance(captured.get("evidence_service"), EvidenceService)

    def test_document_reuse_rejects_corrupted_evidence_provenance(self) -> None:
        from job_agent.documents import GENERATION_POLICY_VERSION
        evidence = self.evidence.ingest_file(self.candidate.id, self.source("reuse.pdf"))
        self.evidence.link_evidence(
            self.candidate.id, evidence.id, "achievement",
            self.candidate.achievements[0].id, fact_key="description",
        )
        self.evidence.verify_field(
            self.candidate.id, "achievement", self.candidate.achievements[0].id,
            "description", evidence.id, actor="qa-human", reason="reuse test",
        )
        candidate = CandidateRepository(self.db).get(self.candidate.id)

        class Doc:
            validation_status = DocumentValidationStatus.PASSED
            validation_report = {
                "validated": True,
                "candidate_version": candidate.version,
                "job_id": "job_cn_data_001",
                "job_content_hash": job_content_hash(self.job),
                "generation_policy_version": GENERATION_POLICY_VERSION,
                "generation_evidence_ids": [evidence.id],
            }
        document = Doc()
        self.assertTrue(document_is_current(document, candidate, self.job, self.evidence))
        (self.evidence.storage.root / evidence.relative_path).write_bytes(b"corrupt")
        self.assertFalse(document_is_current(document, candidate, self.job, self.evidence))

    def test_document_reuse_requires_current_provenance(self) -> None:
        class Doc:
            validation_status = DocumentValidationStatus.PASSED
            validation_report = {
                "validated": True,
                "candidate_version": 1,
                "job_id": "job_cn_data_001",
                "job_content_hash": job_content_hash(self.job),
                "generation_policy_version": "document-generation-v3-private-paths",
            }
        candidate = replace(self.candidate, version=1)
        document = Doc()
        self.assertTrue(document_is_current(document, candidate, self.job))
        self.assertFalse(document_is_current(document, replace(candidate, version=2), self.job))
        self.assertFalse(document_is_current(document, candidate, replace(self.job, title="Changed")))
        document.validation_report = dict(document.validation_report, generation_policy_version="old")
        self.assertFalse(document_is_current(document, candidate, self.job))

    def test_transaction_rollback_keeps_audit_chain_valid(self) -> None:
        evidence = self.evidence.ingest_file(self.candidate.id, self.source("audit.pdf"))
        before_events = list(self.evidence.audit.audit.list_for_candidate(self.candidate.id))
        with patch.object(self.evidence, "invalidate_for_evidence_change", side_effect=RuntimeError("forced")):
            with self.assertRaises(RuntimeError):
                self.evidence.link_evidence(
                    self.candidate.id, evidence.id, "achievement",
                    self.candidate.achievements[0].id, fact_key="description",
                )
        self.assertEqual(
            list(self.evidence.audit.audit.list_for_candidate(self.candidate.id)), before_events
        )
        self.assertTrue(self.evidence.audit.audit.verify_chain())


if __name__ == "__main__":
    unittest.main()
