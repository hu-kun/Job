from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.fixtures import load_candidate, load_job_scores, load_jobs
from job_agent.models import Market, VerificationStatus


ROOT = Path(__file__).resolve().parents[1]


class SyntheticFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        cls.jobs = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")
        cls.scores = load_job_scores(ROOT / "data/jobs/synthetic_job_scores.json")

    def test_fixture_counts(self) -> None:
        self.assertEqual(len(self.jobs), 12)
        self.assertEqual(len(self.scores), 12)

    def test_synthetic_identifiers(self) -> None:
        self.assertTrue(self.candidate.identity.email.endswith(".test"))
        for job in self.jobs:
            self.assertTrue(job.apply_url.startswith("https://"), job.id)
            self.assertIn(".test", job.apply_url.split("/")[2], job.id)
            self.assertEqual(job.country_code in {
                Market.CN, Market.SG, Market.US, Market.CA, Market.NL
            }, True)

    def test_achievements_are_verified_and_evidenced(self) -> None:
        for achievement in self.candidate.achievements:
            self.assertEqual(achievement.verification_status, VerificationStatus.VERIFIED)
            self.assertTrue(achievement.evidence)
            self.assertTrue(achievement.description)

    def test_salary_currencies_match_markets(self) -> None:
        expected = {
            Market.CN: "CNY",
            Market.SG: "SGD",
            Market.US: "USD",
            Market.CA: "CAD",
            Market.NL: "EUR",
        }
        for expectation in self.candidate.preferences.salary_expectations:
            self.assertEqual(expectation.currency, expected[expectation.market])

    def test_one_duplicate_pair(self) -> None:
        by_key: dict[str, int] = {}
        for job in self.jobs:
            by_key[job.identity_key] = by_key.get(job.identity_key, 0) + 1
        duplicates = [key for key, count in by_key.items() if count > 1]
        self.assertEqual(len(duplicates), 1)

    def test_scores_cover_all_jobs(self) -> None:
        job_ids = {job.id for job in self.jobs}
        score_ids = {score.job_id for score in self.scores}
        self.assertEqual(job_ids, score_ids)
        for score in self.scores:
            self.assertGreaterEqual(score.stage_b_score, 0)
            self.assertLessEqual(score.stage_b_score, 100)
            self.assertTrue(score.explanation)
            self.assertTrue(score.prompt_version)


if __name__ == "__main__":
    unittest.main()
