"""Discovery source interface.

Milestone 1 defines the contract. Concrete OpenApply, Greenhouse, Lever,
Ashby, Workday, career-page, LinkedIn-assisted, and Chinese-platform adapters
arrive in later milestones.
"""

from __future__ import annotations

from typing import Protocol

from ..models import Job


class JobDiscoverySource(Protocol):
    name: str

    def discover(self) -> list[Job]:
        """Return normalized jobs from this source.

        Implementations must respect platform terms, official APIs, rate
        limits, and access restrictions. They must not bypass CAPTCHAs or
        authentication.
        """
        ...
