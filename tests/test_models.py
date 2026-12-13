from __future__ import annotations

from datetime import datetime, timezone
import unittest

from job_agent.fixtures import load_candidate, load_jobs
from job_agent.models import (
    Achievement,
    CandidateIdentity,
    CandidateProfile,
    CareerPreferences,
    CheckStatus,
    EligibilityCheck,
    EligibilityResult,
    ImmigrationProfile,
    JobScore,
    Market,
    SalaryExpectation,
    VerificationStatus,
)


class ModelTests(unittest.TestCase):
    def test_score_bands(self) -> None:
        def score(value: float) -> str:
            return JobScore(
                job_id="job",
                stage_b_score=value,
                explanation="synthetic",
                scoring_model="model",
                prompt_version="prompt",
                scored_at="2026-12-13T00:00:00Z",
                job_description_snapshot="snapshot",
            ).band

        self.assertEqual(score(69.9), "reject")
        self.assertEqual(score(70), "review")
        self.assertEqual(score(84.9), "review")
        self.assertEqual(score(85), "eligible")
        self.assertEqual(score(92.9), "eligible")
        self.assertEqual(score(93), "high_priority")
        self.assertEqual(score(100), "high_priority")

    def test_invalid_score_rejected(self) -> None:
        with self.assertRaises(ValueError):
            JobScore(
                job_id="job",
                stage_b_score=101,
                explanation="synthetic",
                scoring_model="model",
                prompt_version="prompt",
                scored_at="2026-12-13T00:00:00Z",
                job_description_snapshot="snapshot",
            )

    def test_salary_expectation_annualization(self) -> None:
        monthly = SalaryExpectation(Market.SG, "SGD", 9000, "month")
        annual = SalaryExpectation(Market.CA, "CAD", 130000, "year")
        self.assertEqual(monthly.annual_amount, 108000)
        self.assertEqual(annual.annual_amount, 130000)

    def test_unknown_immigration_values_stay_none(self) -> None:
        profile = ImmigrationProfile(
            id="imm",
            market=Market.SG,
            citizenship_country="CN",
            work_authorization_status=None,
            work_permit_eligibility=None,
            requires_employer_sponsorship=None,
            employer_sponsorship_available=None,
            verification_status=VerificationStatus.UNVERIFIED,
        )
        self.assertIsNone(profile.work_authorization_status)
        self.assertIsNone(profile.work_permit_eligibility)
        self.assertIsNone(profile.requires_employer_sponsorship)
        self.assertIsNone(profile.employer_sponsorship_available)

    def test_eligibility_result_semantics(self) -> None:
        passing = EligibilityResult((EligibilityCheck("x", CheckStatus.PASS, "ok"),))
        review = EligibilityResult((EligibilityCheck("x", CheckStatus.REVIEW, "unknown"),))
        failing = EligibilityResult((EligibilityCheck("x", CheckStatus.FAIL, "bad"),))
        self.assertTrue(passing.passed)
        self.assertFalse(passing.review_required)
        self.assertFalse(review.passed)
        self.assertTrue(review.review_required)
        self.assertFalse(failing.passed)
        self.assertEqual(failing.failed_checks[0].name, "x")

    def test_job_dedupe_key_normalizes(self) -> None:
        jobs = load_jobs("data/jobs/synthetic_jobs.json")
        by_id = {job.id: job for job in jobs}
        self.assertEqual(
            by_id["job_sg_data_001"].identity_key,
            by_id["job_sg_data_dup_001"].identity_key,
        )
        self.assertNotEqual(
            by_id["job_sg_data_001"].dedupe_key,
            by_id["job_sg_data_dup_001"].dedupe_key,
        )
        self.assertNotEqual(
            by_id["job_sg_data_001"].identity_key,
            by_id["job_us_tpm_001"].identity_key,
        )

    def test_job_salary_annualization(self) -> None:
        jobs = {job.id: job for job in load_jobs("data/jobs/synthetic_jobs.json")}
        self.assertEqual(jobs["job_sg_data_001"].salary_annual_min, 108000)
        self.assertEqual(jobs["job_ca_tpgm_001"].salary_annual_max, 150000)


if __name__ == "__main__":
    unittest.main()
