from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.discovery.adapters.chinese_platforms import ChinesePlatformImportAdapter
from job_agent.discovery.adapters.linkedin_assisted import LinkedInAssistedAdapter
from job_agent.models import Market


ROOT = Path(__file__).resolve().parents[1]


class ChinesePlatformAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.records = [{
            "id": "cn-1",
            "company": "Panda Synthetic Data",
            "title": "Data Engineer",
            "location": "Shanghai, China",
            "url": "https://51job.example.test/jobs/cn-1",
            "description": "Synthetic Chinese platform import.",
            "salary": "CNY 35,000 - 45,000 per month",
            "posted_at": "2026-12-09",
        }]

    def test_import_records(self) -> None:
        adapter = ChinesePlatformImportAdapter("51job", self.records, self.config.markets)
        jobs = adapter.fetch_records()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].country_code, Market.CN)
        self.assertEqual(jobs[0].salary_currency, "CNY")
        self.assertEqual(jobs[0].ats_platform, "other")
        self.assertIn("chinese_platform", jobs[0].raw)

    def test_unsupported_platform_rejected(self) -> None:
        with self.assertRaises(Exception):
            ChinesePlatformImportAdapter("unknown", [], self.config.markets)

    def test_malformed_record_skipped(self) -> None:
        adapter = ChinesePlatformImportAdapter("boss", [{"id": "x", "title": ""}, "bad"], self.config.markets)
        self.assertEqual(adapter.fetch_records(), [])
        self.assertEqual(len(adapter.last_errors), 2)


class LinkedInAssistedAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.records = [{
            "id": "li-1",
            "company": "Acme Synthetic",
            "title": "Technical Program Manager",
            "location": "Toronto, Canada",
            "url": "https://linkedin.example.test/jobs/li-1",
            "description": "Synthetic LinkedIn-assisted import.",
        }]

    def test_import_records(self) -> None:
        adapter = LinkedInAssistedAdapter(self.records, self.config.markets)
        jobs = adapter.fetch_records()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].country_code, Market.CA)
        self.assertEqual(jobs[0].ats_platform, "linkedin")
        self.assertIn("linkedin_assisted", jobs[0].raw)

    def test_no_network_methods(self) -> None:
        adapter = LinkedInAssistedAdapter([], self.config.markets)
        self.assertFalse(hasattr(adapter, "http"))
        self.assertFalse(hasattr(adapter, "browser"))


if __name__ == "__main__":
    unittest.main()
