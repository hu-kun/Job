"""AI evaluation interface."""

from __future__ import annotations

from typing import Protocol

from ..models import CandidateProfile, Job, JobScore


class JobEvaluator(Protocol):
    model_name: str
    prompt_version: str

    def evaluate(self, job: Job, candidate: CandidateProfile) -> JobScore:
        """Score job fit and return a fully attributed explanation.

        The result is an input to deterministic eligibility and submission
        policy. It is never an authorization to submit.
        """
        ...
