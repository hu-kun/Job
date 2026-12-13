from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.candidate import CandidateKnowledgeBase
from job_agent.fixtures import load_candidate
from job_agent.models import AnswerCategory, Market


ROOT = Path(__file__).resolve().parents[1]


class CandidateKnowledgeBaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        cls.kb = CandidateKnowledgeBase(cls.candidate)

    def test_cn_profile_is_complete_and_verified(self) -> None:
        report = self.kb.completeness_for_market(Market.CN)
        self.assertTrue(report.complete, report.missing)
        self.assertTrue(report.verified, report.unverified)

    def test_sg_profile_is_complete_but_not_fully_verified(self) -> None:
        report = self.kb.completeness_for_market(Market.SG)
        self.assertTrue(report.complete, report.missing)
        self.assertFalse(report.verified)
        self.assertIn("immigration:SG", report.unverified)

    def test_us_profile_is_complete_and_verified(self) -> None:
        report = self.kb.completeness_for_market(Market.US)
        self.assertTrue(report.complete, report.missing)
        self.assertTrue(report.verified, report.unverified)

    def test_nl_profile_is_not_fully_verified(self) -> None:
        report = self.kb.completeness_for_market(Market.NL)
        self.assertFalse(report.verified)
        self.assertIn("immigration:NL", report.unverified)

    def test_verified_answers_exclude_unverified_and_review(self) -> None:
        verified = self.kb.verified_answers()
        keys = {answer.question_key for answer in verified}
        self.assertIn("us_work_authorization", keys)
        self.assertIn("sg_expected_salary", keys)
        self.assertNotIn("criminal_history", keys)
        self.assertNotIn("demographic_self_id", keys)
        self.assertIsNone(self.kb.answer_for("criminal_history"))
        self.assertIsNotNone(self.kb.answer_for("us_work_authorization"))

    def test_required_answer_check(self) -> None:
        self.assertTrue(self.kb.all_required_answers_verified(("us_work_authorization",)))
        self.assertFalse(self.kb.all_required_answers_verified(("criminal_history",)))

    def test_salary_expectations(self) -> None:
        sg = self.kb.salary_for(Market.SG)
        assert sg is not None
        self.assertEqual(sg.currency, "SGD")
        self.assertEqual(sg.amount, 9000)
        self.assertEqual(sg.annual_amount, 108000)
        self.assertIsNotNone(self.kb.salary_for(Market.CN))


if __name__ == "__main__":
    unittest.main()
