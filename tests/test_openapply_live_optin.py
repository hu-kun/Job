"""Opt-in read-only OpenApply MCP smoke test.

Run only with an explicitly supplied MCP path and an isolated OPENAPPLY_HOME:

    OPENAPPLY_LIVE=1 \
    OPENAPPLY_MCP_PATH=/abs/path/to/openapply/dist/mcp.js \
    OPENAPPLY_HOME=/tmp/openapply-qa-home \
    PYTHONPATH=src:. .venv/bin/python -m unittest tests.test_openapply_live_optin -v

No sync, fill, submit, profile, pack or dashboard tool is called.
"""

from __future__ import annotations

import asyncio
import os
import unittest

from job_agent.integrations.openapply import OpenApplyMcpClient


LIVE = os.environ.get("OPENAPPLY_LIVE") == "1"
MCP_PATH = os.environ.get("OPENAPPLY_MCP_PATH")
HOME = os.environ.get("OPENAPPLY_HOME")


@unittest.skipUnless(LIVE and MCP_PATH and HOME, "opt-in live OpenApply test not configured")
class OpenApplyLiveOptInTests(unittest.TestCase):
    def test_read_only_handshake_and_stats(self) -> None:
        async def scenario():
            client = OpenApplyMcpClient(
                ["node", MCP_PATH],
                env=build_subprocess_environment(
                    {"OPENAPPLY_HOME": HOME},
                    parent_env=os.environ,
                ),
                request_timeout=30.0,
            )
            try:
                init = await client.initialize()
                self.assertEqual(init["serverInfo"]["name"], "openapply")
                tools = await client.list_tools()
                names = {tool["name"] for tool in tools}
                self.assertTrue({"search_jobs", "get_job", "index_stats"}.issubset(names))
                stats = await client.call_tool("index_stats", {}, timeout=30.0)
                self.assertFalse(stats.is_error)
                result = await client.call_tool("search_jobs", {"limit": 1}, timeout=30.0)
                self.assertFalse(result.is_error)
                payload = result.json()
                self.assertIn("total", payload)
            finally:
                await client.close()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
