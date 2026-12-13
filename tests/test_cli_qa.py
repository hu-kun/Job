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
        self.assertIn("migrations applied: 4", output)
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


if __name__ == "__main__":
    unittest.main()
