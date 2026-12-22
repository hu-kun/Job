"""Minimal, production-oriented MCP stdio client for OpenApply.

OpenApply is an external discovery/ATS integration. It does not own candidate
facts, immigration rules or submission policy. This client only speaks the MCP
stdio protocol; it has no submission-authorization behavior.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
import json
import logging
from pathlib import Path
from typing import Any

from ...security.environment import build_subprocess_environment

LOG = logging.getLogger(__name__)


class McpError(RuntimeError):
    def __init__(self, code: int | None, message: str, data: Any = None):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f"MCP error {code}: {message}")


class McpTimeoutError(McpError):
    pass


class McpConnectionError(McpError):
    pass


class McpProtocolError(McpError):
    pass


@dataclass(frozen=True)
class ToolResult:
    is_error: bool
    text: str
    raw: dict[str, Any]

    def json(self) -> Any:
        return json.loads(self.text)


class OpenApplyMcpClient:
    """Long-lived MCP client with explicit reconnect and timeout behavior."""

    def __init__(
        self,
        command: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        protocol_version: str = "2025-06-18",
        request_timeout: float = 60.0,
    ):
        self.command = command
        self.env = env
        self.cwd = str(cwd) if cwd is not None else None
        self.protocol_version = protocol_version
        self.request_timeout = request_timeout
        self._proc: asyncio.subprocess.Process | None = None
        self._stdout_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._next_id = 0
        self._notifications: list[dict[str, Any]] = []
        # Only sanitized summaries are retained. Raw child stderr is never
        # stored, logged, re-raised, persisted or exposed to a dashboard.
        self._stderr: deque[str] = deque(maxlen=200)
        self.server_info: dict[str, Any] | None = None
        self.server_capabilities: dict[str, Any] | None = None
        self.instructions: str | None = None
        self.tool_names: set[str] = set()
        self._initialized = False

    @property
    def stderr_tail(self) -> str:
        return "\n".join(self._stderr)

    @property
    def connected(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def __aenter__(self) -> "OpenApplyMcpClient":
        await self.start()
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()

    async def start(self) -> None:
        if self.connected:
            return
        await self.close()
        # Do not inherit the complete parent environment. The helper copies
        # only allowlisted launch variables and rejects arbitrary explicit
        # secrets. OPENAPPLY_HOME is included only when explicitly supplied.
        env = build_subprocess_environment(self.env)
        self._proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=self.cwd,
            limit=10 * 1024 * 1024,
        )
        self._stdout_task = asyncio.create_task(self._read_stdout(), name="openapply-mcp-stdout")
        self._stderr_task = asyncio.create_task(self._read_stderr(), name="openapply-mcp-stderr")
        self._initialized = False

    async def reconnect(self) -> dict[str, Any]:
        await self.close()
        await self.start()
        return await self.initialize()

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
            except json.JSONDecodeError as exc:
                error = McpProtocolError(
                    None, f"non-JSON MCP stdout received ({len(text)} bytes)"
                )
                for future in self._pending.values():
                    if not future.done():
                        future.set_exception(error)
                self._pending.clear()
                continue
            if "id" in message and ("result" in message or "error" in message):
                future = self._pending.pop(int(message["id"]), None)
                if future and not future.done():
                    future.set_result(message)
                continue
            if "method" in message and "id" in message:
                await self._send({
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32601, "message": "Method not found"},
                })
                continue
            self._notifications.append(message)

        error = McpConnectionError(None, "OpenApply MCP server exited")
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)
        self._pending.clear()

    async def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        while True:
            line = await self._proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip()
            if text:
                summary = f"stderr output received ({len(text)} bytes)"
                self._stderr.append(summary)
                # Never log or retain arbitrary child output. Diagnostics are
                # bounded and content-free.
                LOG.debug("openapply mcp %s", summary)

    async def _send(self, message: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise McpConnectionError(None, "OpenApply MCP client is not started")
        try:
            self._proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
            await self._proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise McpConnectionError(None, f"OpenApply MCP write failed: {exc}") from exc

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if not self.connected:
            await self.start()
        if not self._initialized and method != "initialize":
            await self.initialize()
        self._next_id += 1
        request_id = self._next_id
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        try:
            await self._send(message)
        except Exception:
            self._pending.pop(request_id, None)
            raise
        try:
            response = await asyncio.wait_for(future, timeout=timeout or self.request_timeout)
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            # A timed-out stdio request leaves the protocol stream ambiguous.
            await self.close()
            raise McpTimeoutError(None, f"{method} timed out after {timeout or self.request_timeout:g}s")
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
                "clientInfo": {"name": "job-agent", "version": "0.1.0"},
            },
            timeout=30.0,
        )
        self.server_info = result.get("serverInfo")
        self.server_capabilities = result.get("capabilities")
        self.instructions = result.get("instructions")
        self.protocol_version = result.get("protocolVersion", self.protocol_version)
        await self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._initialized = True
        return result

    async def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            params = {"cursor": cursor} if cursor else {}
            result = await self.request("tools/list", params, timeout=30.0)
            tools.extend(result.get("tools", []))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        self.tool_names = {tool["name"] for tool in tools if isinstance(tool, dict) and tool.get("name")}
        return tools

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        reconnect_on_connection_error: bool = False,
    ) -> ToolResult:
        if not self.tool_names:
            await self.list_tools()
        if name not in self.tool_names:
            raise McpError(None, f"Unknown OpenApply tool: {name}")
        try:
            result = await self.request(
                "tools/call",
                {"name": name, "arguments": arguments or {}},
                timeout=timeout,
            )
        except McpConnectionError:
            if not reconnect_on_connection_error:
                raise
            await self.reconnect()
            await self.list_tools()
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
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass
        self._stdout_task = None
        self._stderr_task = None
        self._initialized = False
        error = McpConnectionError(None, "OpenApply MCP client closed")
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)
        self._pending.clear()
