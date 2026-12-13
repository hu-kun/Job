"""Candidate facts shared across markets.

Market policies describe what each country requires. This module holds the
candidate's own facts, so the same notice period and current location are not
duplicated three times.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CandidateProfile:
    current_location: str
    notice_period: str
    # Nationality/citizenship is deliberately not inferred. Add it only if the
    # user provides it and wants it filled automatically.
    nationality: str | None = None

    @property
    def current_city(self) -> str:
        return self.current_location.split(",")[0].strip()

    @property
    def current_country(self) -> str:
        parts = [part.strip() for part in self.current_location.split(",") if part.strip()]
        return parts[-1] if parts else self.current_location


DEFAULT_CANDIDATE = CandidateProfile(
    current_location="Guangzhou, China",
    notice_period="30 days",
)
