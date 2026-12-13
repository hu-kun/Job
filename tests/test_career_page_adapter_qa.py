from __future__ import annotations

import json
from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.discovery.adapters.career_pages import CareerPageAdapter
from job_agent.models import Market


ROOT = Path(__file__).resolve().parents[1]


class FakeHttp:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get_text(self, url, **kwargs):
        self.calls.append(url)
        return self.pages[url]


def page(posting):
    return f"<html><script type=\"application/ld+json\">{json.dumps(posting)}</script></html>"


class CareerPageAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)
        self.url = "https://careers.example.test/jobs"
        self.html = page({
            "@context": "https://schema.org",
            "@type": "JobPosting",
            "title": "Technical Product Manager",
            "description": "<p>Synthetic career-page role.</p>",
            "datePosted": "2026-12-09",
            "employmentType": "FULL_TIME",
            "hiringOrganization": {"@type": "Organization", "name": "Acme Synthetic"},
            "jobLocation": {"@type": "Place", "address": {"addressLocality": "Amsterdam", "addressCountry": "Netherlands"}},
            "url": "https://careers.example.test/jobs/1",
            "identifier": {"@type": "PropertyValue", "value": "job-1"},
            "baseSalary": {"@type": "MonetaryAmount", "currency": "EUR", "value": {"@type": "QuantitativeValue", "minValue": 85000, "maxValue": 95000, "unitText": "YEAR"}},
        })

    def test_fetch_page(self) -> None:
        adapter = CareerPageAdapter(FakeHttp({self.url: self.html}), self.config.markets)
        jobs = adapter.fetch_page(self.url)
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job.country_code, Market.NL)
        self.assertEqual(job.employer, "Acme Synthetic")
        self.assertEqual(job.salary_min, 85000)
        self.assertEqual(job.salary_currency, "EUR")
        self.assertIn("career_page", job.raw)

    def test_no_job_posting_is_empty(self) -> None:
        adapter = CareerPageAdapter(FakeHttp({self.url: "<html></html>"}), self.config.markets)
        self.assertEqual(adapter.fetch_page(self.url), [])

    def test_malformed_posting_is_reported(self) -> None:
        bad = page({"@type": "JobPosting", "title": ""})
        adapter = CareerPageAdapter(FakeHttp({self.url: bad}), self.config.markets)
        self.assertEqual(adapter.fetch_page(self.url), [])
        self.assertEqual(len(adapter.last_errors), 1)


if __name__ == "__main__":
    unittest.main()
