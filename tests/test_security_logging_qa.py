from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import unittest

from job_agent.config import config_summary, load_project_config
from job_agent.integrations.deepseek import DeepSeekClient, DeepSeekHTTPError
from job_agent.models import Market
from tests.fakes import FakeDeepSeekTransport
from tests.support import ROOT, all_markets_verified_candidate, test_environment
from job_agent.evaluation import build_job_fit_messages
from job_agent.fixtures import load_jobs


class SecurityLoggingQATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.candidate = all_markets_verified_candidate()
        cls.job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_sg_data_001")

    def test_configuration_summary_has_no_secret_material(self) -> None:
        summary = json.dumps(config_summary(self.config)).lower()
        for forbidden in ("api_key", "client_secret", "password", "bearer", "oauth"):
            self.assertNotIn(forbidden, summary)

    def test_prompt_excludes_contact_details(self) -> None:
        messages = build_job_fit_messages(self.job, self.candidate)
        user_content = messages[1]["content"]
        self.assertNotIn("alex.chen@example.test", user_content)
        self.assertNotIn("+86 100", user_content)
        self.assertNotIn("nationality", user_content.lower())
        self.assertNotIn("immigration", user_content.lower())

    def test_deepseek_error_does_not_echo_api_key(self) -> None:
        secret = "qa-secret-key-should-not-appear"
        config = replace(self.config.settings.deepseek, enabled=True)
        transport = FakeDeepSeekTransport("not json")
        client = DeepSeekClient(config, api_key=secret, transport=transport, allow_direct_api_key=True)
        with self.assertRaises(Exception) as captured:
            client.score_job(self.job, self.candidate)
        self.assertNotIn(secret, str(captured.exception))

    def test_deepseek_client_repr_does_not_contain_key(self) -> None:
        secret = "qa-secret-key-should-not-appear"
        config = replace(self.config.settings.deepseek, enabled=True)
        client = DeepSeekClient(config, api_key=secret, transport=FakeDeepSeekTransport("{}"), allow_direct_api_key=True)
        self.assertNotIn(secret, repr(client))
        self.assertNotIn(secret, str(client))

    def test_test_environment_has_no_real_deepseek_key(self) -> None:
        with test_environment():
            import os

            self.assertNotIn("DEEPSEEK_API_KEY", os.environ)


if __name__ == "__main__":
    unittest.main()
