from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import unittest

from job_agent.integrations.openapply import (
    McpError,
    McpTimeoutError,
    OpenApplyMcpClient,
)


ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tests" / "fixtures" / "mcp" / "mock_openapply_server.py"


def run(coro):
    return asyncio.run(coro)


class OpenApplyMcpClientTests(unittest.TestCase):
    def client(self, timeout: float = 5.0) -> OpenApplyMcpClient:
        return OpenApplyMcpClient(
            [sys.executable, str(SERVER)],
            env={"PATH": "/usr/bin:/bin", "PYTHONPATH": ""},
            request_timeout=timeout,
        )

    def test_initialize_and_list_tools(self) -> None:
        async def scenario():
            client = self.client()
            try:
                init = await client.initialize()
                self.assertEqual(init["serverInfo"]["name"], "mock-openapply")
                tools = await client.list_tools()
                names = {tool["name"] for tool in tools}
                self.assertIn("search_jobs", names)
                self.assertIn("get_job", names)
                self.assertEqual(client.tool_names, names)
            finally:
                await client.close()

        run(scenario())

    def test_search_and_get_job(self) -> None:
        async def scenario():
            client = self.client()
            try:
                await client.initialize()
                await client.list_tools()
                result = await client.call_tool("search_jobs", {"query": "data"})
                self.assertFalse(result.is_error)
                payload = result.json()
                self.assertEqual(payload["total"], 1)
                self.assertEqual(payload["jobs"][0]["id"], "greenhouse:acme:1")
                full = await client.call_tool("get_job", {"job_id": "greenhouse:acme:1"})
                self.assertIn("Python", full.json()["job"]["description"])
            finally:
                await client.close()

        run(scenario())

    def test_unknown_tool_rejected_before_call(self) -> None:
        async def scenario():
            client = self.client()
            try:
                await client.initialize()
                await client.list_tools()
                with self.assertRaises(McpError):
                    await client.call_tool("submit_application", {})
            finally:
                await client.close()

        run(scenario())

    def test_timeout_closes_stream_and_reconnect_works(self) -> None:
        async def scenario():
            client = self.client(timeout=0.1)
            try:
                await client.initialize()
                await client.list_tools()
                with self.assertRaises(McpTimeoutError):
                    await client.call_tool("slow_tool", {})
                self.assertFalse(client.connected)
                await client.reconnect()
                await client.list_tools()
                result = await client.call_tool("search_jobs", {})
                self.assertEqual(result.json()["total"], 1)
            finally:
                await client.close()

        run(scenario())

    def test_process_exit_and_reconnect(self) -> None:
        async def scenario():
            client = self.client()
            try:
                await client.initialize()
                await client.list_tools()
                with self.assertRaises(Exception):
                    await client.call_tool("exit_tool", {})
                result = await client.call_tool(
                    "search_jobs",
                    {},
                    reconnect_on_connection_error=True,
                )
                self.assertEqual(result.json()["total"], 1)
            finally:
                await client.close()

        run(scenario())

    def test_malformed_tool_payload_is_surfaced(self) -> None:
        async def scenario():
            client = self.client()
            try:
                await client.initialize()
                await client.list_tools()
                result = await client.call_tool("bad_payload", {})
                with self.assertRaises(json.JSONDecodeError):
                    result.json()
            finally:
                await client.close()

        run(scenario())


if __name__ == "__main__":
    unittest.main()
