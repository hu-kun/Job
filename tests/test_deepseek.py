from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from job_agent.config import load_project_config
from job_agent.evaluation import (
    EvaluationResponseError,
    build_job_fit_messages,
    candidate_evaluation_context,
    parse_job_fit_response,
    weighted_score,
)
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.integrations.deepseek import (
    DeepSeekClient,
    DeepSeekConfigurationError,
    DeepSeekHTTPError,
    DeepSeekResponseError,
)
from job_agent.models import Market


ROOT = Path(__file__).resolve().parents[1]


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.headers = None

    def post_json(self, url, headers, payload, timeout):
        self.calls.append({"url": url, "payload": payload, "timeout": timeout})
        self.headers = headers
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def content_response(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


def valid_content(score: float = 87.35) -> str:
    return json.dumps({
        "subscores": {
            "technical_skills": 92,
            "role_responsibilities": 88,
            "seniority_career": 85,
            "compensation": 80,
            "location_work_arrangement": 90,
            "industry_company": 84,
        },
        "explanation": "Synthetic explanation citing the job requirements and verified candidate facts.",
    })


class DeepSeekTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.deepseek_config = replace(cls.config.settings.deepseek, enabled=True)
        cls.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        cls.job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_sg_data_001")

    def client(self, responses, config=None) -> tuple[DeepSeekClient, FakeTransport]:
        transport = FakeTransport(responses)
        client = DeepSeekClient(
            config or self.deepseek_config,
            api_key="test-key-not-real",
            transport=transport,
            allow_direct_api_key=True,
        )
        return client, transport

    def test_weighted_score(self) -> None:
        score = weighted_score({
            "technical_skills": 92,
            "role_responsibilities": 88,
            "seniority_career": 85,
            "compensation": 80,
            "location_work_arrangement": 90,
            "industry_company": 84,
        })
        self.assertEqual(score, 87.35)

    def test_score_job(self) -> None:
        client, transport = self.client([content_response(valid_content())])
        score = client.score_job(self.job, self.candidate)
        self.assertEqual(score.job_id, self.job.id)
        self.assertEqual(score.stage_b_score, 87.35)
        self.assertEqual(score.band, "eligible")
        self.assertEqual(score.scoring_model, self.config.settings.deepseek.model)
        self.assertEqual(score.prompt_version, "job-fit-v1")
        self.assertEqual(score.job_description_snapshot, self.job.description)
        self.assertIn("verified candidate facts", score.explanation)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(transport.calls[0]["payload"]["model"], self.config.settings.deepseek.model)
        self.assertNotIn("test-key-not-real", json.dumps(transport.calls[0]["payload"]))
        self.assertEqual(transport.headers["Authorization"], "Bearer test-key-not-real")

    def test_candidate_context_excludes_contact_and_immigration(self) -> None:
        context = candidate_evaluation_context(self.candidate, Market.SG)
        serialized = json.dumps(context, ensure_ascii=False)
        self.assertNotIn("alex.chen@example.test", serialized)
        self.assertNotIn("+86 100", serialized)
        self.assertNotIn("immigration", serialized.lower())
        self.assertNotIn("nationality", serialized.lower())
        self.assertIn("Python", serialized)

    def test_prompt_excludes_contact_details(self) -> None:
        messages = build_job_fit_messages(self.job, self.candidate)
        serialized = json.dumps(messages, ensure_ascii=False)
        self.assertNotIn("alex.chen@example.test", serialized)
        self.assertNotIn("+86 100", serialized)
        self.assertIn("Synthetic Data Co", serialized)

    def test_missing_api_key(self) -> None:
        with self.assertRaises(DeepSeekConfigurationError):
            DeepSeekClient(self.deepseek_config, api_key=" ")

    def test_disabled_by_default(self) -> None:
        with self.assertRaises(DeepSeekConfigurationError):
            DeepSeekClient(self.config.settings.deepseek, api_key="test")

    def test_submission_authorization_forbidden(self) -> None:
        config = replace(self.deepseek_config, allow_submission_authorization=True)
        with self.assertRaises(DeepSeekConfigurationError):
            DeepSeekClient(config, api_key="test")

    def test_malformed_response(self) -> None:
        client, _ = self.client([content_response("not json")])
        with self.assertRaises(DeepSeekResponseError):
            client.score_job(self.job, self.candidate)

    def test_missing_subscores(self) -> None:
        content = json.dumps({"subscores": {"technical_skills": 90}, "explanation": "x"})
        client, _ = self.client([content_response(content)])
        with self.assertRaises(DeepSeekResponseError):
            client.score_job(self.job, self.candidate)

    def test_out_of_range_subscore(self) -> None:
        content = json.loads(valid_content())
        content["subscores"]["technical_skills"] = 101
        client, _ = self.client([content_response(json.dumps(content))])
        with self.assertRaises(DeepSeekResponseError):
            client.score_job(self.job, self.candidate)

    def test_retry_on_rate_limit(self) -> None:
        config = replace(self.deepseek_config, max_retries=1)
        client, transport = self.client(
            [DeepSeekHTTPError(429, "rate limited"), content_response(valid_content())],
            config=config,
        )
        with patch("job_agent.integrations.deepseek.client.time.sleep") as sleep:
            score = client.score_job(self.job, self.candidate)
        self.assertEqual(score.stage_b_score, 87.35)
        self.assertEqual(len(transport.calls), 2)
        sleep.assert_called_once()

    def test_parse_job_fit_response_directly(self) -> None:
        score = parse_job_fit_response(valid_content(), self.job, "model")
        self.assertEqual(score.stage_b_score, 87.35)


class EvaluationResponseTests(unittest.TestCase):
    def test_missing_explanation_rejected(self) -> None:
        content = json.dumps({
            "subscores": {
                "technical_skills": 90,
                "role_responsibilities": 90,
                "seniority_career": 90,
                "compensation": 90,
                "location_work_arrangement": 90,
                "industry_company": 90,
            }
        })
        job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_sg_data_001")
        with self.assertRaises(EvaluationResponseError):
            parse_job_fit_response(content, job, "model")


if __name__ == "__main__":
    unittest.main()
