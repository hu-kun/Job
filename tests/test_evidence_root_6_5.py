from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from job_agent.candidate import EvidenceService, EvidenceValidationError
from job_agent.config import load_project_config
from job_agent.database import CandidateRepository, JobRepository
from job_agent.documents import DocumentGenerationService
from job_agent.fixtures import load_jobs
from job_agent.models import VerificationStatus
from tests.support import ROOT, all_markets_verified_candidate, seed_candidate, temporary_database

PDF = b"%PDF-1.4\ncanonical evidence root\n%%EOF\n"


class CanonicalEvidenceRootTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-evidence-root-")
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(ROOT)
        base = all_markets_verified_candidate()
        self.candidate = replace(
            base,
            education=tuple(replace(i, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for i in base.education),
            employment=tuple(replace(i, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for i in base.employment),
            achievements=tuple(replace(i, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for i in base.achievements),
            skills=tuple(replace(i, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for i in base.skills),
            research=tuple(replace(i, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for i in base.research),
        )
        seed_candidate(self.db, self.candidate)
        self.job = replace(
            next(j for j in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if j.id == "job_cn_data_001"),
            ats_platform="greenhouse",
        )
        JobRepository(self.db).upsert(self.job)
        self.private_root = Path(self.tmp.name) / "private"
        self.evidence_root = self.private_root / "evidence"
        self.evidence = EvidenceService(
            self.db, self.evidence_root, private_root=self.private_root
        )

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def source(self, name: str = "resume.pdf") -> Path:
        path = Path(self.tmp.name) / name
        path.write_bytes(PDF)
        return path

    def test_configured_evidence_root_is_canonical_private_root(self) -> None:
        self.assertEqual(
            self.config.settings.paths.evidence_dir,
            self.config.settings.paths.private_dir / "evidence",
        )
        self.assertEqual(
            self.config.settings.paths.private_dir,
            (ROOT / "data/private").resolve(),
        )
        self.assertTrue(
            self.config.settings.paths.evidence_dir.is_relative_to(
                self.config.settings.paths.private_dir
            )
        )

    def test_evidence_root_outside_private_root_is_rejected(self) -> None:
        with self.assertRaises(EvidenceValidationError):
            EvidenceService(
                self.db,
                Path(self.tmp.name) / "outside-evidence",
                private_root=self.private_root,
            )

    def test_onboarding_private_evidence_can_be_used_by_document_generation(self) -> None:
        evidence = self.evidence.ingest_file(self.candidate.id, self.source())
        achievement = self.candidate.achievements[0]
        self.evidence.link_evidence(
            self.candidate.id, evidence.id, "achievement", achievement.id,
            fact_key="description",
        )
        self.evidence.verify_field(
            self.candidate.id, "achievement", achievement.id, "description",
            evidence.id, actor="qa-human", reason="canonical root test",
        )
        generated = DocumentGenerationService(
            Path(self.tmp.name) / "generated",
            evidence_service=self.evidence,
        ).generate_resume(CandidateRepository(self.db).get(self.candidate.id), self.job)
        self.assertIn(achievement.description, generated.text)
        self.assertTrue(generated.validation_report.passed)

    def test_reingesting_identical_deleted_evidence_fails_closed(self) -> None:
        evidence = self.evidence.ingest_file(self.candidate.id, self.source("deleted.pdf"))
        self.evidence.delete_evidence(
            self.candidate.id, evidence.id, actor="qa-human", reason="dedupe test"
        )
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, self.source("deleted.pdf"))
        self.assertEqual(
            len(self.evidence.repo.list_evidence(self.candidate.id)), 1
        )


if __name__ == "__main__":
    unittest.main()
