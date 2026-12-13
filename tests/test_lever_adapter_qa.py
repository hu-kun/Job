from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.discovery.adapters.lever import LeverAdapter
from job_agent.discovery.http import DiscoveryNotFoundError
from job_agent.models import Market, WorkArrangement


ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get_json(self, url, **kwargs):
        self.calls.append(url)
        value = self.responses.get(url)
        if isinstance(value, Exception):
            raise value
        return value


class LeverAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.url = "https://api.lever.co/v0/postings/acme?mode=json"
        self.http = FakeHttp({self.url: [{
            "id": "lev-1",
            "text": "Technical Product Manager",
            "categories": {"location": "Singapore", "team": "Product", "commitment": "Full-time"},
            "descriptionPlain": "Synthetic product role.",
            "lists": [{"text": "Responsibilities", "content": "<li>Own discovery</li>"}],
            "additionalPlain": "Synthetic closing.",
            "hostedUrl": "https://jobs.lever.co/acme/lev-1",
            "applyUrl": "https://jobs.lever.co/acme/lev-1/apply",
            "workplaceType": "remote",
            "createdAt": "2026-12-11T00:00:00Z",
            "salaryRange": {"min": 9000, "max": 11000, "currency": "SGD", "interval": "per-year"},
        }]})

    def test_fetch_board(self) -> None:
        jobs = LeverAdapter(self.http, self.config.markets).fetch_board("acme")
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.id, "lever:acme:lev-1")
        self.assertEqual(job.country_code, Market.SG)
        self.assertEqual(job.salary_min, 9000)
        self.assertEqual(job.salary_currency, "SGD")
        self.assertEqual(job.work_arrangement, WorkArrangement.REMOTE)
        self.assertIn("Own discovery", job.description)
        self.assertIn("lever", job.raw)

    def test_eu_fallback(self) -> None:
        self.http.responses[self.url] = DiscoveryNotFoundError("404")
        eu = "https://api.eu.lever.co/v0/postings/acme?mode=json"
        self.http.responses[eu] = [{
            "id": "lev-2",
            "text": "Data Engineer",
            "categories": {"location": "Amsterdam, Netherlands"},
            "descriptionPlain": "Synthetic EU role.",
            "hostedUrl": "https://jobs.eu.lever.co/acme/lev-2",
        }]
        jobs = LeverAdapter(self.http, self.config.markets).fetch_board("acme")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].country_code, Market.NL)

    def test_malformed_job_skipped(self) -> None:
        self.http.responses[self.url] = [{"id": "x", "text": ""}, "bad"]
        adapter = LeverAdapter(self.http, self.config.markets)
        self.assertEqual(adapter.fetch_board("acme"), [])
        self.assertEqual(len(adapter.last_errors), 2)

    def test_malformed_response_raises(self) -> None:
        self.http.responses[self.url] = {"jobs": []}
        with self.assertRaises(Exception):
            LeverAdapter(self.http, self.config.markets).fetch_board("acme")


if __name__ == "__main__":
    unittest.main()
