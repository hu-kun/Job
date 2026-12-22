from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.discovery import JobDeduplicator, JobNormalizer
from job_agent.models import Market
from tests.support import QA_FIXTURES, project_config, qa_raw_jobs
from tests.fakes import RawDiscoverySource


class QAFixtureNormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = project_config()
        cls.normalizer = JobNormalizer(cls.config.markets)
        cls.jobs = RawDiscoverySource("qa_raw", qa_raw_jobs(), cls.config.markets).discover()

    def test_fixture_markets_and_three_job_families(self) -> None:
        self.assertEqual(
            {job.country_code for job in self.jobs},
            {Market.CN, Market.SG, Market.US, Market.CA, Market.NL},
        )
        titles = {job.title for job in self.jobs}
        self.assertEqual(
            titles,
            {"Data Engineer", "Technical Product Manager", "Technical Program Manager"},
        )

    def test_all_jobs_normalize_salary_and_url(self) -> None:
        for job in self.jobs:
            self.assertTrue(job.apply_url.startswith("https://"), job.id)
            self.assertEqual(job.salary_currency, self.config.markets.markets[job.country_code].currency, job.id)
            self.assertIn(job.salary_period, {"month", "year"}, job.id)
            self.assertIsNotNone(job.salary_min, job.id)

    def test_duplicates_are_detected(self) -> None:
        result = JobDeduplicator().deduplicate(self.jobs)
        self.assertEqual(len(self.jobs), 17)
        self.assertEqual(len(result.jobs), 17)
        self.assertEqual(len(result.groups), 0)
        self.assertEqual(len(result.ambiguous_groups), 2)
        ambiguous_ids = {
            candidate
            for group in result.ambiguous_groups
            for candidate in group.candidate_ids
        }
        self.assertEqual(ambiguous_ids, {"qa_sg_data", "qa_sg_data_dup", "qa_us_tpm", "qa_us_tpm_dup"})

    def test_null_sponsorship_remains_unknown(self) -> None:
        job = next(job for job in self.jobs if job.id == "qa_sg_tpm")
        self.assertEqual(job.country_code, Market.SG)
        self.assertIsNone(job.employer_sponsors_visa)

    def test_unsupported_ats_are_preserved_as_metadata(self) -> None:
        workday = next(job for job in self.jobs if job.id == "qa_cn_tpgm")
        linkedin = next(job for job in self.jobs if job.id == "qa_us_tpgm")
        self.assertEqual(workday.ats_platform, "workday")
        self.assertEqual(linkedin.ats_platform, "linkedin")


if __name__ == "__main__":
    unittest.main()
