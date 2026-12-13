"""Minimal MCP stdio client for the local OpenApply server.

This uses only the Python standard library. The MCP stdio transport is
newline-delimited JSON-RPC 2.0. Keeping Phase 0 dependency-free makes the
smoke test auditable; the interface can be swapped for the official Python
MCP SDK later without changing the orchestrator's call sites.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
from typing import Any


LOG = logging.getLogger(__name__)


class McpError(RuntimeError):
    def __init__(self, code: int | None, message: str, data: Any = None):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f"MCP error {code}: {message}")


@dataclass(frozen=True)
class ToolResult:
    is_error: bool
    text: str
    raw: dict[str, Any]

    def json(self) -> Any:
        return json.loads(self.text)


class OpenApplyMcpClient:
    """A long-lived OpenApply MCP server process over stdio."""

    def __init__(
        self,
        command: list[str],
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        protocol_version: str = "2025-06-18",
    ) -> None:
        self.command = command
        self.env = env
        self.cwd = str(cwd) if cwd is not None else None
        self.protocol_version = protocol_version

        self._proc: asyncio.subprocess.Process | None = None
        self._stdout_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._next_id = 0
        self._notifications: list[dict[str, Any]] = []
        self._stderr: deque[str] = deque(maxlen=200)
        self.server_info: dict[str, Any] | None = None
        self.server_capabilities: dict[str, Any] | None = None
        self.instructions: str | None = None

    @property
    def stderr_tail(self) -> str:
        return "\n".join(self._stderr)

    async def __aenter__(self) -> "OpenApplyMcpClient":
        await self.start()
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()

    async def start(self) -> None:
        if self._proc is not None:
            return
        env = dict(os.environ if self.env is None else self.env)
        self._proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=self.cwd,
            limit=10 * 1024 * 1024,
        )
        self._stdout_task = asyncio.create_task(self._read_stdout(), name="mcp-stdout")
        self._stderr_task = asyncio.create_task(self._read_stderr(), name="mcp-stderr")

    async def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        while True:
            line = await self._proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError:
                LOG.warning("non-JSON MCP stdout: %s", text[:200])
                continue

            if "id" in message and ("result" in message or "error" in message):
                future = self._pending.pop(int(message["id"]), None)
                if future and not future.done():
                    future.set_result(message)
                continue

            if "method" in message and "id" in message:
                # The OpenApply server does not use server->client requests.
                # Answer method-not-found rather than leaving it waiting.
                await self._send({
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32601, "message": "Method not found"},
                })
                continue

            self._notifications.append(message)

        # Fail any pending request if the server exits.
        for future in self._pending.values():
            if not future.done():
                future.set_exception(McpError(None, "MCP server exited"))
        self._pending.clear()

    async def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        while True:
            line = await self._proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip()
            if text:
                self._stderr.append(text)
                LOG.debug("openapply mcp stderr: %s", text)

    async def _send(self, message: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError("MCP client is not started")
        payload = json.dumps(message, ensure_ascii=False) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        if self._proc is None:
            await self.start()
        self._next_id += 1
        request_id = self._next_id
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        message: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            message["params"] = params
        await self._send(message)

        try:
            response = await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            raise McpError(None, f"{method} timed out after {timeout:g}s") from None

        if "error" in response:
            error = response["error"] or {}
            raise McpError(error.get("code"), error.get("message", "unknown error"), error.get("data"))
        return response.get("result") or {}

    async def initialize(self) -> dict[str, Any]:
        result = await self.request(
            "initialize",
            {
                "protocolVersion": self.protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "openapply-orchestrator-phase0", "version": "0.1.0"},
            },
            timeout=30.0,
        )
        self.server_info = result.get("serverInfo")
        self.server_capabilities = result.get("capabilities")
        self.instructions = result.get("instructions")
        self.protocol_version = result.get("protocolVersion", self.protocol_version)
        await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    async def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            result = await self.request("tools/list", params, timeout=30.0)
            tools.extend(result.get("tools", []))
            cursor = result.get("nextCursor")
            if not cursor:
                return tools

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        timeout: float = 60.0,
    ) -> ToolResult:
        result = await self.request(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
            timeout=timeout,
        )
        blocks = result.get("content") or []
        text = "\n".join(
            block.get("text", "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        return ToolResult(is_error=bool(result.get("isError")), text=text, raw=result)

    async def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            if proc.returncode is None:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except Exception:
                    pass
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
        for task in (self._stdout_task, self._stderr_task):
            if task is not None:
                task.cancel()
        for task in (self._stdout_task, self._stderr_task):
            if task is not None:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self._stdout_task = None
        self._stderr_task = None
