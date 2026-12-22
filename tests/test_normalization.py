from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.config import load_project_config
from job_agent.discovery import (
    JobNormalizer,
    NormalizationError,
    canonical_url,
    infer_seniority,
    parse_salary,
)
from job_agent.models import EmploymentType, Market, WorkArrangement


ROOT = Path(__file__).resolve().parents[1]


class NormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.normalizer = JobNormalizer(cls.config.markets)

    def test_market_inference(self) -> None:
        self.assertEqual(self.normalizer.infer_market("Singapore"), Market.SG)
        self.assertEqual(self.normalizer.infer_market("Shanghai, China"), Market.CN)
        self.assertEqual(self.normalizer.infer_market("New York, NY, USA"), Market.US)
        self.assertEqual(self.normalizer.infer_market("San Francisco, CA"), Market.US)
        self.assertEqual(self.normalizer.infer_market("Toronto, ON, Canada"), Market.CA)
        self.assertEqual(self.normalizer.infer_market("Amsterdam, Netherlands"), Market.NL)
        self.assertIsNone(self.normalizer.infer_market("Remote - APAC"))
        self.assertEqual(self.normalizer.infer_market("Hong Kong"), Market.HK)

    def test_explicit_country_code(self) -> None:
        self.assertEqual(self.normalizer.infer_market("", "SG"), Market.SG)
        self.assertEqual(self.normalizer.infer_market("Remote", "CA"), Market.CA)
        self.assertEqual(self.normalizer.infer_market("Remote", "HK"), Market.HK)

    def test_salary_parsing(self) -> None:
        sg = parse_salary("S$9,000 per month", "SGD", "month")
        assert sg is not None
        self.assertEqual(sg.currency, "SGD")
        self.assertEqual(sg.period, "month")
        self.assertEqual(sg.min, 9000)
        self.assertEqual(sg.annual_min, 108000)

        cn = parse_salary("CNY 35,000 per month", "CNY", "month")
        assert cn is not None
        self.assertEqual(cn.currency, "CNY")

        rmb = parse_salary("RMB 40,000 per month", "CNY", "month")
        assert rmb is not None
        self.assertEqual(rmb.currency, "CNY")

        ca = parse_salary("CAD 130,000 - 150,000 per year", "CAD", "year")
        assert ca is not None
        self.assertEqual(ca.currency, "CAD")
        self.assertEqual(ca.period, "year")
        self.assertEqual(ca.min, 130000)
        self.assertEqual(ca.max, 150000)

        nl = parse_salary("EUR 85,000 per annum", "EUR", "year")
        assert nl is not None
        self.assertEqual(nl.currency, "EUR")
        self.assertEqual(nl.period, "year")

        us = parse_salary("USD 9,500/month", "USD", "year")
        assert us is not None
        self.assertEqual(us.currency, "USD")
        self.assertEqual(us.period, "month")
        self.assertEqual(us.annual_max, 114000)

        bare = parse_salary("$9,000 per month", "SGD", "month")
        assert bare is not None
        self.assertEqual(bare.currency, "SGD")
        self.assertTrue(bare.inferred_currency)
        self.assertIsNone(parse_salary("Competitive", "SGD", "month"))

    def test_canonical_url(self) -> None:
        self.assertEqual(
            canonical_url("https://Example.com/job/1/?utm_source=x&gclid=y#frag"),
            "https://example.com/job/1",
        )
        self.assertEqual(canonical_url("example.com/job/2"), "https://example.com/job/2")

    def test_normalize_job(self) -> None:
        job = self.normalizer.normalize_job(
            {
                "id": "raw-1",
                "company": "Synthetic Data Co",
                "title": "Senior Data Engineer",
                "description": "Build pipelines with Python and SQL.\n\nRemote-friendly.",
                "location": "Singapore",
                "url": "https://example.test/jobs/1?utm_source=test",
                "employment_type": "Full-time",
                "salary_text": "S$9,000 - S$11,000 per month",
                "required_qualifications": ["Python", "SQL"],
                "employer_sponsors_visa": True,
            },
            source="greenhouse",
        )
        self.assertEqual(job.id, "raw-1")
        self.assertEqual(job.source, "greenhouse")
        self.assertEqual(job.country_code, Market.SG)
        self.assertEqual(job.employment_type, EmploymentType.FULL_TIME)
        self.assertEqual(job.work_arrangement, WorkArrangement.REMOTE)
        self.assertEqual(job.seniority, "senior")
        self.assertEqual(job.salary_min, 9000)
        self.assertEqual(job.salary_max, 11000)
        self.assertEqual(job.salary_currency, "SGD")
        self.assertEqual(job.salary_period, "month")
        self.assertIn("\n\n", job.description)
        self.assertTrue(job.employer_sponsors_visa)

    def test_normalize_raw_salary_fields(self) -> None:
        job = self.normalizer.normalize_job(
            {
                "company": "Synthetic China Co",
                "title": "Data Engineer",
                "description": "Synthetic",
                "location": "Shanghai, China",
                "apply_url": "https://example.test/jobs/2",
                "salary_min": 35000,
                "salary_max": 45000,
                "salary_currency": "CNY",
                "salary_period": "monthly",
                "country_code": "CN",
            },
            source="workday",
        )
        self.assertEqual(job.country_code, Market.CN)
        self.assertEqual(job.salary_period, "month")
        self.assertEqual(job.salary_min, 35000)

    def test_description_year_is_not_a_salary(self) -> None:
        job = self.normalizer.normalize_job(
            {
                "company": "Synthetic Co",
                "title": "Data Engineer",
                "description": "Founded in 2020. Builds synthetic pipelines.",
                "location": "Singapore",
                "apply_url": "https://example.test/jobs/3",
            },
            source="greenhouse",
        )
        self.assertIsNone(job.salary_min)
        self.assertIsNone(job.salary_max)

    def test_description_with_compensation_is_parsed(self) -> None:
        job = self.normalizer.normalize_job(
            {
                "company": "Synthetic Co",
                "title": "Data Engineer",
                "description": "Compensation: S$9,000 per month. Builds synthetic pipelines.",
                "location": "Singapore",
                "apply_url": "https://example.test/jobs/4",
            },
            source="greenhouse",
        )
        self.assertEqual(job.salary_min, 9000)
        self.assertEqual(job.salary_currency, "SGD")

    def test_invalid_job(self) -> None:
        with self.assertRaises(NormalizationError):
            self.normalizer.normalize_job({"title": "Engineer", "description": "x", "apply_url": "https://x.test"}, "test")
        with self.assertRaises(NormalizationError):
            self.normalizer.normalize_job({"company": "X", "description": "x", "apply_url": "https://x.test"}, "test")

    def test_seniority_inference(self) -> None:
        self.assertEqual(infer_seniority("Senior Data Engineer"), "senior")
        self.assertEqual(infer_seniority("Staff Data Engineer"), "staff")
        self.assertEqual(infer_seniority("Engineering Manager"), "manager")
        self.assertEqual(infer_seniority("Data Engineer"), "unknown")


if __name__ == "__main__":
    unittest.main()
