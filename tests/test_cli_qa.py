from __future__ import annotations

from contextlib import redirect_stdout
import io
from pathlib import Path
import shutil
import tempfile
import unittest

from job_agent.main import main
from tests.support import ROOT


class CLITests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-qa-cli-")
        self.root = Path(self.tmp.name)
        shutil.copytree(ROOT / "config", self.root / "config")
        shutil.copytree(ROOT / "data" / "candidate", self.root / "data" / "candidate")
        shutil.copytree(ROOT / "data" / "jobs", self.root / "data" / "jobs")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str]:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(["--project-root", str(self.root), *args])
        return code, buffer.getvalue()

    def test_check_config(self) -> None:
        code, output = self.run_cli("check-config")
        self.assertEqual(code, 0)
        self.assertIn('"SG"', output)
        self.assertIn('"monthly_submission_limit": 300', output)

    def test_init_and_seed_synthetic(self) -> None:
        code, output = self.run_cli("init-db")
        self.assertEqual(code, 0)
        self.assertIn("migrations applied: 15", output)
        self.assertTrue((self.root / "data" / "job_agent.sqlite3").exists())

        code, output = self.run_cli("seed-synthetic")
        self.assertEqual(code, 0)
        self.assertIn("jobs loaded: 12", output)
        self.assertIn("stored jobs: 12", output)

        code, output = self.run_cli("seed-synthetic")
        self.assertEqual(code, 0)
        self.assertIn("stored jobs: 12", output)

    def test_dedupe_and_demo_commands(self) -> None:
        code, output = self.run_cli("dedupe-demo")
        self.assertEqual(code, 0)
        self.assertIn("loaded: 12", output)
        self.assertIn("unique: 12", output)
        self.assertIn("duplicates: 0", output)
        self.assertIn("ambiguous: 1", output)

        code, output = self.run_cli("demo")
        self.assertEqual(code, 0)
        self.assertIn("SG", output)
        self.assertIn("score", output)

    def test_deepseek_check_is_safe_without_key(self) -> None:
        code, output = self.run_cli("deepseek-check")
        self.assertEqual(code, 0)
        self.assertIn("enabled: False", output)
        self.assertIn("submission_authorization: forbidden", output)
        self.assertNotIn("Bearer ", output)


    def test_jobs_import_and_list(self) -> None:
        self.assertEqual(self.run_cli("init-db")[0], 0)
        jobs_file = self.root / "data" / "jobs" / "synthetic_jobs.json"
        code, output = self.run_cli("jobs-import", "--file", str(jobs_file))
        self.assertEqual(code, 0)
        self.assertIn("imported: 12", output)
        code, output = self.run_cli("jobs-list", "--include-synthetic")
        self.assertEqual(code, 0)
        self.assertIn("job_cn_data_001", output)

    def test_queue_cli_add_list_show_cancel(self) -> None:
        self.assertEqual(self.run_cli("init-db")[0], 0)
        self.assertEqual(self.run_cli("seed-synthetic")[0], 0)
        code, output = self.run_cli(
            "queue-add", "--job-id", "job_cn_data_001",
            "--candidate-id", "cand_synthetic_001", "--type", "score_job",
        )
        self.assertEqual(code, 0)
        self.assertIn("status: PENDING", output)
        task_id = next(line.split(": ", 1)[1] for line in output.splitlines() if line.startswith("task: "))
        code, output = self.run_cli("queue-list")
        self.assertEqual(code, 0)
        self.assertIn(task_id, output)
        code, output = self.run_cli("queue-show", "--task-id", task_id)
        self.assertEqual(code, 0)
        self.assertIn("type: score_job", output)
        code, output = self.run_cli("queue-cancel", "--task-id", task_id)
        self.assertEqual(code, 0)
        self.assertIn("cancelled", output)
        code, output = self.run_cli("queue-list", "--status", "CANCELLED")
        self.assertEqual(code, 0)
        self.assertIn(task_id, output)


if __name__ == "__main__":
    unittest.main()
