from __future__ import annotations

from datetime import datetime, timezone
import unittest

from job_agent.eligibility import ImmigrationEngine, ImmigrationRules
from job_agent.models import (
    ImmigrationProfile,
    Market,
    VerificationStatus,
    WorkAuthorizationStatus,
    WorkPermitEligibility,
)


NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)


def profile(**overrides) -> ImmigrationProfile:
    base = ImmigrationProfile(
        id="imm-test",
        market=Market.SG,
        citizenship_country="CN",
        current_residence_country="CN",
        residence_status="overseas",
        work_authorization_status=WorkAuthorizationStatus.REQUIRES_SPONSORSHIP,
        work_permit_eligibility=WorkPermitEligibility.ELIGIBLE,
        requires_employer_sponsorship=True,
        employer_sponsorship_available=True,
        verification_status=VerificationStatus.VERIFIED,
    )
    return ImmigrationProfile(**{**base.__dict__, **overrides})


def rules(**overrides) -> ImmigrationRules:
    base = ImmigrationRules(
        version="qa",
        employer_sponsorship_supported=True,
        work_permit_eligibility=WorkPermitEligibility.ELIGIBLE,
        human_review_required=False,
        notes="QA test rules",
    )
    return ImmigrationRules(**{**base.__dict__, **overrides})


class ImmigrationQATests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = ImmigrationEngine()

    def assess(self, profile_value, rules_value=None, sponsor=True):
        return self.engine.assess(
            profile_value,
            Market.SG,
            rules_value or rules(),
            employer_sponsors_visa=sponsor,
            now=NOW,
        )

    def test_missing_profile_requires_review(self) -> None:
        assessment = self.assess(None)
        self.assertIsNone(assessment.eligible)
        self.assertTrue(assessment.review_required)

    def test_unknown_work_authorization_requires_review(self) -> None:
        assessment = self.assess(profile(work_authorization_status=None))
        self.assertIsNone(assessment.eligible)
        self.assertTrue(assessment.review_required)

    def test_citizen_is_authorized_without_sponsorship(self) -> None:
        assessment = self.engine.assess(
            profile(
                market=Market.CN,
                work_authorization_status=WorkAuthorizationStatus.CITIZEN,
                requires_employer_sponsorship=False,
                work_permit_eligibility=WorkPermitEligibility.ELIGIBLE,
            ),
            Market.CN,
            rules(),
            employer_sponsors_visa=None,
            now=NOW,
        )
        self.assertTrue(assessment.eligible)
        self.assertTrue(assessment.work_authorized)
        self.assertFalse(assessment.requires_sponsorship)

    def test_sponsorship_available_and_permit_eligible_passes(self) -> None:
        assessment = self.assess(profile())
        self.assertTrue(assessment.eligible)
        self.assertTrue(assessment.requires_sponsorship)

    def test_sponsorship_unavailable_fails(self) -> None:
        assessment = self.assess(profile(), sponsor=False)
        self.assertFalse(assessment.eligible)
        self.assertFalse(assessment.review_required)

    def test_unknown_sponsorship_requires_review(self) -> None:
        assessment = self.assess(
            profile(employer_sponsorship_available=None),
            rules(employer_sponsorship_supported=None),
            sponsor=None,
        )
        self.assertIsNone(assessment.eligible)
        self.assertTrue(assessment.review_required)

    def test_unknown_permit_eligibility_requires_review(self) -> None:
        assessment = self.assess(profile(work_permit_eligibility=WorkPermitEligibility.UNKNOWN))
        self.assertIsNone(assessment.eligible)
        self.assertTrue(assessment.review_required)

    def test_not_eligible_for_permit_fails(self) -> None:
        assessment = self.assess(profile(work_permit_eligibility=WorkPermitEligibility.NOT_ELIGIBLE))
        self.assertFalse(assessment.eligible)

    def test_expired_permit_fails(self) -> None:
        assessment = self.assess(
            profile(
                existing_work_permit_type="H-1B",
                existing_work_permit_expiry="2025-01-01",
            )
        )
        self.assertFalse(assessment.eligible)
        self.assertTrue(assessment.review_required)

    def test_placeholder_rules_force_review(self) -> None:
        assessment = self.assess(
            profile(work_permit_eligibility=WorkPermitEligibility.ELIGIBLE),
            rules(
                employer_sponsorship_supported=None,
                work_permit_eligibility=WorkPermitEligibility.UNKNOWN,
                human_review_required=True,
            ),
            sponsor=True,
        )
        self.assertIsNone(assessment.eligible)
        self.assertTrue(assessment.review_required)


if __name__ == "__main__":
    unittest.main()
