from __future__ import annotations

from dataclasses import replace
from contextlib import redirect_stdout
import io
from argparse import Namespace
import unittest
from unittest.mock import patch

from job_agent.database import CandidateRepository, JobRepository
from job_agent.discovery.ingestion import DiscoveryIngestionService
from job_agent.fixtures import load_candidate
from job_agent.models import EmploymentType, Job, Market, WorkArrangement
from tests.support import ROOT, project_config, temporary_database


def make_job(
    *,
    job_id: str = "job-1",
    source: str = "greenhouse",
    board: str | None = "board-a",
    market: Market = Market.SG,
    title: str = "Technical Program Manager",
    last_seen: str = "2026-12-01T00:00:00Z",
    **overrides,
) -> Job:
    raw = {"id": f"{source}:{board}:{job_id}", "source_job_id": job_id}
    if board:
        raw["source_board"] = board
    values = {
        "id": f"{source}:{board}:{job_id}",
        "source": source,
        "source_job_id": job_id,
        "employer": "Example Company",
        "title": title,
        "description": "Own API integrations and cross-functional delivery.",
        "location_text": "Singapore",
        "country_code": market,
        "employment_type": EmploymentType.FULL_TIME,
        "work_arrangement": WorkArrangement.HYBRID,
        "seniority": "manager",
        "salary_min": 100000.0,
        "salary_max": 150000.0,
        "salary_currency": "SGD",
        "salary_period": "year",
        "apply_url": f"https://jobs.example.test/{source}/{board}/{job_id}",
        "posting_url": f"https://jobs.example.test/postings/{source}/{board}/{job_id}",
        "ats_platform": source,
        "required_qualifications": ("API integrations",),
        "posted_at": "2026-11-01T00:00:00Z",
        "discovered_at": "2026-11-02T00:00:00Z",
        "last_seen_at": last_seen,
        "is_open": True,
        "employer_sponsors_visa": None,
        "raw": raw,
    }
    values.update(overrides)
    return Job(**values)


class StaleJobReconciliationTests(unittest.TestCase):
    def test_missing_job_becomes_stale_after_complete_board_refresh(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            repo.upsert(make_job())
            result = DiscoveryIngestionService(db).ingest(
                [], observed_by_board={"board-a": []}, source="greenhouse",
                markets={"SG"}, complete_run=True,
            )
            stale = repo.list_with_status()[0]
            self.assertTrue(result.reconciliation_complete)
            self.assertEqual(result.newly_stale, 1)
            self.assertFalse(stale[0].is_open)
            self.assertEqual(stale[1], "stale")

    def test_failed_or_partial_run_does_not_close_unseen_job(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            repo.upsert(make_job())
            result = DiscoveryIngestionService(db).ingest(
                [], observed_by_board={"board-a": []}, source="greenhouse",
                markets={"SG"}, complete_run=False,
            )
            self.assertFalse(result.reconciliation_complete)
            self.assertEqual(result.newly_stale, 0)
            statuses = {job.id: status for job, status in repo.list_with_status()}
            self.assertEqual(statuses["greenhouse:board-a:job-1"], "open")

    def test_capped_run_does_not_close_unseen_job(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            repo.upsert(make_job())
            candidate = replace(load_candidate(ROOT / "data/candidate/synthetic_candidate.json"), id="cand_real_001")
            CandidateRepository(db).save(candidate)
            base_config = project_config()
            settings = replace(
                base_config.settings,
                paths=replace(base_config.settings.paths, database_path=db.path),
            )
            config = replace(base_config, settings=settings)
            first = make_job(job_id="returned-1")
            second = make_job(job_id="returned-2")

            class FakeAdapter:
                last_errors = []
                last_complete = True

                def __init__(self, http, markets):
                    pass

                def fetch_board(self, board):
                    return [first, second]

            from job_agent import main
            output = io.StringIO()
            args = Namespace(
                project_root=str(ROOT), markets="SG", candidate_id="cand_real_001",
                boards="board-a", source="greenhouse", all_titles=True,
                limit=1, dry_run=False,
            )
            with patch.object(main, "load_project_config", return_value=config), \
                    patch.object(main, "GreenhouseAdapter", FakeAdapter), \
                    redirect_stdout(output):
                main.command_discover(args)
            self.assertIn("reconciliation: skipped", output.getvalue())
            statuses = {job.id: status for job, status in repo.list_with_status()}
            self.assertEqual(statuses["greenhouse:board-a:job-1"], "open")

    def test_other_board_and_source_are_unaffected(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            repo.upsert(make_job(job_id="a", board="board-a"))
            repo.upsert(make_job(job_id="b", board="board-b"))
            repo.upsert(make_job(job_id="c", source="lever", board="board-a"))
            repo.upsert(make_job(job_id="d", board="board-a", market=Market.US))
            result = DiscoveryIngestionService(db).ingest(
                [], observed_by_board={"board-a": []}, source="greenhouse",
                markets={"SG"}, complete_run=True,
            )
            statuses = {job.source_job_id: status for job, status in repo.list_with_status()}
            self.assertEqual(result.newly_stale, 1)
            self.assertEqual(statuses, {"a": "stale", "b": "open", "c": "open", "d": "open"})

    def test_external_id_collision_across_boards_fails_without_overwrite(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            original = make_job(job_id="same-id", board="board-a")
            repo.upsert(original)
            with self.assertRaisesRegex(ValueError, "another board"):
                repo.upsert(make_job(job_id="same-id", board="board-b", title="Different Job"))
            stored = repo.get(original.id)
            self.assertEqual(stored.title, original.title)
            self.assertEqual(stored.raw["source_board"], "board-a")

    def test_title_filtered_but_observed_job_remains_open(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            job = make_job(title="Data Engineer")
            repo.upsert(job)
            result = DiscoveryIngestionService(db).ingest(
                [], observed_by_board={"board-a": [replace(job, last_seen_at="2026-12-02T00:00:00Z")]},
                source="greenhouse", markets={"SG"}, complete_run=True,
            )
            stored, status = repo.list_with_status()[0]
            self.assertTrue(result.reconciliation_complete)
            self.assertEqual(result.unchanged, 1)
            self.assertEqual(status, "open")
            self.assertEqual(stored.last_seen_at, "2026-12-02T00:00:00Z")

    def test_missing_fields_do_not_erase_known_values(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            original = make_job()
            repo.upsert(original)
            partial = replace(
                original,
                employer="",
                description="",
                location_text="",
                seniority=None,
                salary_min=None,
                salary_max=None,
                salary_currency=None,
                salary_period=None,
                posting_url=None,
                apply_url="https://changed.example.test/apply/job-1",
                required_qualifications=(),
                raw={"source_board": "board-a", "id": "greenhouse:board-a:job-1"},
            )
            repo.upsert(partial)
            stored = repo.get(original.id)
            self.assertEqual(stored.employer, original.employer)
            self.assertEqual(stored.description, original.description)
            self.assertEqual(stored.location_text, original.location_text)
            self.assertEqual(stored.salary_min, original.salary_min)
            self.assertEqual(stored.posting_url, original.posting_url)
            self.assertEqual(stored.apply_url, original.apply_url)
            self.assertEqual(stored.required_qualifications, original.required_qualifications)
            self.assertEqual(stored.source_job_id, original.source_job_id)

    def test_reconciliation_is_idempotent_and_reappearing_job_reopens(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            job = make_job()
            repo.upsert(job)
            service = DiscoveryIngestionService(db)
            kwargs = dict(
                observed_by_board={"board-a": []}, source="greenhouse",
                markets={"SG"}, complete_run=True,
            )
            first = service.ingest([], **kwargs)
            with db.connect() as conn:
                stale_at = conn.execute("SELECT stale_at FROM jobs").fetchone()[0]
            second = service.ingest([], **kwargs)
            self.assertEqual(first.newly_stale, 1)
            self.assertEqual(second.newly_stale, 0)
            with db.connect() as conn:
                self.assertEqual(conn.execute("SELECT stale_at FROM jobs").fetchone()[0], stale_at)
            reopened = replace(job, last_seen_at="2026-12-03T00:00:00Z")
            repo.upsert(reopened)
            self.assertEqual(repo.list_with_status()[0][1], "open")

    def test_manual_import_without_board_is_not_reconciled(self) -> None:
        with temporary_database() as db:
            repo = JobRepository(db)
            manual = make_job(source="manual", board=None, job_id="manual-1")
            repo.upsert(manual)
            result = DiscoveryIngestionService(db).ingest(
                [], observed_by_board={"board-a": []}, source="greenhouse",
                markets={"SG"}, complete_run=True,
            )
            self.assertEqual(result.newly_stale, 0)
            self.assertEqual(repo.list_with_status()[0][1], "open")


if __name__ == "__main__":
    unittest.main()
