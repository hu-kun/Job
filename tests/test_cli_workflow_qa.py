from __future__ import annotations

from argparse import Namespace
from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from job_agent.config import load_project_config
from job_agent.database import CandidateRepository, Database, JobRepository
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.main import command_job_show, command_jobs_rank, command_package_prepare
from tests.support import ROOT, all_markets_verified_candidate, seed_candidate, temporary_database


class CliWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-cli-workflow-")
        self.root = Path(self.tmp.name)
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        base = load_project_config(ROOT)
        paths = replace(
            base.settings.paths,
            data_dir=self.root / "data",
            private_dir=self.root / "data/private",
            candidate_dir=self.root / "data/candidate",
            document_dir=self.root / "data/documents",
            generated_dir=self.root / "data/generated",
            evidence_dir=self.root / "data/private/evidence",
            database_path=self.db.path,
            log_dir=self.root / "data/logs",
        )
        self.config = replace(base, settings=replace(base.settings, paths=paths))
        self.candidate = all_markets_verified_candidate()
        seed_candidate(self.db, self.candidate)
        self.job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_cn_data_001")
        JobRepository(self.db).upsert(self.job)
        self.config_patch = patch("job_agent.main.load_project_config", return_value=self.config)
        self.config_patch.start()

    def tearDown(self) -> None:
        self.config_patch.stop()
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_rank_and_inspect_show_requirement_and_manual_review_data(self) -> None:
        rank_output = io.StringIO()
        with redirect_stdout(rank_output):
            result = command_jobs_rank(Namespace(
                project_root=str(ROOT), candidate_id=self.candidate.id,
                market=None, limit=20, min_score=0, include_synthetic=True,
                evaluate_missing=True,
            ))
        self.assertEqual(result, 0)
        self.assertIn("ranking: deterministic", rank_output.getvalue())
        self.assertIn(self.job.id, rank_output.getvalue())

        show_output = io.StringIO()
        with redirect_stdout(show_output):
            result = command_job_show(Namespace(
                project_root=str(ROOT), candidate_id=self.candidate.id, job_id=self.job.id,
            ))
        self.assertEqual(result, 0)
        payload = json.loads(show_output.getvalue())
        self.assertEqual(payload["job"]["id"], self.job.id)
        self.assertIn("matches", payload["assessment"]["requirement_analysis"])
        self.assertIn("immigration_work_authorization", payload["manual_review"])
        self.assertIn("unverified_candidate_fact_count", payload["manual_review"])

    def test_package_cli_reports_generated_files_and_review_flags(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            result = command_package_prepare(Namespace(
                project_root=str(ROOT), candidate_id=self.candidate.id,
                job_id=self.job.id, regenerate_documents=False,
            ))
        self.assertEqual(result, 0)
        payload = json.loads(output.getvalue())
        self.assertIn("manual_review", payload)
        self.assertIn("immigration_work_authorization", payload["manual_review"])
        for kind in ("resume", "cover_letter"):
            document = payload["generated_documents"][kind]
            self.assertIsNotNone(document)
            self.assertTrue(Path(document["path"]).is_file())
            self.assertTrue(Path(document["path"]).resolve().is_relative_to(self.root.resolve()))
            self.assertEqual(document["validation_status"], "passed")
        self.assertNotEqual(payload["policy_decision"].get("decision"), "submitted")


if __name__ == "__main__":
    unittest.main()
