"""OpenApply MCP interface.

Concrete stdio client and tool wiring arrive in Milestone 3. OpenApply is an
integration, not the owner of candidate facts, immigration rules, or submission
policy.
"""

from __future__ import annotations

from typing import Protocol

from ...models import Job


class OpenApplyClient(Protocol):
    def search_jobs(self, query: str, location: str | None = None, limit: int = 50) -> list[Job]:
        ...

    def get_job(self, job_id: str) -> Job | None:
        ...

    def save_application_pack(self, job_id: str, payload: dict) -> dict:
        ...

    def close(self) -> None:
        ...
