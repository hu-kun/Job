from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import unittest

from job_agent.database import CandidateRepository, DocumentRepository
from job_agent.documents import (
    DocumentClaim,
    DocumentValidationService,
)
from job_agent.fixtures import load_candidate
from job_agent.models import DocumentValidationStatus, VerificationStatus
from tests.support import ROOT, make_document, temporary_database


class DocumentValidationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        cls.employment = next(item for item in cls.candidate.employment if item.id == "emp_synthetic_002")
        cls.achievement = next(item for item in cls.candidate.achievements if item.id == "ach_synthetic_001")
        cls.skill = next(item for item in cls.candidate.skills if item.name == "Python")
        cls.education = cls.candidate.education[0]
        cls.research = cls.candidate.research[0]
        cls.text = "\n".join([
            cls.employment.employer,
            cls.employment.title,
            f"{cls.employment.start_date} to {cls.employment.end_date}",
            cls.achievement.description,
            cls.skill.name,
            cls.education.institution,
            cls.research.institution,
        ])

    def claims(self) -> list[DocumentClaim]:
        return [
            DocumentClaim("c1", "employer", self.employment.employer, self.employment.id),
            DocumentClaim("c2", "title", self.employment.title, self.employment.id),
            DocumentClaim(
                "c3",
                "date_range",
                f"{self.employment.start_date} to {self.employment.end_date}",
                self.employment.id,
            ),
            DocumentClaim("c4", "achievement", self.achievement.description, self.achievement.id),
            DocumentClaim("c5", "skill", self.skill.name, self.skill.id),
            DocumentClaim("c6", "education", self.education.institution, self.education.id),
            DocumentClaim("c7", "research", self.research.institution, self.research.id),
        ]

    def test_valid_document_claims_pass(self) -> None:
        report = DocumentValidationService().validate(self.text, self.claims(), self.candidate)
        self.assertTrue(report.passed)
        self.assertEqual(report.claims_checked, 7)
        self.assertTrue(report.as_dict()["validated"])
        self.assertTrue(report.as_dict()["evidence_ids"])

    def test_unsupported_number_fails(self) -> None:
        claim = DocumentClaim(
            "bad-number",
            "achievement",
            "Reduced cloud spend by 99%",
            self.achievement.id,
        )
        report = DocumentValidationService().validate(
            self.text + "\nReduced cloud spend by 99%",
            [claim],
            self.candidate,
        )
        self.assertFalse(report.passed)
        self.assertIn("not present", report.findings[0].reason)

    def test_unknown_evidence_id_fails(self) -> None:
        claim = DocumentClaim("bad-evidence", "skill", "Python", "missing-evidence")
        report = DocumentValidationService().validate(self.text, [claim], self.candidate)
        self.assertFalse(report.passed)
        self.assertIn("does not map", report.findings[0].reason)

    def test_claim_not_in_document_fails(self) -> None:
        claim = DocumentClaim("not-in-doc", "skill", "Python", self.skill.id)
        report = DocumentValidationService().validate("Unrelated document text", [claim], self.candidate)
        self.assertFalse(report.passed)
        self.assertIn("does not appear", report.findings[0].reason)

    def test_empty_claims_fail(self) -> None:
        report = DocumentValidationService().validate(self.text, [], self.candidate)
        self.assertFalse(report.passed)
        self.assertEqual(report.claims_checked, 0)

    def test_unverified_evidence_fails(self) -> None:
        employment = replace(self.employment, verification_status=VerificationStatus.UNVERIFIED)
        candidate = replace(
            self.candidate,
            employment=tuple(employment if item.id == employment.id else item for item in self.candidate.employment),
        )
        claim = DocumentClaim("unverified", "employer", employment.employer, employment.id)
        report = DocumentValidationService().validate(self.text, [claim], candidate)
        self.assertFalse(report.passed)
        self.assertIn("does not map", report.findings[0].reason)

    def test_repository_rejects_false_passed_report(self) -> None:
        with temporary_database() as db:
            CandidateRepository(db).save(self.candidate)
            document = make_document(
                candidate_id=self.candidate.id,
                application_id=None,
                job_id=None,
                validation_status=DocumentValidationStatus.PASSED,
            )
            document = replace(document, validation_report={"validated": True})
            with self.assertRaises(ValueError):
                DocumentRepository(db).create(document)

    def test_repository_accepts_validated_report_and_updates_status(self) -> None:
        with temporary_database() as db:
            CandidateRepository(db).save(self.candidate)
            report = DocumentValidationService().validate(self.text, self.claims(), self.candidate)
            document = make_document(
                candidate_id=self.candidate.id,
                application_id=None,
                job_id=None,
                validation_status=DocumentValidationStatus.PENDING,
            )
            document = replace(document, validation_report=report.as_dict())
            repo = DocumentRepository(db)
            repo.create(document)
            updated = repo.update_validation(
                document.id,
                DocumentValidationStatus.PASSED,
                report.as_dict(),
            )
            self.assertEqual(updated.validation_status, DocumentValidationStatus.PASSED)
            with self.assertRaises(ValueError):
                repo.update_validation(document.id, DocumentValidationStatus.PASSED, {"validated": True})


if __name__ == "__main__":
    unittest.main()
