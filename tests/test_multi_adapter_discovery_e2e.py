from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.database import JobRepository
from job_agent.discovery.adapters import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
    SmartRecruitersAdapter,
    WorkableAdapter,
    WorkdayAdapter,
)
from job_agent.discovery.ingestion import DiscoveryIngestionService
from job_agent.models import Market
from tests.support import project_config, temporary_database


ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, json_responses=None, post_responses=None):
        self.json_responses = json_responses or {}
        self.post_responses = post_responses or {}

    def get_json(self, url, **kwargs):
        return self.json_responses[url]

    def post_json(self, url, body, **kwargs):
        return self.post_responses[url]


class MultiAdapterDiscoveryE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = project_config()
        self.http = FakeHttp(
            json_responses={
                "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true": {"jobs": [{
                    "id": 1, "title": "Data Engineer", "location": {"name": "Singapore"},
                    "content": "<p>Python SQL pipelines.</p>",
                    "absolute_url": "https://greenhouse.example.test/acme/1",
                }]},
                "https://boards-api.greenhouse.io/v1/boards/acme": {"name": "Acme Synthetic"},
                "https://api.lever.co/v0/postings/acme?mode=json": [{
                    "id": "l1", "text": "Data Engineer",
                    "categories": {"location": "Singapore"},
                    "descriptionPlain": "Lever duplicate role.",
                    "hostedUrl": "https://lever.example.test/acme/l1",
                }],
                "https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true": {
                    "organizationName": "Acme Synthetic",
                    "jobs": [{
                        "id": "a1", "title": "Technical Program Manager",
                        "location": "Toronto, Canada", "isListed": True,
                        "descriptionPlain": "Program role.",
                        "jobUrl": "https://ashby.example.test/acme/a1",
                    }],
                },
                "https://apply.workable.com/api/v1/widget/accounts/acme": {
                    "name": "Acme Synthetic",
                    "jobs": [{
                        "shortcode": "w1", "title": "Technical Product Manager",
                        "city": "Amsterdam", "country": "Netherlands",
                        "url": "https://workable.example.test/acme/w1",
                    }],
                },
                "https://api.smartrecruiters.com/v1/companies/acme/postings?limit=100&offset=0": {
                    "totalFound": 1,
                    "content": [{
                        "id": "s1", "name": "Technical Product Manager",
                        "company": {"name": "Acme Synthetic"},
                        "location": {"fullLocation": "New York, USA"},
                    }],
                },
            },
            post_responses={
                "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/jobs": {
                    "total": 1,
                    "jobPostings": [{
                        "title": "Technical Program Manager",
                        "externalPath": "/job/Shanghai/Technical-Program-Manager_JR1",
                        "locationsText": "Shanghai, China",
                    }],
                },
            },
        )

    def test_multi_adapter_discovery_and_ingestion(self) -> None:
        jobs = []
        jobs += GreenhouseAdapter(self.http, self.config.markets).fetch_board("acme")
        jobs += LeverAdapter(self.http, self.config.markets).fetch_board("acme", company="Acme Synthetic")
        jobs += AshbyAdapter(self.http, self.config.markets).fetch_board("acme")
        jobs += WorkableAdapter(self.http, self.config.markets).fetch_board("acme")
        jobs += SmartRecruitersAdapter(self.http, self.config.markets).fetch_board("acme")
        jobs += WorkdayAdapter(self.http, self.config.markets).fetch_board("acme.wd5/AcmeCareers")
        self.assertEqual(len(jobs), 6)
        self.assertEqual({job.country_code for job in jobs}, {Market.SG, Market.CA, Market.NL, Market.US, Market.CN})
        self.assertEqual(
            {job.title for job in jobs},
            {"Data Engineer", "Technical Product Manager", "Technical Program Manager"},
        )

        with temporary_database() as db:
            result = DiscoveryIngestionService(db).ingest(jobs)
            self.assertEqual(result.discovered, 6)
            self.assertEqual(result.unique, 6)
            self.assertEqual(result.persisted, 6)
            self.assertEqual(result.duplicate_count, 0)
            self.assertEqual(len(result.ambiguous_groups), 1)
            self.assertIn("greenhouse:acme:1", result.ambiguous_job_ids)
            self.assertIn("lever:acme:l1", result.ambiguous_job_ids)
            self.assertEqual(JobRepository(db).count(), 6)
            stored = JobRepository(db).get("workday:acme.wd5/AcmeCareers:Technical-Program-Manager_JR1")
            self.assertIsNotNone(stored)
            self.assertIn("workday", stored.raw)


if __name__ == "__main__":
    unittest.main()
