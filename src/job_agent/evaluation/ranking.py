"""Deterministic ranking of job scores.

Ranking is a read-only convenience over persisted/validated scores. It never
changes eligibility or submission authorization.
"""

from __future__ import annotations

from typing import Iterable

from ..models import JobScore


def rank_scores(
    scores: Iterable[JobScore],
    min_score: float = 0.0,
    limit: int | None = None,
) -> tuple[JobScore, ...]:
    """Sort by score, career fit, technical fit, readiness, then job ID.

    The secondary fields make score ties understandable while retaining a
    stable final key for reproducibility.
    """
    filtered = [score for score in scores if score.stage_b_score >= min_score]
    filtered.sort(key=lambda score: (
        -score.stage_b_score,
        -float(score.subscores.get("career_fit", 0.0)),
        -float(score.subscores.get("technical_fit", 0.0)),
        -float(score.subscores.get("readiness", 0.0)),
        score.job_id,
    ))
    if limit is not None:
        if limit < 0:
            raise ValueError("limit must be non-negative")
        filtered = filtered[:limit]
    return tuple(filtered)
