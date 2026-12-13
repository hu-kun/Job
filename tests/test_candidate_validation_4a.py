from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import unittest

from job_agent.candidate import (
    CandidateKnowledgeBaseValidator,
    FactVerificationState,
)
from job_agent.fixtures import load_candidate
from job_agent.models import VerificationStatus


ROOT = Path(__file__).resolve().parents[1]


class CandidateValidation4ATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        cls.validator = CandidateKnowledgeBaseValidator()

    def report(self, candidate=None):
        return self.validator.validate(candidate or self.candidate)

    def test_valid_synthetic_profile_passes_and_facts_have_provenance(self) -> None:
        report = self.report()
        self.assertTrue(report.passed, [issue.message for issue in report.issues if issue.severity == "error"])
        self.assertTrue(report.facts)
        self.assertTrue(report.facts_by_id())
        fact = report.facts_by_id()["employment:emp_synthetic_002:employer"]
        self.assertEqual(fact.verification_state, FactVerificationState.VERIFIED)
        self.assertEqual(fact.evidence_ids, ("synthetic_offer_letter_002",))
        self.assertEqual(fact.evidence_source, "candidate_profile")
        self.assertEqual(fact.candidate_id, self.candidate.id)
        self.assertEqual(fact.profile_version, self.candidate.version)
        self.assertTrue(fact.created_at)
        self.assertTrue(fact.updated_at)

    def test_invalid_and_missing_email(self) -> None:
        invalid = replace(self.candidate, identity=replace(self.candidate.identity, email="not-an-email"))
        report = self.report(invalid)
        self.assertFalse(report.passed)
        self.assertTrue(any(issue.code == "invalid_email" for issue in report.issues))

        missing = replace(self.candidate, identity=replace(self.candidate.identity, email=""))
        report = self.report(missing)
        self.assertFalse(report.passed)
        self.assertTrue(any(issue.code == "missing_email" for issue in report.issues))
        self.assertIn("identity:email", report.unknown_fact_ids)

    def test_invalid_employment_dates_and_order(self) -> None:
        employment = list(self.candidate.employment)
        employment[1] = replace(employment[1], start_date="2024-13")
        candidate = replace(self.candidate, employment=tuple(employment))
        report = self.report(candidate)
        self.assertTrue(any(issue.code == "invalid_date" for issue in report.issues))

        employment[1] = replace(employment[1], start_date="2023-01", end_date="2020-01")
        candidate = replace(self.candidate, employment=tuple(employment))
        report = self.report(candidate)
        self.assertTrue(any(issue.code == "date_order" for issue in report.issues))

    def test_education_date_order(self) -> None:
        education = list(self.candidate.education)
        education[0] = replace(education[0], start_date="2020", end_date="2018")
        candidate = replace(self.candidate, education=tuple(education))
        report = self.report(candidate)
        self.assertTrue(any(issue.code == "date_order" for issue in report.issues))

    def test_overlapping_employment_flags_review_unless_concurrent(self) -> None:
        base = self.candidate.employment[0]
        overlap = replace(
            base,
            id="emp_overlap",
            employer="Overlap Synthetic",
            title="Advisor",
            start_date="2022-01",
            end_date="2022-12",
            evidence="synthetic_overlap_evidence",
        )
        candidate = replace(self.candidate, employment=tuple(self.candidate.employment) + (overlap,))
        report = self.report(candidate)
        self.assertTrue(any(issue.code == "overlapping_employment" for issue in report.issues))

        concurrent = replace(overlap, allows_concurrent=True)
        candidate = replace(self.candidate, employment=tuple(self.candidate.employment) + (concurrent,))
        report = self.report(candidate)
        self.assertFalse(any(issue.code == "overlapping_employment" for issue in report.issues))

    def test_duplicate_evidence_identifier_is_reported(self) -> None:
        skills = list(self.candidate.skills)
        skills[0] = replace(skills[0], evidence="evidence-1;evidence-1")
        candidate = replace(self.candidate, skills=tuple(skills))
        report = self.report(candidate)
        self.assertTrue(any(issue.code == "duplicate_evidence_id" for issue in report.issues))
        self.assertIn("skill:skill_001:name", report.duplicate_evidence_ids)

    def test_conflicting_duplicate_skill_is_flagged_not_deleted(self) -> None:
        duplicate = replace(
            self.candidate.skills[0],
            id="skill_conflict",
            evidence="different_evidence",
            verification_status=VerificationStatus.UNVERIFIED,
        )
        candidate = replace(self.candidate, skills=tuple(self.candidate.skills) + (duplicate,))
        report = self.report(candidate)
        self.assertTrue(any(issue.code == "conflicting_facts" for issue in report.issues))
        self.assertIn("skill:skill_001:name", report.conflicted_fact_ids)
        self.assertIn("skill:skill_conflict:name", report.conflicted_fact_ids)
        self.assertEqual(len(candidate.skills), len(self.candidate.skills) + 1)

    def test_missing_evidence_for_verified_fact_is_error(self) -> None:
        achievements = list(self.candidate.achievements)
        achievements[0] = replace(achievements[0], evidence=None)
        candidate = replace(self.candidate, achievements=tuple(achievements))
        report = self.report(candidate)
        self.assertFalse(report.passed)
        self.assertTrue(any(issue.code == "missing_evidence" for issue in report.issues))
        fact = report.facts_by_id()["achievement:ach_synthetic_001:description"]
        self.assertEqual(fact.verification_state, FactVerificationState.USER_PROVIDED_UNVERIFIED)

    def test_unverified_fact_is_not_promoted(self) -> None:
        skills = list(self.candidate.skills)
        skills[0] = replace(skills[0], verification_status=VerificationStatus.UNVERIFIED)
        candidate = replace(self.candidate, skills=tuple(skills))
        report = self.report(candidate)
        fact = report.facts_by_id()["skill:skill_001:name"]
        self.assertEqual(fact.verification_state, FactVerificationState.USER_PROVIDED_UNVERIFIED)
        self.assertIn("skill:skill_001:name", report.unverified_fact_ids)

    def test_unknown_information_remains_unknown(self) -> None:
        candidate = replace(self.candidate, identity=replace(self.candidate.identity, phone=None))
        report = self.report(candidate)
        self.assertIn("identity:phone", report.unknown_fact_ids)
        self.assertNotEqual(report.facts_by_id()["identity:phone"].verification_state, FactVerificationState.VERIFIED)

    def test_profile_version_is_carried_into_report_and_facts(self) -> None:
        candidate = replace(self.candidate, version=7)
        report = self.report(candidate)
        self.assertEqual(report.profile_version, 7)
        self.assertTrue(all(fact.profile_version == 7 for fact in report.facts))

    def test_duplicate_record_identifiers_are_conflicted(self) -> None:
        duplicate = replace(self.candidate.skills[0], evidence="other_evidence")
        candidate = replace(self.candidate, skills=tuple(self.candidate.skills) + (duplicate,))
        report = self.report(candidate)
        self.assertTrue(any(issue.code == "duplicate_fact_id" for issue in report.issues))
        self.assertIn("skill:skill_001:name", report.conflicted_fact_ids)


if __name__ == "__main__":
    unittest.main()
