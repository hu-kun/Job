"""AI inference interface.

DeepSeek is an evaluator and writer only. This interface deliberately has no
method for authorizing a submission.
"""

from __future__ import annotations

from typing import Protocol

from ...models import CandidateProfile, Job, JobScore


class AIClient(Protocol):
    model_name: str

    def score_job(self, job: Job, candidate: CandidateProfile) -> JobScore:
        ...

    def draft_text(self, *, task: str, verified_facts: str, instructions: str) -> str:
        """Draft text using only the supplied verified facts."""
        ...
