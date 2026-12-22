from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from job_agent.candidate import CandidateKnowledgeBaseValidator, EvidenceService
from job_agent.candidate.provenance import EvidenceIntegrityError
from job_agent.config import load_project_config
from job_agent.database import CandidateRepository, JobRepository
from job_agent.documents import DocumentGenerationError, DocumentGenerationService, InsufficientEvidenceError
from job_agent.fixtures import load_jobs
from job_agent.models import VerificationStatus
from tests.support import ROOT, all_markets_verified_candidate, seed_candidate, temporary_database

PDF = b"%PDF-1.4\nstructured evidence\n%%EOF\n"


class StructuredEvidenceGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-structured-evidence-")
        self.output = Path(self.tmp.name) / "generated"
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(ROOT)
        base = all_markets_verified_candidate()
        # Start with no legacy evidence strings and no pre-verified records.
        self.candidate = replace(
            base,
            education=tuple(replace(item, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for item in base.education),
            employment=tuple(replace(item, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for item in base.employment),
            achievements=tuple(replace(item, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for item in base.achievements),
            skills=tuple(replace(item, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for item in base.skills),
            research=tuple(replace(item, evidence=None, verification_status=VerificationStatus.UNVERIFIED) for item in base.research),
        )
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

    def source(self, name: str = "evidence.pdf") -> Path:
        path = Path(self.tmp.name) / name
        path.write_bytes(PDF)
        return path

    def verify(self, record_type: str, record_id: str, field_name: str):
        evidence = self.evidence.ingest_file(self.candidate.id, self.source())
        self.evidence.link_evidence(
            self.candidate.id, evidence.id, record_type, record_id, fact_key=field_name
        )
        self.evidence.verify_field(
            self.candidate.id, record_type, record_id, field_name, evidence.id,
            actor="qa-human", reason="field evidence test",
        )
        return evidence

    def candidate_from_db(self):
        return CandidateRepository(self.db).get(self.candidate.id)

    def generator(self):
        return DocumentGenerationService(
            self.output,
            evidence_service=self.evidence,
        )

    def test_valid_structured_link_is_included_without_legacy_evidence(self) -> None:
        achievement = self.candidate.achievements[0]
        self.verify("achievement", achievement.id, "description")
        candidate = self.candidate_from_db()
        self.assertIsNone(candidate.achievements[0].evidence)
        generated = self.generator().generate_resume(candidate, self.job)
        self.assertIn(achievement.description, generated.text)
        self.assertTrue(generated.validation_report.passed)
        self.assertTrue(any(claim.evidence_id == achievement.id for claim in generated.claims))

    def test_verified_without_evidence_is_rejected(self) -> None:
        candidate = replace(
            self.candidate,
            achievements=(replace(self.candidate.achievements[0], verification_status=VerificationStatus.VERIFIED, evidence=None),),
        )
        seed_candidate(self.db, candidate)
        with self.assertRaises((DocumentGenerationError, InsufficientEvidenceError)):
            self.generator().generate_resume(self.candidate_from_db(), self.job)

    def test_cv_fact_is_included_without_evidence_review(self) -> None:
        valid = self.candidate.achievements[0]
        self.verify("achievement", valid.id, "description")
        excluded = self.candidate.employment[0]
        evidence = self.evidence.ingest_file(self.candidate.id, self.source("employment.pdf"))
        self.evidence.link_evidence(
            self.candidate.id, evidence.id, "employment", excluded.id, fact_key="employer"
        )
        generated = self.generator().generate_resume(self.candidate_from_db(), self.job)
        self.assertIn(excluded.employer, generated.text)
        self.assertIn(excluded.title, generated.text)

    def test_evidence_owned_by_another_candidate_is_rejected(self) -> None:
        other = replace(
            self.candidate, id="candidate-other-evidence",
            identity=replace(self.candidate.identity, email="other-evidence@example.test"),
            education=(), employment=(), achievements=(), skills=(), research=(),
            immigration_profiles=(), resumes=(), cover_letter_templates=(), verified_answers=(),
        )
        seed_candidate(self.db, other)
        other_evidence = self.evidence.ingest_file(other.id, self.source("other.pdf"))
        # Simulate an invalid cross-candidate link at the repository layer.
        from job_agent.candidate.provenance import CandidateProvenanceRepository, EvidenceLinkRecord
        from job_agent.models import new_id, utc_now
        CandidateProvenanceRepository(self.db).insert_link(EvidenceLinkRecord(
            id=new_id("evidence_link"), evidence_id=other_evidence.id,
            candidate_id=self.candidate.id, record_type="achievement",
            record_id=self.candidate.achievements[0].id, fact_key="", created_at=utc_now(),
        ))
        self.assertEqual(
            self.evidence.valid_evidence_ids(
                self.candidate.id, "achievement", self.candidate.achievements[0].id
            ),
            (),
        )

    def test_deleted_evidence_does_not_remove_cv_fact(self) -> None:
        achievement = self.candidate.achievements[0]
        evidence = self.verify("achievement", achievement.id, "description")
        self.evidence.delete_evidence(self.candidate.id, evidence.id, actor="qa-human", reason="deleted")
        generated = self.generator().generate_resume(self.candidate_from_db(), self.job)
        self.assertIn(achievement.description, generated.text)

    def test_resume_and_cover_letter_follow_same_structured_rules(self) -> None:
        achievement = self.candidate.achievements[0]
        self.verify("achievement", achievement.id, "description")
        candidate = self.candidate_from_db()
        generator = self.generator()
        resume = generator.generate_resume(candidate, self.job)
        cover = generator.generate_cover_letter(candidate, self.job)
        self.assertIn(achievement.description, resume.text)
        self.assertIn(achievement.description, cover.text)
        self.assertTrue(resume.validation_report.passed)
        self.assertTrue(cover.validation_report.passed)


    def test_cv_employment_is_included_without_field_review(self) -> None:
        achievement = self.candidate.achievements[0]
        self.verify("achievement", achievement.id, "description")
        employment = self.candidate.employment[0]
        self.verify("employment", employment.id, "employer")
        generated = self.generator().generate_resume(self.candidate_from_db(), self.job)
        self.assertIn(employment.employer, generated.text)

    def test_cv_summary_is_included_without_field_review(self) -> None:
        achievement = self.candidate.achievements[0]
        self.verify("achievement", achievement.id, "description")
        employment = self.candidate.employment[0]
        self.verify("employment", employment.id, "employer")
        self.verify("employment", employment.id, "title")
        generated = self.generator().generate_resume(self.candidate_from_db(), self.job)
        self.assertIn(employment.employer, generated.text)
        self.assertIn(employment.summary, generated.text)

    def test_cv_title_is_included_without_date_review(self) -> None:
        achievement = self.candidate.achievements[0]
        self.verify("achievement", achievement.id, "description")
        employment = self.candidate.employment[0]
        self.verify("employment", employment.id, "start_date")
        self.verify("employment", employment.id, "end_date")
        generated = self.generator().generate_resume(self.candidate_from_db(), self.job)
        self.assertIn(employment.employer, generated.text)

    def test_invalid_artifact_rejected_before_linking(self) -> None:
        evidence = self.evidence.ingest_file(self.candidate.id, self.source("bad-link.pdf"))
        stored = self.evidence.storage.root / evidence.relative_path
        stored.write_bytes(b"corrupted")
        with self.assertRaises(EvidenceIntegrityError):
            self.evidence.link_evidence(
                self.candidate.id, evidence.id, "achievement",
                self.candidate.achievements[0].id, fact_key="description",
            )

    def test_corrupted_evidence_invalidates_field(self) -> None:
        achievement = self.candidate.achievements[0]
        evidence = self.verify("achievement", achievement.id, "description")
        stored = self.evidence.storage.root / evidence.relative_path
        stored.write_bytes(b"corrupted")
        self.assertEqual(
            self.evidence.valid_field_evidence_ids(
                self.candidate.id, "achievement", achievement.id, "description"
            ),
            (),
        )

    def test_mixed_valid_and_invalid_links_uses_only_valid_evidence(self) -> None:
        achievement = self.candidate.achievements[0]
        valid = self.verify("achievement", achievement.id, "description")
        second_source = Path(self.tmp.name) / "second.pdf"
        second_source.write_bytes(PDF + b"second")
        second = self.evidence.ingest_file(
            self.candidate.id, second_source, source_label="second.pdf"
        )
        self.evidence.link_evidence(
            self.candidate.id, second.id, "achievement", achievement.id, fact_key="description"
        )
        self.evidence.verify_field(
            self.candidate.id, "achievement", achievement.id, "description", second.id,
            actor="qa-human", reason="second evidence",
        )
        (self.evidence.storage.root / second.relative_path).write_bytes(b"corrupted")
        self.assertEqual(
            self.evidence.valid_field_evidence_ids(
                self.candidate.id, "achievement", achievement.id, "description"
            ),
            (valid.id,),
        )
        generated = self.generator().generate_resume(self.candidate_from_db(), self.job)
        self.assertIn(achievement.description, generated.text)


    def test_unlinked_evidence_does_not_remove_cv_fact(self) -> None:
        achievement = self.candidate.achievements[0]
        self.verify("achievement", achievement.id, "description")
        links = self.evidence.repo.list_links_for_record(
            self.candidate.id, "achievement", achievement.id
        )
        self.evidence.unlink_evidence(
            self.candidate.id, "achievement", achievement.id,
            evidence_id=links[0].evidence_id, field_name="description",
            actor="qa-human", reason="unlink test",
        )
        self.assertEqual(
            self.evidence.valid_field_evidence_ids(
                self.candidate.id, "achievement", achievement.id, "description"
            ),
            (),
        )
        generated = self.generator().generate_resume(self.candidate_from_db(), self.job)
        self.assertIn(achievement.description, generated.text)

    def test_structured_resolver_supplies_evidence_for_generation(self) -> None:
        achievement = self.candidate.achievements[0]
        self.verify("achievement", achievement.id, "description")
        generated = self.generator().generate_resume(self.candidate_from_db(), self.job)
        self.assertTrue(generated.validation_report.passed)
        self.assertIn(achievement.description, generated.text)


if __name__ == "__main__":
    unittest.main()
