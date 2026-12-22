from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from job_agent.fixtures import candidate_to_dict, load_candidate
from tests.support import ROOT

ONBOARDING = ROOT / "scripts" / "onboarding"
if str(ONBOARDING) not in sys.path:
    sys.path.insert(0, str(ONBOARDING))
import create_real_candidate as generator


GIT = shutil.which("git")


class RealCandidateGeneratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-real-candidate-")
        self.project = Path(self.tmp.name) / "project"
        (self.project / "config").mkdir(parents=True)
        for item in (ROOT / "config").glob("*"):
            shutil.copy2(item, self.project / "config" / item.name)
        (self.project / ".gitignore").write_text("/data/private/\n", encoding="utf-8")
        if GIT:
            subprocess.run(["git", "init", "-q", str(self.project)], check=False)
        self.source = self.project / "data/private/candidate/real_candidate_source.json"
        self.source.parent.mkdir(parents=True, exist_ok=True)
        base = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        base = replace(
            base,
            id="cand_real_001",
            version=1,
            identity=replace(
                base.identity,
                full_name="Synthetic Test Candidate",
                email="synthetic-onboarding-source@example.test",
                phone="+10000000001",
            ),
        )
        source_data = candidate_to_dict(base)
        source_data["career_preferences"] = source_data.pop("preferences")
        source_data["career_preferences"]["target_titles"] = [
            "Technical Program Manager", "Product Manager", "Technical Product Manager"
        ]
        source_data["career_preferences"]["salary_expectations"] = []
        source_data["career_preferences"]["preferred_countries"] = ["SG", "HK", "US"]
        self.source.write_text(json.dumps(source_data), encoding="utf-8")
        self.env = patch.dict("os.environ", {"JOB_AGENT_PROJECT_ROOT": str(self.project)})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def run_generator(self, argv: list[str]):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = generator.main(argv)
        return code, out.getvalue(), err.getvalue()

    def output(self) -> Path:
        return self.project / "data/private/candidate/real_candidate.json"

    def test_generated_profile_content(self) -> None:
        code, out, err = self.run_generator(["--validate"])
        self.assertEqual(code, 0, err)
        data = json.loads(self.output().read_text(encoding="utf-8"))
        self.assertEqual(data["id"], "cand_real_001")
        self.assertEqual(data["version"], 1)
        identity = data["identity"]
        self.assertEqual(identity["full_name"], "Synthetic Test Candidate")
        self.assertEqual(identity["email"], "synthetic-onboarding-source@example.test")
        self.assertEqual(identity["phone"], "+10000000001")
        self.assertEqual(identity["current_city"], "Shenzhen")
        self.assertEqual(identity["current_country"], "CN")
        self.assertEqual(
            data["career_preferences"]["target_titles"][:3],
            ["Technical Program Manager", "Product Manager", "Technical Product Manager"],
        )
        self.assertEqual(len(data["education"]), 2)
        self.assertEqual(len(data["employment"]), 3)
        self.assertEqual(len(data["skills"]), 12)
        self.assertEqual(len(data["achievements"]), 4)
        self.assertEqual(len(data["research"]), 1)
        for collection in (
            "education", "employment", "achievements", "skills", "research",
            "immigration_profiles",
        ):
            for item in data[collection]:
                self.assertEqual(item["verification_status"], "unverified")
        self.assertEqual(data["career_preferences"]["salary_expectations"], [])
        self.assertEqual(
            data["career_preferences"]["preferred_countries"], ["SG", "HK", "US"]
        )
        self.assertNotIn("CN", data["career_preferences"]["preferred_countries"])
        self.assertNotIn("CA", data["career_preferences"]["preferred_countries"])
        self.assertNotIn("NL", data["career_preferences"]["preferred_countries"])
        self.assertTrue(all(item["verification_status"] == "unverified" for item in data["immigration_profiles"]))
        self.assertNotIn("Synthetic Test Candidate", out + err)
        self.assertNotIn("synthetic-onboarding-source@example.test", out + err)
        self.assertNotIn("+10000000001", out + err)

    def test_default_output_is_project_relative_and_not_tracked(self) -> None:
        old_cwd = Path.cwd()
        try:
            os.chdir(self.tmp.name)
            code, out, err = self.run_generator([])
        finally:
            os.chdir(old_cwd)
        self.assertEqual(code, 0, err)
        output = self.output()
        self.assertTrue(output.exists())
        self.assertIn(str(output), out)
        self.assertNotIn("data/candidate/", str(output))
        if GIT:
            result = subprocess.run(
                [GIT, "-C", str(self.project), "check-ignore", "-q", "--",
                 "data/private/candidate/real_candidate.json"],
                check=False,
            )
            self.assertEqual(result.returncode, 0)

    def test_no_overwrite_without_force(self) -> None:
        code, out, err = self.run_generator([])
        self.assertEqual(code, 0, err)
        before = self.output().read_bytes()
        code, out, err = self.run_generator([])
        self.assertEqual(code, 1)
        self.assertIn("--force", err)
        self.assertEqual(self.output().read_bytes(), before)

    def test_force_and_permissions(self) -> None:
        code, out, err = self.run_generator([])
        self.assertEqual(code, 0, err)
        output = self.output()
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(output.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.project / "data/private").stat().st_mode), 0o700)
        code, out, err = self.run_generator(["--force"])
        self.assertEqual(code, 0, err)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)

    def test_validation_failure_prevents_write(self) -> None:
        data = json.loads(self.source.read_text(encoding="utf-8"))
        data["identity"]["email"] = ""
        self.source.write_text(json.dumps(data), encoding="utf-8")
        code, out, err = self.run_generator([])
        self.assertEqual(code, 1)
        self.assertFalse(self.output().exists())

    def test_git_ignore_failure_prevents_write(self) -> None:
        if not GIT:
            self.skipTest("git is unavailable")
        (self.project / ".gitignore").write_text("data/elsewhere/\n", encoding="utf-8")
        if GIT:
            subprocess.run(["git", "init", "-q", str(self.project)], check=False)
        code, out, err = self.run_generator([])
        self.assertEqual(code, 1)
        self.assertIn("ignored", err.lower())
        self.assertFalse(self.output().exists())

    def test_no_database_created(self) -> None:
        code, out, err = self.run_generator([])
        self.assertEqual(code, 0, err)
        self.assertFalse((self.project / "data/job_agent.sqlite3").exists())
        self.assertFalse((self.project / "data/evidence").exists())

    def test_output_outside_private_rejected(self) -> None:
        code, out, err = self.run_generator(["--output", str(Path(self.tmp.name) / "outside.json")])
        self.assertEqual(code, 1)
        self.assertIn("data/private", err)
        self.assertFalse((Path(self.tmp.name) / "outside.json").exists())

    def test_validate_flag_and_existing_profile_fixture_untouched(self) -> None:
        synthetic = ROOT / "data/candidate/synthetic_candidate.json"
        before = synthetic.read_bytes()
        code, out, err = self.run_generator(["--validate"])
        self.assertEqual(code, 0, err)
        self.assertIn("validation_details", out)
        self.assertEqual(synthetic.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
