from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import config_summary, load_project_config
from job_agent.models import Market, SubmissionMode


ROOT = Path(__file__).resolve().parents[1]


class ConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)

    def test_six_markets(self) -> None:
        self.assertEqual(
            set(self.config.markets.markets),
            {Market.CN, Market.SG, Market.HK, Market.US, Market.CA, Market.NL},
        )

    def test_business_limits(self) -> None:
        self.assertEqual(self.config.settings.limits.monthly_submissions, 300)
        self.assertEqual(self.config.settings.limits.discovery_capacity_per_month, 3000)
        self.assertEqual(self.config.submission_policy.monthly_limit, 300)
        self.assertEqual(self.config.settings.features.minimum_submissions, 0)

    def test_supervised_by_default(self) -> None:
        self.assertEqual(self.config.submission_policy.mode, SubmissionMode.SUPERVISED)
        self.assertFalse(self.config.submission_policy.auto_submit_enabled)
        self.assertFalse(self.config.settings.features.selective_autonomy)
        self.assertTrue(self.config.settings.features.supervised_mode)

    def test_read_only_gmail_and_browser_safety(self) -> None:
        self.assertTrue(all("gmail.readonly" in scope for scope in self.config.settings.gmail.scopes))
        self.assertFalse(self.config.settings.gmail.auto_send_messages)
        self.assertFalse(self.config.settings.gmail.auto_delete_messages)
        self.assertFalse(self.config.settings.browser.captcha_bypass)
        self.assertFalse(self.config.settings.deepseek.allow_submission_authorization)

    def test_deepseek_configuration(self) -> None:
        deepseek = self.config.settings.deepseek
        self.assertFalse(deepseek.enabled)
        self.assertEqual(deepseek.api_key_env, "DEEPSEEK_API_KEY")
        self.assertGreater(deepseek.timeout_seconds, 0)
        self.assertGreaterEqual(deepseek.max_retries, 0)
        self.assertGreater(deepseek.max_job_description_chars, 0)

    def test_market_location_aliases(self) -> None:
        for market, market_config in self.config.markets.markets.items():
            self.assertTrue(market_config.location_aliases, market)

    def test_dashboard_is_loopback_only(self) -> None:
        self.assertIn(self.config.settings.dashboard.host, {"127.0.0.1", "localhost"})
        self.assertFalse(self.config.settings.dashboard.public)

    def test_permitted_and_denied_ats_do_not_overlap(self) -> None:
        permitted = set(self.config.submission_policy.permitted_ats)
        denied = set(self.config.submission_policy.denied_ats)
        self.assertEqual(permitted, {"greenhouse", "lever", "ashby"})
        self.assertFalse(permitted & denied)

    def test_placeholder_immigration_rules_are_unknown_or_review(self) -> None:
        for market, market_config in self.config.markets.markets.items():
            rules = market_config.immigration_rules
            self.assertIsNone(rules.employer_sponsorship_supported, market)
            self.assertTrue(rules.human_review_required, market)

    def test_summary_has_no_secrets(self) -> None:
        summary = config_summary(self.config)
        text = str(summary).lower()
        for leaked in ("api_key", "client_secret", "password", "token"):
            self.assertNotIn(leaked, text)


if __name__ == "__main__":
    unittest.main()
