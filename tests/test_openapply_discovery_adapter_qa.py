from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import unittest

from job_agent.config import load_project_config
from job_agent.integrations.openapply import (
    OpenApplyDiscoveryAdapter,
    OpenApplyValidationError,
    OpenApplyMcpClient,
    ToolResult,
)
from job_agent.models import Market


ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tests" / "fixtures" / "mcp" / "mock_openapply_server.py"


class FakeToolClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def call_tool(self, name, arguments=None, **kwargs):
        self.calls.append((name, arguments))
        return ToolResult(is_error=False, text=json.dumps(self.payload), raw={})


def run(coro):
    return asyncio.run(coro)


class OpenApplyDiscoveryAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_project_config(ROOT)

    def test_search_normalizes_brief_job(self) -> None:
        async def scenario():
            client = OpenApplyMcpClient(
                [sys.executable, str(SERVER)],
                env={"PATH": "/usr/bin:/bin", "PYTHONPATH": ""},
                request_timeout=5.0,
            )
            try:
                adapter = OpenApplyDiscoveryAdapter(client, self.config.markets)
                result = await adapter.search(location="Singapore", limit=10)
                self.assertEqual(result.total, 1)
                self.assertEqual(len(result.jobs), 1)
                job = result.jobs[0]
                self.assertEqual(job.id, "greenhouse:acme:1")
                self.assertEqual(job.source, "openapply")
                self.assertEqual(job.ats_platform, "greenhouse")
                self.assertEqual(job.country_code, Market.SG)
                self.assertEqual(job.salary_currency, "SGD")
                self.assertIsNotNone(job.salary_min)
                self.assertIn("Synthetic", job.description)
                self.assertIsNotNone(job.raw)
            finally:
                await client.close()

        run(scenario())

    def test_hydrate_uses_full_get_job_description(self) -> None:
        async def scenario():
            client = OpenApplyMcpClient(
                [sys.executable, str(SERVER)],
                env={"PATH": "/usr/bin:/bin", "PYTHONPATH": ""},
                request_timeout=5.0,
            )
            try:
                adapter = OpenApplyDiscoveryAdapter(client, self.config.markets)
                result = await adapter.search(limit=1, hydrate=True)
                self.assertEqual(len(result.jobs), 1)
                self.assertIn("Python", result.jobs[0].description)
                self.assertNotEqual(result.jobs[0].description, "Synthetic OpenApply discovery result.")
            finally:
                await client.close()

        run(scenario())

    def test_malformed_job_is_reported_and_skipped(self) -> None:
        payload = {"total": 1, "jobs": [{"id": "x", "title": "", "company": "X", "url": "https://x.test"}]}
        adapter = OpenApplyDiscoveryAdapter(FakeToolClient(payload), self.config.markets)
        result = run(adapter.search())
        self.assertEqual(result.total, 1)
        self.assertEqual(result.jobs, ())
        self.assertEqual(len(result.errors), 1)

    def test_non_json_tool_payload_is_rejected(self) -> None:
        class BadClient:
            async def call_tool(self, name, arguments=None, **kwargs):
                return ToolResult(is_error=False, text="not-json", raw={})

        adapter = OpenApplyDiscoveryAdapter(BadClient(), self.config.markets)
        with self.assertRaises(OpenApplyValidationError):
            run(adapter.search())

    def test_tool_error_is_rejected(self) -> None:
        class ErrorClient:
            async def call_tool(self, name, arguments=None, **kwargs):
                return ToolResult(is_error=True, text="mock error", raw={})

        adapter = OpenApplyDiscoveryAdapter(ErrorClient(), self.config.markets)
        with self.assertRaises(Exception):
            run(adapter.search())


if __name__ == "__main__":
    unittest.main()
