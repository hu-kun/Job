from __future__ import annotations

import unittest

from job_agent.evaluation import rank_scores, weighted_score
from job_agent.models import JobScore


def score(job_id: str, value: float) -> JobScore:
    return JobScore(
        job_id=job_id,
        stage_b_score=value,
        explanation="QA synthetic explanation",
        scoring_model="qa-model",
        prompt_version="qa-prompt-v1",
        scored_at="2026-12-13T00:00:00Z",
        job_description_snapshot="QA snapshot",
    )


class ScoringRankingTests(unittest.TestCase):
    def test_weighted_score_uses_fixed_weights(self) -> None:
        self.assertEqual(
            weighted_score({
                "technical_skills": 92,
                "role_responsibilities": 88,
                "seniority_career": 85,
                "compensation": 80,
                "location_work_arrangement": 90,
                "industry_company": 84,
            }),
            87.35,
        )

    def test_ranking_is_deterministic(self) -> None:
        scores = [score("b", 88), score("a", 95), score("c", 88), score("d", 70)]
        ranked = rank_scores(scores)
        self.assertEqual([item.job_id for item in ranked], ["a", "b", "c", "d"])

    def test_ranking_min_score_and_limit(self) -> None:
        scores = [score("a", 95), score("b", 88), score("c", 84), score("d", 70)]
        self.assertEqual([item.job_id for item in rank_scores(scores, min_score=85)], ["a", "b"])
        self.assertEqual([item.job_id for item in rank_scores(scores, limit=2)], ["a", "b"])
        with self.assertRaises(ValueError):
            rank_scores(scores, limit=-1)

    def test_score_bands(self) -> None:
        self.assertEqual(score("x", 69.9).band, "reject")
        self.assertEqual(score("x", 70).band, "review")
        self.assertEqual(score("x", 84.9).band, "review")
        self.assertEqual(score("x", 85).band, "eligible")
        self.assertEqual(score("x", 92.9).band, "eligible")
        self.assertEqual(score("x", 93).band, "high_priority")


if __name__ == "__main__":
    unittest.main()
