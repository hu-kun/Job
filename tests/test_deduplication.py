from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import unittest

from job_agent.discovery import JobDeduplicator
from job_agent.fixtures import load_jobs
from job_agent.models import EmploymentType, Job, Market, WorkArrangement


ROOT = Path(__file__).resolve().parents[1]


def make_job(**overrides) -> Job:
    base = Job(
        id="job_base",
        source="greenhouse",
        source_job_id="base-1",
        employer="Synthetic Co",
        title="Data Engineer",
        description="Synthetic description",
        location_text="Singapore",
        country_code=Market.SG,
        employment_type=EmploymentType.FULL_TIME,
        work_arrangement=WorkArrangement.HYBRID,
        apply_url="https://example.test/jobs/base",
        ats_platform="greenhouse",
        seniority="senior",
        salary_min=9000,
        salary_max=11000,
        salary_currency="SGD",
        salary_period="month",
        required_qualifications=("Python",),
    )
    return replace(base, **overrides)


class DeduplicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.deduper = JobDeduplicator()

    def test_fixture_duplicate_merges(self) -> None:
        jobs = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")
        result = self.deduper.deduplicate(jobs)
        self.assertEqual(len(result.jobs), 11)
        self.assertEqual(len(result.groups), 1)
        group = result.groups[0]
        self.assertEqual(group.primary_id, "job_sg_data_001")
        self.assertIn("job_sg_data_dup_001", group.duplicate_ids)
        self.assertIn("employer_title_location", group.reasons)
        primary = next(job for job in result.jobs if job.id == "job_sg_data_001")
        self.assertIn("Python", primary.required_qualifications)

    def test_canonical_url_merges(self) -> None:
        first = make_job(id="a", source_job_id="a", apply_url="https://example.test/jobs/1?utm_source=x")
        second = make_job(
            id="b",
            source="lever",
            source_job_id="b",
            apply_url="https://EXAMPLE.test/jobs/1#frag",
            ats_platform="lever",
        )
        result = self.deduper.deduplicate([first, second])
        self.assertEqual(len(result.jobs), 1)
        self.assertIn("application_url", result.groups[0].reasons)

    def test_source_identifier_merges(self) -> None:
        first = make_job(id="a", source="greenhouse", source_job_id="same", apply_url="https://example.test/a")
        second = make_job(
            id="b",
            source="greenhouse",
            source_job_id="same",
            apply_url="https://example.test/b",
            title="Different title",
            location_text="Different location",
        )
        result = self.deduper.deduplicate([first, second])
        self.assertEqual(len(result.jobs), 1)
        self.assertIn("source_job_identifier", result.groups[0].reasons)

    def test_identity_merge_fills_missing_fields(self) -> None:
        primary = make_job(
            id="a",
            source="other",
            source_job_id="a",
            apply_url="https://example.test/a",
            ats_platform="other",
            description="short",
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            salary_period=None,
            required_qualifications=(),
        )
        duplicate = make_job(
            id="b",
            source="greenhouse",
            source_job_id="b",
            apply_url="https://example.test/b",
            ats_platform="greenhouse",
            description="a much longer synthetic description",
            required_qualifications=("Python", "SQL"),
        )
        result = self.deduper.deduplicate([primary, duplicate])
        self.assertEqual(len(result.jobs), 1)
        merged = result.jobs[0]
        self.assertEqual(merged.id, "b")  # direct ATS and richer description wins
        self.assertEqual(merged.salary_min, 9000)
        self.assertEqual(merged.required_qualifications, ("Python", "SQL"))
        self.assertEqual(merged.description, "a much longer synthetic description")

    def test_different_roles_do_not_merge(self) -> None:
        first = make_job(id="a", source_job_id="a", apply_url="https://example.test/a")
        second = make_job(
            id="b",
            source_job_id="b",
            apply_url="https://example.test/b",
            title="Technical Product Manager",
            location_text="Toronto, Canada",
            country_code=Market.CA,
        )
        result = self.deduper.deduplicate([first, second])
        self.assertEqual(len(result.jobs), 2)
        self.assertEqual(result.groups, ())

    def test_open_record_preferred_over_closed(self) -> None:
        closed = make_job(id="closed", source_job_id="same", apply_url="https://example.test/closed", is_open=False)
        open_job = make_job(id="open", source_job_id="same", apply_url="https://example.test/open", is_open=True)
        result = self.deduper.deduplicate([closed, open_job])
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(result.jobs[0].id, "open")
        self.assertTrue(result.jobs[0].is_open)


if __name__ == "__main__":
    unittest.main()
