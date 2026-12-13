from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.discovery.adapters.ashby import AshbyAdapter
from job_agent.models import Market, WorkArrangement


ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get_json(self, url, **kwargs):
        self.calls.append(url)
        return self.responses[url]


class AshbyAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.url = "https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true"
        self.http = FakeHttp({self.url: {
            "organizationName": "Acme Synthetic",
            "jobs": [{
                "id": "ash-1",
                "title": "Technical Program Manager",
                "location": "Toronto, Canada",
                "secondaryLocations": [{"location": "Remote - Canada"}],
                "descriptionPlain": "Synthetic program role.",
                "isListed": True,
                "isRemote": True,
                "jobUrl": "https://jobs.ashbyhq.com/acme/ash-1",
                "applyUrl": "https://jobs.ashbyhq.com/acme/ash-1/application",
                "department": "Programs",
                "employmentType": "FullTime",
                "publishedAt": "2026-12-08T00:00:00Z",
                "compensation": {"summaryComponents": [{
                    "compensationType": "Salary",
                    "minValue": 130000,
                    "maxValue": 150000,
                    "currencyCode": "CAD",
                    "interval": "year",
                }]},
            }, {
                "id": "ash-hidden",
                "title": "Hidden",
                "isListed": False,
            }],
        }})

    def test_fetch_board(self) -> None:
        jobs = AshbyAdapter(self.http, self.config.markets).fetch_board("acme")
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.id, "ashby:acme:ash-1")
        self.assertEqual(job.employer, "Acme Synthetic")
        self.assertEqual(job.country_code, Market.CA)
        self.assertEqual(job.salary_min, 130000)
        self.assertEqual(job.salary_currency, "CAD")
        self.assertEqual(job.work_arrangement, WorkArrangement.REMOTE)
        self.assertIn("ashby", job.raw)

    def test_malformed_job_skipped(self) -> None:
        self.http.responses[self.url] = {"jobs": [{"id": "x", "title": ""}, "bad"]}
        adapter = AshbyAdapter(self.http, self.config.markets)
        self.assertEqual(adapter.fetch_board("acme"), [])
        self.assertEqual(len(adapter.last_errors), 2)

    def test_malformed_response_raises(self) -> None:
        self.http.responses[self.url] = {"not_jobs": []}
        with self.assertRaises(Exception):
            AshbyAdapter(self.http, self.config.markets).fetch_board("acme")


if __name__ == "__main__":
    unittest.main()
