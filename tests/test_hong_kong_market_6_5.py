from __future__ import annotations

import json
from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.database import Database
from job_agent.discovery import JobNormalizer
from job_agent.models import Market, WorkPermitEligibility
from tests.support import ROOT, temporary_database


class HongKongMarketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.normalizer = JobNormalizer(cls.config.markets)

    def test_hk_is_a_supported_configured_market(self) -> None:
        self.assertIn(Market.HK, self.config.markets.markets)
        market = self.config.markets.markets[Market.HK]
        self.assertEqual(market.country_code, "HK")
        self.assertEqual(market.currency, "HKD")
        self.assertEqual(market.immigration_rules.work_permit_eligibility, WorkPermitEligibility.UNKNOWN)
        self.assertTrue(market.immigration_rules.human_review_required)

    def test_hk_location_aliases_are_recognized(self) -> None:
        self.assertEqual(self.normalizer.infer_market("Hong Kong"), Market.HK)
        self.assertEqual(self.normalizer.infer_market("Hong Kong SAR"), Market.HK)
        self.assertEqual(self.normalizer.infer_market("Kowloon, HK"), Market.HK)
        self.assertEqual(self.normalizer.infer_market("", "HK"), Market.HK)

    def test_private_profile_uses_exact_initial_markets(self) -> None:
        source = ROOT / "data/private/candidate/real_candidate_source.json"
        if not source.exists():
            self.skipTest("private candidate source is not present")
        data = json.loads(source.read_text(encoding="utf-8"))
        self.assertEqual(
            data["career_preferences"]["preferred_countries"],
            ["SG", "HK", "US"],
        )
        self.assertNotIn("CN", data["career_preferences"]["preferred_countries"])
        self.assertNotIn("CA", data["career_preferences"]["preferred_countries"])
        self.assertNotIn("NL", data["career_preferences"]["preferred_countries"])

    def test_database_constraints_allow_hk_candidate_and_job_rows(self) -> None:
        with temporary_database() as db:
            with db.transaction() as conn:
                conn.execute(
                    "INSERT INTO candidate_profile (id, version, full_name, email) VALUES (?, 1, ?, ?)",
                    ("hk-test-candidate", "Synthetic HK Candidate", "hk-market-test@example.test"),
                )
                conn.execute(
                    """
                    INSERT INTO immigration_profiles (
                        id, candidate_id, country_code, citizenship_country,
                        current_residence_country, work_authorization_status,
                        work_permit_eligibility, verification_status
                    ) VALUES (?, ?, 'HK', 'China', 'China', 'unknown', 'unknown', 'unverified')
                    """,
                    ("imm-hk-test", "hk-test-candidate"),
                )
                conn.execute(
                    """
                    INSERT INTO jobs (
                        id, source, source_job_id, employer, title, description,
                        location_text, country_code, apply_url, ats_platform,
                        discovered_at, last_seen_at, dedupe_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'HK', ?, ?, ?, ?, ?)
                    """,
                    (
                        "job-hk-test", "test", "hk-job", "Synthetic Employer",
                        "Technical Program Manager", "Synthetic HK job.",
                        "Hong Kong", "https://hk.example.test/job",
                        "greenhouse", "2026-12-13T00:00:00Z",
                        "2026-12-13T00:00:00Z", "test:hk-job",
                    ),
                )
            candidate = db.connect().execute(
                "SELECT country_code FROM immigration_profiles WHERE id = 'imm-hk-test'"
            ).fetchone()
            job = db.connect().execute(
                "SELECT country_code FROM jobs WHERE id = 'job-hk-test'"
            ).fetchone()
            self.assertEqual(candidate["country_code"], "HK")
            self.assertEqual(job["country_code"], "HK")


if __name__ == "__main__":
    unittest.main()
