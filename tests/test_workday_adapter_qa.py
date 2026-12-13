from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.discovery.adapters.workday import WorkdayAdapter, parse_workday_slug
from job_agent.models import Market, WorkArrangement


ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def post_json(self, url, body, **kwargs):
        self.calls.append((url, body))
        return self.responses[url]


class WorkdayAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.url = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/jobs"
        self.http = FakeHttp({self.url: {
            "total": 1,
            "jobPostings": [{
                "title": "Data Engineer",
                "externalPath": "/job/Singapore/Data-Engineer_JR100",
                "locationsText": "Singapore",
                "remoteType": "Remote",
                "postedOn": "Posted 3 Days Ago",
                "bulletFields": ["JR100"],
            }],
        }})

    def test_parse_slug(self) -> None:
        self.assertEqual(
            parse_workday_slug("https://acme.wd5.myworkdayjobs.com/AcmeCareers"),
            "acme.wd5/AcmeCareers",
        )
        self.assertEqual(
            parse_workday_slug("https://acme.wd5.myworkdayjobs.com/en-US/AcmeCareers/job/Singapore/Data-Engineer_JR100"),
            "acme.wd5/AcmeCareers",
        )

    def test_fetch_board(self) -> None:
        jobs = WorkdayAdapter(self.http, self.config.markets).fetch_board("acme.wd5/AcmeCareers")
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.id, "workday:acme.wd5/AcmeCareers:Data-Engineer_JR100")
        self.assertEqual(job.country_code, Market.SG)
        self.assertEqual(job.ats_platform, "workday")
        self.assertEqual(job.work_arrangement, WorkArrangement.REMOTE)
        self.assertIn("workday", job.raw)

    def test_malformed_response_raises(self) -> None:
        self.http.responses[self.url] = {"not_jobs": []}
        with self.assertRaises(Exception):
            WorkdayAdapter(self.http, self.config.markets).fetch_board("acme.wd5/AcmeCareers")


if __name__ == "__main__":
    unittest.main()
