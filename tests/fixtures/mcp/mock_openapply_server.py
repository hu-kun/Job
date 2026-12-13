#!/usr/bin/env python3
"""Tiny mock MCP server for OpenApply client tests. No network, no real data."""
from __future__ import annotations

import json
import sys
import time


TOOLS = [
    {"name": "search_jobs", "description": "mock search", "inputSchema": {"type": "object"}},
    {"name": "get_job", "description": "mock get", "inputSchema": {"type": "object"}},
    {"name": "slow_tool", "description": "mock slow", "inputSchema": {"type": "object"}},
    {"name": "bad_payload", "description": "mock malformed result", "inputSchema": {"type": "object"}},
    {"name": "exit_tool", "description": "mock process exit", "inputSchema": {"type": "object"}},
]

JOB = {
    "id": "greenhouse:acme:1",
    "title": "Senior Data Engineer",
    "company": "Acme Synthetic",
    "location": "Singapore",
    "remote": False,
    "salary": "S$9,000-S$11,000",
    "posted": "2026-12-10",
    "url": "https://greenhouse.example.test/acme/jobs/1",
    "snippet": "Synthetic OpenApply discovery result.",
}


def send(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def content(value):
    return {"content": [{"type": "text", "text": json.dumps(value)}]}


def main():
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = request.get("method")
        request_id = request.get("id")
        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": request.get("params", {}).get("protocolVersion", "2025-06-18"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "mock-openapply", "version": "0.0.1"},
                    "instructions": "Mock OpenApply server for tests.",
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            name = request.get("params", {}).get("name")
            if name == "search_jobs":
                send({"jsonrpc": "2.0", "id": request_id, "result": content({"total": 1, "jobs": [JOB]})})
            elif name == "get_job":
                job = dict(JOB)
                job["description"] = "Synthetic full description with Python, SQL, Airflow and dbt."
                job["descriptionComplete"] = True
                send({"jsonrpc": "2.0", "id": request_id, "result": content({"job": job})})
            elif name == "slow_tool":
                time.sleep(5)
                send({"jsonrpc": "2.0", "id": request_id, "result": content({"ok": True})})
            elif name == "bad_payload":
                send({"jsonrpc": "2.0", "id": request_id, "result": {"content": [{"type": "text", "text": "not-json"}]}})
            elif name == "exit_tool":
                sys.exit(0)
            else:
                send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "unknown tool"}})
        else:
            if request_id is not None:
                send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "method not found"}})


if __name__ == "__main__":
    main()
