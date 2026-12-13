"""Two-stage job evaluation pipeline.

Stage A is deterministic hard eligibility. A hard failure skips the AI call.
A review result still gets an AI score for the human reviewer, but is marked as
not passing Stage A. The AI score is persisted with model, prompt version,
timestamp, subscores, explanation, and job-description snapshot.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..database.protocols import JobScoreRepositoryProtocol
from ..eligibility import EligibilityContext, EligibilityEngine, ImmigrationRules
from ..models import (
    ApplicationRecord,
    CandidateProfile,
    EligibilityResult,
    Job,
    JobScore,
)
from .interfaces import JobEvaluator


@dataclass(frozen=True)
class EvaluationOutcome:
    job: Job
    eligibility: EligibilityResult
    score: JobScore | None
    skipped_reason: str | None = None

    @property
    def stage_a_passed(self) -> bool:
        return self.eligibility.passed

    @property
    def stage_b_band(self) -> str | None:
        return self.score.band if self.score else None


class JobEvaluationService:
    def __init__(
        self,
        eligibility_engine: EligibilityEngine,
        evaluator: JobEvaluator,
        score_repository: JobScoreRepositoryProtocol,
    ):
        self.eligibility_engine = eligibility_engine
        self.evaluator = evaluator
        self.score_repository = score_repository

    def evaluate(
        self,
        job: Job,
        candidate: CandidateProfile,
        immigration_rules: ImmigrationRules,
        existing_applications: tuple[ApplicationRecord, ...] = (),
        *,
        store_score: bool = True,
    ) -> EvaluationOutcome:
        eligibility = self.eligibility_engine.evaluate(
            EligibilityContext(
                candidate=candidate,
                job=job,
                immigration_rules=immigration_rules,
                existing_applications=existing_applications,
            )
        )
        if eligibility.failed_checks:
            return EvaluationOutcome(
                job=job,
                eligibility=eligibility,
                score=None,
                skipped_reason="hard_eligibility_failed",
            )

        score = self.evaluator.evaluate(job, candidate)
        score = replace(
            score,
            job_id=job.id,
            stage_a_passed=eligibility.passed,
        )
        if store_score:
            self.score_repository.create(score)
        return EvaluationOutcome(job=job, eligibility=eligibility, score=score)
