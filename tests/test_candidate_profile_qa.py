from __future__ import annotations

from dataclasses import replace
import unittest

from job_agent.candidate import CandidateKnowledgeBase
from job_agent.fixtures import load_candidate
from job_agent.models import Market, VerificationStatus
from tests.support import ROOT, all_markets_verified_candidate


class CandidateProfileValidationTests(unittest.TestCase):
    def test_all_markets_verified_candidate_is_complete(self) -> None:
        candidate = all_markets_verified_candidate()
        kb = CandidateKnowledgeBase(candidate)
        for market in Market:
            report = kb.completeness_for_market(market)
            self.assertTrue(report.complete, (market, report.missing))
            self.assertTrue(report.verified, (market, report.unverified))

    def test_missing_identity_field_is_reported(self) -> None:
        candidate = all_markets_verified_candidate()
        candidate = replace(candidate, identity=replace(candidate.identity, email=""))
        report = CandidateKnowledgeBase(candidate).completeness_for_market(Market.US)
        self.assertFalse(report.complete)
        self.assertIn("identity.email", report.missing)

    def test_missing_salary_for_market_is_reported(self) -> None:
        candidate = all_markets_verified_candidate()
        prefs = replace(
            candidate.preferences,
            salary_expectations=tuple(
                item for item in candidate.preferences.salary_expectations if item.market is not Market.NL
            ),
        )
        candidate = replace(candidate, preferences=prefs)
        report = CandidateKnowledgeBase(candidate).completeness_for_market(Market.NL)
        self.assertIn("salary_expectation.NL", report.missing)

    def test_missing_immigration_profile_is_reported(self) -> None:
        candidate = all_markets_verified_candidate()
        candidate = replace(
            candidate,
            immigration_profiles=tuple(
                item for item in candidate.immigration_profiles if item.market is not Market.CA
            ),
        )
        report = CandidateKnowledgeBase(candidate).completeness_for_market(Market.CA)
        self.assertIn("immigration_profiles.CA", report.missing)

    def test_unverified_employment_is_reported(self) -> None:
        candidate = all_markets_verified_candidate()
        employment = list(candidate.employment)
        employment[0] = replace(employment[0], verification_status=VerificationStatus.UNVERIFIED)
        candidate = replace(candidate, employment=tuple(employment))
        report = CandidateKnowledgeBase(candidate).completeness_for_market(Market.US)
        self.assertFalse(report.verified)
        self.assertTrue(any(item.startswith("employment:") for item in report.unverified))

    def test_unverified_skills_are_not_used_as_verified_facts(self) -> None:
        candidate = all_markets_verified_candidate()
        skill = candidate.skills[0]
        candidate = replace(
            candidate,
            skills=(
                *candidate.skills,
                replace(skill, name="Unverified Skill", verification_status=VerificationStatus.UNVERIFIED),
            ),
        )
        self.assertNotIn("unverified skill", candidate.verified_skill_names())
        self.assertIn(skill.name.lower(), candidate.verified_skill_names())

    def test_unknown_immigration_values_remain_unknown(self) -> None:
        candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        sg = candidate.immigration_for(Market.SG)
        assert sg is not None
        self.assertIsNone(sg.employer_sponsorship_available)
        self.assertEqual(sg.verification_status, VerificationStatus.UNVERIFIED)
        self.assertEqual(sg.work_permit_eligibility.value, "unknown")


if __name__ == "__main__":
    unittest.main()
