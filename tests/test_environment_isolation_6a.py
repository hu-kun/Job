from __future__ import annotations

import asyncio
import io
import logging
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from job_agent.integrations.openapply.mcp_client import OpenApplyMcpClient
from job_agent.security.environment import (
    EnvironmentIsolationError,
    allowed_environment_names,
    build_subprocess_environment,
    validate_explicit_environment,
)
from job_agent.security.logging import RedactingFormatter, RedactionFilter


class EnvironmentIsolationTests(unittest.TestCase):
    def test_no_explicit_environment_is_supported(self) -> None:
        env = build_subprocess_environment(None, parent_env={"PATH": "/bin"}, platform_name="linux")
        self.assertEqual(env["PATH"], "/bin")

    def test_parent_secrets_are_not_inherited(self) -> None:
        env = build_subprocess_environment(
            {"PATH": "/bin", "HOME": "/home/test", "LANG": "C"},
            parent_env={
                "PATH": "/bin",
                "HOME": "/home/test",
                "DEEPSEEK_API_KEY": "fake-secret",
                "GMAIL_CLIENT_SECRET": "fake-secret",
                "AWS_SECRET_ACCESS_KEY": "fake-secret",
                "SSH_AUTH_SOCK": "/tmp/agent",
                "GITHUB_TOKEN": "fake-secret",
                "OPENAPPLY_HOME": "/parent/home",
                "PYTHONPATH": "/parent/python",
                "OPENAPPLY_AUTOSYNC": "1",
            },
            platform_name="linux",
        )
        self.assertEqual(env["PATH"], "/bin")
        for key in (
            "DEEPSEEK_API_KEY", "GMAIL_CLIENT_SECRET", "AWS_SECRET_ACCESS_KEY",
            "SSH_AUTH_SOCK", "GITHUB_TOKEN", "OPENAPPLY_HOME", "PYTHONPATH",
            "OPENAPPLY_AUTOSYNC",
        ):
            self.assertNotIn(key, env)

    def test_explicit_environment_is_allowlisted(self) -> None:
        validate_explicit_environment(None, platform_name="linux")
        with self.assertRaises(EnvironmentIsolationError):
            build_subprocess_environment({"PATH": 1}, parent_env={}, platform_name="linux")
        with self.assertRaises(EnvironmentIsolationError):
            validate_explicit_environment({"DEEPSEEK_API_KEY": "fake"}, platform_name="linux")
        with self.assertRaises(EnvironmentIsolationError):
            build_subprocess_environment({"DEEPSEEK_API_KEY": "fake"}, parent_env={}, platform_name="linux")
        with self.assertRaises(EnvironmentIsolationError):
            build_subprocess_environment(
                {"OPENAPPLY_AUTOSYNC": "0"},
                parent_env={},
                platform_name="linux",
            )
        env = build_subprocess_environment(
            {"OPENAPPLY_HOME": "/explicit"},
            parent_env={},
            platform_name="linux",
        )
        self.assertEqual(env["OPENAPPLY_HOME"], "/explicit")

    def test_windows_runtime_variables_are_allowed(self) -> None:
        env = build_subprocess_environment(
            {"PATH": "C:/Windows", "SystemRoot": "C:/Windows", "COMSPEC": "C:/Windows/cmd.exe"},
            parent_env={},
            platform_name="win32",
        )
        self.assertIn("SystemRoot", env)
        self.assertIn("COMSPEC", env)
        self.assertIn("SYSTEMROOT", allowed_environment_names("win32"))

    def test_openapply_start_uses_filtered_environment(self) -> None:
        client = OpenApplyMcpClient(["node"], env={"PATH": "/bin"})
        fake_process = MagicMock()
        fake_process.returncode = 0
        fake_process.stdin = MagicMock()
        fake_process.stdout.readline = AsyncMock(return_value=b"")
        fake_process.stderr.readline = AsyncMock(return_value=b"")
        with patch(
            "job_agent.integrations.openapply.mcp_client.build_subprocess_environment",
            return_value={"PATH": "/bin"},
        ) as filtered, patch(
            "job_agent.integrations.openapply.mcp_client.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
            return_value=fake_process,
        ) as spawn:
            async def scenario():
                await client.start()
                await client.close()
            asyncio.run(scenario())
        filtered.assert_called_once_with({"PATH": "/bin"})
        self.assertEqual(spawn.call_args.kwargs["env"], {"PATH": "/bin"})

    def test_openapply_stderr_is_not_logged_raw(self) -> None:
        client = OpenApplyMcpClient(["node"], env={"PATH": "/bin"})
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(RedactionFilter())
        handler.setFormatter(RedactingFormatter("%(message)s"))
        logger = logging.getLogger("job_agent.integrations.openapply.mcp_client")
        logger.handlers = []
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        logger.propagate = False

        async def scenario():
            reader = asyncio.StreamReader()
            reader.feed_data(b"DEEPSEEK_API_KEY=fake-secret-value\n")
            reader.feed_eof()
            client._proc = MagicMock()
            client._proc.stderr = reader
            await client._read_stderr()

        asyncio.run(scenario())
        handler.flush()
        output = stream.getvalue()
        self.assertNotIn("fake-secret-value", output)
        self.assertIn("bytes", output)
        self.assertNotIn("fake-secret-value", client.stderr_tail)
        self.assertIn("bytes", client.stderr_tail)


if __name__ == "__main__":
    unittest.main()
