from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re
import unittest

from job_agent.config import load_project_config
from job_agent.database import CandidateRepository, JobRepository, JobScoreRepository
from job_agent.evaluation.assessment import (
    ImmigrationFeasibility,
    ASSESSMENT_VERSION,
    ROLE_PRIORITY,
    JobAssessmentService,
    _role_priority,
    _STOPWORDS,
)
from job_agent.evaluation.ranking import rank_scores
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.models import EmploymentRecord, JobScore, Market, Skill, VerificationStatus
from tests.support import ROOT, seed_candidate, temporary_database


CASES = {
    "strong_tpm": {
        "title": "Technical Program Manager",
        "description": (
            "Own API integrations and cross-functional delivery. Manage stakeholders, "
            "requirements, milestones, and technical execution. Required: API integrations; "
            "stakeholder management. Preferred qualifications: experience with platform launches."
        ),
        "required": ("API integrations", "stakeholder management"),
    },
    "overlevel_tpm": {
        "title": "Technical Program Manager",
        "description": (
            "Lead API integrations, cross-functional delivery, stakeholders, and technical execution. "
            "Required: API integrations; 15 years of enterprise program leadership; "
            "managed 100-person organizations. Preferred qualifications: global portfolio ownership."
        ),
        "required": ("API integrations", "15 years of enterprise program leadership", "managed 100-person organizations"),
    },
    "product_manager": {
        "title": "Product Manager",
        "description": (
            "Lead product discovery, user research, roadmap ownership, prioritization, "
            "experimentation, and product launches. Required: product discovery; roadmap planning."
        ),
        "required": ("product discovery", "roadmap planning"),
    },
    "product_operations": {
        "title": "Product Operations Manager",
        "description": (
            "Improve business operations, process improvement, workflows, and operational efficiency. "
            "Required: process improvement; business operations."
        ),
        "required": ("process improvement", "business operations"),
    },
    "data_engineer": {
        "title": "Data Engineer",
        "description": (
            "Build data pipelines, ETL, data warehouses, Python, SQL, Airflow, and Spark. "
            "Required: Python; SQL; Airflow."
        ),
        "required": ("Python", "SQL", "Airflow"),
    },
    "unrelated": {
        "title": "Talent Coordinator",
        "description": "Coordinate teams and stakeholders across hiring projects and routine workflows.",
        "required": ("recruiting operations",),
    },
}


def synthetic_candidate():
    candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
    extra = (
        "API integrations", "Cross-functional delivery",
        "Requirements gathering", "Technical execution", "Process improvement",
        "Business operations", "Workflow design", "Operational efficiency",
        "User research", "Experimentation", "Roadmap ownership",
    )
    skills = candidate.skills + tuple(
        Skill(
            id=f"qa_skill_{index}", name=name, category="qa synthetic",
            verification_status=VerificationStatus.UNVERIFIED,
        )
        for index, name in enumerate(extra)
    )
    preferences = replace(
        candidate.preferences,
        target_titles=ROLE_PRIORITY,
        preferred_countries=(Market.SG, Market.HK, Market.US),
        seniority_targets=("mid", "senior", "staff"),
        salary_expectations=(),
    )
    employment = candidate.employment + (
        EmploymentRecord(
            id="qa_tpm_experience",
            employer="Synthetic Integration Co",
            title="Technical Program Manager",
            start_date="2020-01",
            end_date="2023-12",
            summary=(
                "Owned API delivery and systems integrations across engineering and product teams. "
                "Gathered requirements, managed stakeholders, coordinated QA, and delivered the production launch."
            ),
            verification_status=VerificationStatus.UNVERIFIED,
        ),
        EmploymentRecord(
            id="qa_data_engineering_experience",
            employer="Synthetic Data Co",
            title="Data Engineer",
            start_date="2019-01",
            end_date="2022-12",
            summary="Used Python, SQL, and Airflow to build data pipelines and analytics systems.",
            verification_status=VerificationStatus.UNVERIFIED,
        ),
    )
    return replace(candidate, skills=skills, employment=employment, preferences=preferences)


def make_jobs(base):
    return {
        key: replace(
            base,
            id=f"qa_{key}",
            title=case["title"],
            description=case["description"],
            required_qualifications=case["required"],
            source_job_id=f"qa-{key}",
            apply_url=f"https://qa.example/{key}",
            posting_url=f"https://qa.example/{key}",
            country_code=Market.SG,
            location_text="Singapore",
            salary_min=None,
            salary_max=None,
            salary_currency=None,
            salary_period=None,
            seniority="senior",
        )
        for key, case in CASES.items()
    }


class DeterministicFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.candidate = synthetic_candidate()
        cls.base_job = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")[0]
        cls.jobs = make_jobs(cls.base_job)
        cls.db_context = temporary_database()
        cls.db = cls.db_context.__enter__()
        for job in cls.jobs.values():
            JobRepository(cls.db).upsert(job)
        cls.service = JobAssessmentService(cls.db, cls.config, evaluator=None)
        cls.assessments = {
            key: cls.service._deterministic(cls.candidate, job)
            for key, job in cls.jobs.items()
        }

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db_context.__exit__(None, None, None)

    def test_priority_and_fit_produce_meaningful_ranking(self) -> None:
        scores = [
            JobScore(
                job_id=job.id,
                stage_b_score=round(
                    assessment.technical_score * self.config.settings.assessment.technical_weight
                    + assessment.career_score * self.config.settings.assessment.career_weight
                    + assessment.readiness_score * self.config.settings.assessment.readiness_weight,
                    2,
                ),
                subscores={
                    "career_fit": assessment.career_score,
                    "technical_fit": assessment.technical_score,
                    "readiness": assessment.readiness_score,
                },
                explanation=assessment.technical_explanation,
                scoring_model="deterministic",
                prompt_version=ASSESSMENT_VERSION,
                scored_at="2026-12-14T00:00:00Z",
                job_description_snapshot=job.description,
            )
            for key, job in self.jobs.items()
            for assessment in (self.assessments[key],)
        ]
        ranked_ids = [score.job_id for score in rank_scores(scores)]
        ranks = {job_id: index for index, job_id in enumerate(ranked_ids)}
        self.assertLess(ranks["qa_strong_tpm"], ranks["qa_overlevel_tpm"])
        self.assertLess(ranks["qa_product_operations"], ranks["qa_data_engineer"])
        self.assertLess(ranks["qa_data_engineer"], ranks["qa_unrelated"])
        self.assertGreater(
            self.assessments["product_manager"].career_score,
            self.assessments["data_engineer"].career_score,
        )
        self.assertGreater(
            self.assessments["data_engineer"].technical_score,
            self.assessments["product_manager"].technical_score,
        )

    def test_confirmed_role_priority_order_is_encoded(self) -> None:
        actual = [_role_priority(title)[1] for title in ROLE_PRIORITY]
        self.assertEqual(actual, list(ROLE_PRIORITY))
        self.assertEqual([_role_priority(title)[0] for title in ROLE_PRIORITY], list(range(7)))

    def test_assessment_persists_explanations_and_component_scores(self) -> None:
        job = self.jobs["strong_tpm"]
        seed_candidate(self.db, self.candidate)
        candidate_before = CandidateRepository(self.db).get(self.candidate.id)
        JobRepository(self.db).upsert(job)
        assessment = self.service.assess(self.candidate.id, job.id)
        self.assertEqual(CandidateRepository(self.db).get(self.candidate.id), candidate_before)
        score = JobScoreRepository(self.db).get(job.id, "deterministic", ASSESSMENT_VERSION)
        self.assertIsNotNone(score)
        self.assertEqual(assessment.evaluation_source, "deterministic")
        self.assertIn("technical_capability", score.subscores)
        self.assertIn("role_priority", score.subscores)
        self.assertEqual(score.subscores["required_qualification_coverage"], 100.0)
        self.assertIn("Career fit:", score.explanation)
        self.assertIn("Application readiness:", score.explanation)

    def test_no_saturation_and_explanations_are_specific(self) -> None:
        totals = [
            round(
                item.technical_score * self.config.settings.assessment.technical_weight
                + item.career_score * self.config.settings.assessment.career_weight
                + item.readiness_score * self.config.settings.assessment.readiness_weight,
                2,
            )
            for item in self.assessments.values()
        ]
        self.assertEqual(len(set(totals)), len(CASES))
        self.assertTrue(all(value < 100 for value in totals))
        self.assertIn("technical/API requirements", self.assessments["strong_tpm"].technical_explanation)
        self.assertIn("priority 1", self.assessments["strong_tpm"].career_explanation)
        self.assertIn("priority 2", self.assessments["product_manager"].career_explanation)
        overlevel = self.assessments["overlevel_tpm"]
        years = next(m for m in overlevel.requirement_analysis.matches if "15 years" in m.requirement.text)
        scope = next(m for m in overlevel.requirement_analysis.matches if "100-person" in m.requirement.text)
        self.assertEqual(years.status.value, "PARTIALLY_SUPPORTED")
        self.assertEqual(scope.status.value, "PARTIALLY_SUPPORTED")
        self.assertLess(overlevel.readiness_score, self.assessments["strong_tpm"].readiness_score)
        self.assertIn("preferred qualifications: 1 (1 supported", self.assessments["strong_tpm"].readiness_explanation)

    def test_preferred_requirements_are_separate_and_not_disqualifying(self) -> None:
        assessment = self.assessments["strong_tpm"]
        self.assertEqual(len(assessment.missing_qualifications), 0)
        self.assertGreater(assessment.readiness_score, 80)
        overlevel_required = [
            m for m in self.assessments["overlevel_tpm"].requirement_analysis.matches
            if m.requirement.importance == "required"
        ]
        self.assertEqual(len(overlevel_required), 3)
        self.assertEqual(sum(m.status.value == "PARTIALLY_SUPPORTED" for m in overlevel_required), 2)

    def test_unknown_salary_and_immigration_remain_unknown(self) -> None:
        unknown = self.assessments["strong_tpm"]
        self.assertNotIn("salary", unknown.readiness_explanation.lower())
        self.assertIn(unknown.immigration_status, {
            ImmigrationFeasibility.UNKNOWN,
            ImmigrationFeasibility.USER_REVIEW_REQUIRED,
        })

    def test_old_vs_new_synthetic_score_distributions(self) -> None:
        def old_score(job) -> float:
            corpus = " ".join(
                [item.name for item in self.candidate.skills]
                + [item.summary or "" for item in self.candidate.employment]
                + [item.description for item in self.candidate.achievements]
            ).lower()
            text = f"{job.title} {job.description} {' '.join(job.required_qualifications)}".lower()
            terms = {word for word in re.findall(r"[a-z0-9+#.]+", text) if len(word) > 2 and word not in _STOPWORDS}
            matched = [term for term in terms if term in corpus]
            return round(min(100.0, 35.0 + len(matched) / max(1, min(len(terms), 20)) * 65.0), 2)
        old = [
            round(
                old_score(self.jobs[key]) * self.config.settings.assessment.technical_weight
                + self.assessments[key].career_score * self.config.settings.assessment.career_weight
                + self.assessments[key].readiness_score * self.config.settings.assessment.readiness_weight,
                2,
            )
            for key in self.jobs
        ]
        new = [
            round(
                item.technical_score * self.config.settings.assessment.technical_weight
                + item.career_score * self.config.settings.assessment.career_weight
                + item.readiness_score * self.config.settings.assessment.readiness_weight,
                2,
            )
            for item in self.assessments.values()
        ]
        self.assertEqual(len(set(old)), len(CASES))
        self.assertEqual(len(set(new)), len(CASES))
        old_by_case = dict(zip(self.jobs, old))
        new_by_case = dict(zip(self.jobs, new))
        self.assertGreater(new_by_case["strong_tpm"], new_by_case["overlevel_tpm"])
        self.assertGreater(max(new) - min(new), 10)


if __name__ == "__main__":
    unittest.main()
