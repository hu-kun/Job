from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.discovery.adapters.greenhouse import GreenhouseAdapter
from job_agent.models import Market, WorkArrangement


ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get_json(self, url, **kwargs):
        self.calls.append(url)
        return self.responses[url]


class GreenhouseAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.jobs_url = "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"
        self.board_url = "https://boards-api.greenhouse.io/v1/boards/acme"
        self.http = FakeHttp({
            self.jobs_url: {
                "jobs": [
                    {
                        "id": 42,
                        "title": "Senior Data Engineer",
                        "location": {"name": "Singapore"},
                        "content": "&lt;p&gt;Build Python and SQL pipelines.&lt;/p&gt;",
                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/42",
                        "updated_at": "2026-12-10T00:00:00Z",
                        "metadata": [{"name": "Workplace", "value": "Remote"}],
                        "pay_input_ranges": [{"min_cents": 900000, "max_cents": 1100000, "currency_type": "SGD"}],
                    }
                ]
            },
            self.board_url: {"name": "Acme Synthetic"},
        })

    def test_fetch_board_normalizes(self) -> None:
        adapter = GreenhouseAdapter(self.http, self.config.markets)
        jobs = adapter.fetch_board("acme")
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.id, "greenhouse:acme:42")
        self.assertEqual(job.employer, "Acme Synthetic")
        self.assertEqual(job.country_code, Market.SG)
        self.assertEqual(job.salary_min, 9000)
        self.assertEqual(job.salary_currency, "SGD")
        self.assertIn("Python", job.description)
        self.assertEqual(job.work_arrangement, WorkArrangement.REMOTE)
        self.assertIn("greenhouse", job.raw)

    def test_malformed_job_is_skipped(self) -> None:
        self.http.responses[self.jobs_url] = {"jobs": [{"id": 1, "title": ""}, "bad"]}
        adapter = GreenhouseAdapter(self.http, self.config.markets)
        self.assertEqual(adapter.fetch_board("acme"), [])
        self.assertEqual(len(adapter.last_errors), 2)

    def test_malformed_response_shape_raises(self) -> None:
        self.http.responses[self.jobs_url] = {"not_jobs": []}
        with self.assertRaises(Exception):
            GreenhouseAdapter(self.http, self.config.markets).fetch_board("acme")


if __name__ == "__main__":
    unittest.main()
