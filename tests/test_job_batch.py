from __future__ import annotations

import csv
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from job_agent.batch import JobBatchService
from job_agent.config import load_project_config
from job_agent.database import ApplicationRepository, Database, DocumentRepository, JobRepository
from job_agent.discovery.http import DiscoveryHttpError
from job_agent.fixtures import load_jobs
from job_agent.main import main
from job_agent.models import Market
from tests.support import ROOT, all_markets_verified_candidate, seed_candidate


class JobBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-batch-test-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        base = load_project_config(ROOT)
        paths = replace(base.settings.paths, data_dir=root, private_dir=root / "private",
                        generated_dir=root / "generated", evidence_dir=root / "private/evidence",
                        database_path=root / "db/jobs.sqlite3", log_dir=root / "logs")
        self.config = replace(base, settings=replace(base.settings, paths=paths))
        self.db = Database(paths.database_path)
        self.db.initialize()
        candidate = all_markets_verified_candidate()
        candidate = replace(candidate, preferences=replace(
            candidate.preferences, target_titles=("Technical Program Manager",),
            preferred_countries=(Market.SG,), excluded_employers=("Excluded Co",),
        ))
        seed_candidate(self.db, candidate)
        self.candidate = candidate
        template = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")[0]
        self.jobs = []
        for n in range(3):
            job = replace(template, id=f"real_{n}", source="greenhouse", source_job_id=f"{n}",
                          employer=f"Company {n}", title="Technical Program Manager",
                          description="Manage API integrations and cross-functional technical delivery.",
                          country_code=Market.SG, location_text="Singapore",
                          apply_url=f"https://jobs.example.org/{n}", posting_url=f"https://jobs.example.org/{n}",
                          raw={"source_board": "example"}, is_open=True)
            self.jobs.append(job)
            JobRepository(self.db).upsert(job)

    def read_rows(self, path):
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_limit_tailoring_reuse_and_manual_submission(self):
        service = JobBatchService(self.db, self.config)
        first = service.prepare(self.candidate.id, 2, (Market.SG,), min_score=0)
        rows = self.read_rows(first.csv_path)
        self.assertEqual(len(rows), 2)
        for row in rows:
            pdf = Path(row["resume_pdf_path"])
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
            self.assertTrue(row["apply_url"].startswith("https://"))
            self.assertTrue(row["review_notes"])
        second = service.prepare(self.candidate.id, 2, (Market.SG,), min_score=0)
        self.assertEqual([r["resume_pdf_path"] for r in rows],
                         [r["resume_pdf_path"] for r in self.read_rows(second.csv_path)])
        self.assertEqual(ApplicationRepository(self.db).list_for_candidate(self.candidate.id), [])
        self.assertEqual(sum(len(DocumentRepository(self.db).list_standalone_resumes(self.candidate.id, j.id))
                             for j in self.jobs), 2)

    def test_filters_and_observed_results(self):
        repo = JobRepository(self.db)
        repo.upsert(replace(self.jobs[0], employer="Excluded Co"))
        repo.upsert(replace(self.jobs[1], title="Data Engineer"))
        repo.upsert(replace(self.jobs[2], id="other_market", source_job_id="other_market",
                            country_code=Market.HK, apply_url="https://jobs.example.org/other_market"))
        repo.upsert(replace(self.jobs[2], id="synthetic", source_job_id="synthetic",
                            apply_url="https://jobs.example.org/synthetic", raw={"_fixture": "synthetic"}))
        result = JobBatchService(self.db, self.config).prepare(
            self.candidate.id, 10, (Market.SG,), min_score=0,
        )
        self.assertEqual([row["job_id"] for row in self.read_rows(result.csv_path)], ["real_2"])
        empty = JobBatchService(self.db, self.config).prepare(
            self.candidate.id, 10, (Market.SG,), observed=set(), min_score=0,
        )
        self.assertEqual(self.read_rows(empty.csv_path), [])

    def test_tailoring_uses_recorded_skills_and_refreshes_changed_jobs(self):
        repo = JobRepository(self.db)
        repo.upsert(replace(self.jobs[0], description="Python SQL and an unsupported QuantumCloud skill."))
        repo.upsert(replace(self.jobs[1], description="Product discovery and roadmap planning."))
        service = JobBatchService(self.db, self.config)
        first = service.prepare(self.candidate.id, 2, (Market.SG,), min_score=0,
                                observed={("greenhouse", "0"), ("greenhouse", "1")})
        rows = {row["job_id"]: row for row in self.read_rows(first.csv_path)}

        def docx_text(row):
            with zipfile.ZipFile(row["resume_docx_path"]) as archive:
                return archive.read("word/document.xml").decode()

        technical = docx_text(rows["real_0"])
        product = docx_text(rows["real_1"])
        self.assertNotIn("QuantumCloud", technical)
        self.assertLess(technical.index("Python"), technical.index("Product discovery"))
        self.assertLess(product.index("Product discovery"), product.index("Python"))
        repo.upsert(replace(self.jobs[0], description="Airflow orchestration and Spark."))
        second = service.prepare(self.candidate.id, 1, (Market.SG,), min_score=0,
                                 observed={("greenhouse", "0")})
        self.assertNotEqual(rows["real_0"]["resume_pdf_path"], self.read_rows(second.csv_path)[0]["resume_pdf_path"])

    def test_non_ascii_pdf_is_flagged(self):
        candidate = replace(self.candidate, identity=replace(self.candidate.identity, full_name="候选人"))
        seed_candidate(self.db, candidate)
        result = JobBatchService(self.db, self.config).prepare(
            candidate.id, 1, (Market.SG,), observed={("greenhouse", "0")}, min_score=0,
        )
        row = self.read_rows(result.csv_path)[0]
        self.assertIn("non-ASCII", row["review_notes"])
        self.assertTrue(Path(row["resume_docx_path"]).is_file())

    def test_cli_refreshes_known_boards_without_external_calls_in_test(self):
        class Board:
            last_complete = True
            last_errors = []

            def fetch_board(inner, board):
                self.assertEqual(board, "example")
                return self.jobs[:1]

        with patch("job_agent.main.load_project_config", return_value=self.config), \
             patch("job_agent.main._discovery_adapter", return_value=Board()) as adapter:
            status = main(["prepare-jobs", "--number-of-jobs", "1", "--candidate-id", self.candidate.id,
                           "--min-score", "0"])
        self.assertEqual(status, 0)
        adapter.assert_called_once_with("greenhouse", self.config)
        self.assertEqual(len(list((self.config.settings.paths.generated_dir / "job-batches").glob("*.csv"))), 1)

    def test_invalid_count_does_not_discover(self):
        with patch("job_agent.main._discovery_adapter") as adapter:
            self.assertEqual(main(["prepare-jobs", "--number-of-jobs", "0"]), 2)
        adapter.assert_not_called()

    def test_partial_discovery_reports_failure_and_uses_only_returned_jobs(self):
        class Board:
            last_complete = True
            last_errors = []

            def fetch_board(inner, board):
                if board == "failed":
                    raise DiscoveryHttpError("board unavailable")
                return self.jobs[:1]

        with patch("job_agent.main.load_project_config", return_value=self.config), \
             patch("job_agent.main._discovery_adapter", return_value=Board()):
            status = main(["prepare-jobs", "--number-of-jobs", "2", "--candidate-id", self.candidate.id,
                           "--source", "greenhouse", "--boards", "example,failed", "--min-score", "0"])
        self.assertEqual(status, 1)
        csv_path = next((self.config.settings.paths.generated_dir / "job-batches").glob("*.csv"))
        self.assertEqual([row["job_id"] for row in self.read_rows(csv_path)], ["real_0"])


if __name__ == "__main__":
    unittest.main()
