from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import unittest

from job_agent.eligibility import EligibilityContext, EligibilityEngine, ImmigrationRules
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.models import (
    ApplicationRecord,
    ApplicationStatus,
    EmploymentType,
    Market,
    WorkArrangement,
    WorkPermitEligibility,
)


ROOT = Path(__file__).resolve().parents[1]


def rules(
    market: Market,
    sponsor: bool | None = True,
    permit: WorkPermitEligibility = WorkPermitEligibility.ELIGIBLE,
    human_review: bool = False,
) -> ImmigrationRules:
    return ImmigrationRules(
        version="test-rules",
        employer_sponsorship_supported=sponsor,
        work_permit_eligibility=permit,
        human_review_required=human_review,
        notes="test only",
    )


class EligibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        cls.jobs = {job.id: job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json")}
        cls.engine = EligibilityEngine()

    def evaluate(self, job_id: str, candidate=None, market_rules=None, applications=()):
        candidate = candidate or self.candidate
        job = self.jobs[job_id]
        market = job.country_code
        assert market is not None
        return self.engine.evaluate(
            EligibilityContext(
                candidate=candidate,
                job=job,
                immigration_rules=market_rules or rules(market),
                existing_applications=tuple(applications),
            )
        )

    def test_sg_job_passes_with_known_permit_eligibility(self) -> None:
        profile = replace(
            self.candidate.immigration_for(Market.SG),
            work_permit_eligibility=WorkPermitEligibility.ELIGIBLE,
        )
        candidate = replace(
            self.candidate,
            immigration_profiles=tuple(
                profile if item.market is Market.SG else item
                for item in self.candidate.immigration_profiles
            ),
        )
        result = self.evaluate("job_sg_data_001", candidate=candidate)
        self.assertTrue(result.passed, [check for check in result.checks if check.status.value != "pass"])
        self.assertFalse(result.review_required)

    def test_sg_unknown_permit_requires_review(self) -> None:
        result = self.evaluate("job_sg_data_001")
        self.assertFalse(result.passed)
        self.assertTrue(result.review_required)
        self.assertTrue(any(check.name == "immigration" for check in result.review_checks))

    def test_missing_immigration_profile_requires_review(self) -> None:
        candidate = replace(
            self.candidate,
            immigration_profiles=tuple(
                item for item in self.candidate.immigration_profiles if item.market is not Market.SG
            ),
        )
        result = self.evaluate("job_sg_data_001", candidate=candidate)
        self.assertTrue(result.review_required)
        self.assertTrue(any(check.name == "immigration" for check in result.review_checks))

    def test_salary_below_target_fails(self) -> None:
        result = self.evaluate("job_us_data_low_salary_001")
        self.assertFalse(result.passed)
        self.assertTrue(any(check.name == "salary_expectation" for check in result.failed_checks))

    def test_excluded_employer_fails(self) -> None:
        result = self.evaluate("job_us_data_excluded_001")
        self.assertTrue(any(check.name == "employer_exclusion" for check in result.failed_checks))

    def test_closed_job_fails(self) -> None:
        result = self.evaluate("job_sg_data_closed_001")
        self.assertTrue(any(check.name == "job_availability" for check in result.failed_checks))

    def test_duplicate_application_fails(self) -> None:
        job = self.jobs["job_us_tpm_001"]
        application = ApplicationRecord(
            id="app_existing",
            job_id=job.id,
            candidate_id=self.candidate.id,
            status=ApplicationStatus.SUBMITTED,
            application_url=job.apply_url,
            ats_platform=job.ats_platform,
        )
        result = self.evaluate("job_us_tpm_001", applications=(application,))
        self.assertTrue(any(check.name == "duplicate_application" for check in result.failed_checks))

    def test_unknown_salary_expectation_requires_review(self) -> None:
        prefs = replace(
            self.candidate.preferences,
            salary_expectations=tuple(
                item for item in self.candidate.preferences.salary_expectations if item.market is not Market.SG
            ),
        )
        candidate = replace(self.candidate, preferences=prefs)
        result = self.evaluate("job_sg_data_001", candidate=candidate)
        self.assertTrue(any(check.name == "salary_expectation" for check in result.review_checks))

    def test_missing_required_qualification_requires_review(self) -> None:
        job = replace(
            self.jobs["job_sg_data_001"],
            required_qualifications=("Python", "Kubernetes"),
        )
        original = self.jobs["job_sg_data_001"]
        self.jobs["job_sg_data_001"] = job
        try:
            result = self.evaluate("job_sg_data_001")
        finally:
            self.jobs["job_sg_data_001"] = original
        self.assertTrue(any(check.name == "required_qualifications" for check in result.review_checks))

    def test_country_not_preferred_fails(self) -> None:
        prefs = replace(self.candidate.preferences, preferred_countries=(Market.SG,))
        candidate = replace(self.candidate, preferences=prefs)
        result = self.evaluate("job_us_tpm_001", candidate=candidate)
        self.assertTrue(any(check.name == "country_location" for check in result.failed_checks))

    def test_employment_type_mismatch_fails(self) -> None:
        original = self.jobs["job_cn_data_001"]
        self.jobs["job_cn_data_001"] = replace(original, employment_type=EmploymentType.CONTRACT)
        try:
            result = self.evaluate("job_cn_data_001")
        finally:
            self.jobs["job_cn_data_001"] = original
        self.assertTrue(any(check.name == "employment_type" for check in result.failed_checks))

    def test_work_arrangement_mismatch_fails(self) -> None:
        prefs = replace(self.candidate.preferences, work_arrangements=(WorkArrangement.REMOTE,))
        candidate = replace(self.candidate, preferences=prefs)
        result = self.evaluate("job_us_tpm_001", candidate=candidate)
        self.assertTrue(any(check.name == "work_arrangement" for check in result.failed_checks))

    def test_seniority_mismatch_fails(self) -> None:
        original = self.jobs["job_us_tpm_001"]
        self.jobs["job_us_tpm_001"] = replace(original, seniority="director")
        try:
            result = self.evaluate("job_us_tpm_001")
        finally:
            self.jobs["job_us_tpm_001"] = original
        self.assertTrue(any(check.name == "seniority" for check in result.failed_checks))


if __name__ == "__main__":
    unittest.main()
