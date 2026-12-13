from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.discovery.adapters.smartrecruiters import SmartRecruitersAdapter
from job_agent.discovery.adapters.workable import WorkableAdapter
from job_agent.models import Market, WorkArrangement


ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get_json(self, url, **kwargs):
        self.calls.append(url)
        return self.responses[url]


class WorkableAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.url = "https://apply.workable.com/api/v1/widget/accounts/acme"
        self.http = FakeHttp({self.url: {"name": "Acme Synthetic", "jobs": [{
            "shortcode": "ABC123",
            "title": "Data Engineer",
            "city": "Amsterdam",
            "state": "",
            "country": "Netherlands",
            "telecommuting": False,
            "url": "https://apply.workable.com/acme/j/ABC123",
            "application_url": "https://apply.workable.com/acme/j/ABC123/apply",
            "department": "Data",
            "employment_type": "Full-time",
            "function": "Data",
            "industry": "Software",
            "experience": "Mid-level",
            "published_on": "2026-12-09",
        }]}})

    def test_fetch_board(self) -> None:
        jobs = WorkableAdapter(self.http, self.config.markets).fetch_board("acme")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].country_code, Market.NL)
        self.assertEqual(jobs[0].employer, "Acme Synthetic")
        self.assertIn("workable", jobs[0].raw)

    def test_malformed_job_skipped(self) -> None:
        self.http.responses[self.url] = {"jobs": [{"shortcode": "x", "title": ""}, "bad"]}
        adapter = WorkableAdapter(self.http, self.config.markets)
        self.assertEqual(adapter.fetch_board("acme"), [])
        self.assertEqual(len(adapter.last_errors), 2)


class SmartRecruitersAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.url = "https://api.smartrecruiters.com/v1/companies/acme/postings?limit=100&offset=0"
        self.http = FakeHttp({self.url: {
            "totalFound": 1,
            "content": [{
                "id": "sr-1",
                "name": "Technical Program Manager",
                "company": {"name": "Acme Synthetic"},
                "location": {"fullLocation": "Toronto, Canada", "remote": False},
                "department": {"label": "Programs"},
                "typeOfEmployment": {"label": "Full-time"},
                "releasedDate": "2026-12-09T00:00:00Z",
            }],
        }})

    def test_fetch_board(self) -> None:
        jobs = SmartRecruitersAdapter(self.http, self.config.markets).fetch_board("acme")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].country_code, Market.CA)
        self.assertEqual(jobs[0].employer, "Acme Synthetic")
        self.assertIn("smartrecruiters", jobs[0].raw)

    def test_malformed_response_raises(self) -> None:
        self.http.responses[self.url] = {"not_content": []}
        with self.assertRaises(Exception):
            SmartRecruitersAdapter(self.http, self.config.markets).fetch_board("acme")


if __name__ == "__main__":
    unittest.main()
