from __future__ import annotations

from tests.support import seed_candidate

from dataclasses import replace
from datetime import datetime, timezone
import sqlite3
import unittest

from job_agent.config import load_project_config
from job_agent.database import ApplicationAnswerRepository, ApplicationRepository, CandidateRepository, DocumentRepository, JobRepository
from job_agent.fixtures import load_jobs
from job_agent.models import (
    ApplicationStatus,
    CheckStatus,
    DocumentType,
    EligibilityCheck,
    EligibilityResult,
    JobScore,
    SubmissionContext,
)
from job_agent.policies import SubmissionPolicyEngine
from tests.support import (
    ROOT,
    all_markets_verified_candidate,
    make_application,
    make_answer,
    make_document,
    seed_submitted_application,
    temporary_database,
)


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class ApplicationLimitsQATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_project_config(ROOT)
        cls.candidate = all_markets_verified_candidate()
        cls.jobs = [
            job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json")
            if job.id in {"job_sg_data_001", "job_us_tpm_001", "job_ca_tpgm_001"}
        ]

    def setUp(self) -> None:
        self.db = temporary_database()
        self._db = self.db.__enter__()
        seed_candidate(self._db, self.candidate)
        job_repo = JobRepository(self._db)
        for job in self.jobs:
            job_repo.upsert(job)
        self.app_repo = ApplicationRepository(self._db)
        self.doc_repo = DocumentRepository(self._db)
        self.answer_repo = ApplicationAnswerRepository(self._db)

    def tearDown(self) -> None:
        self.db.__exit__(None, None, None)

    def test_database_counters_feed_policy(self) -> None:
        job = self.jobs[0]
        for index, employer_job in enumerate(self.jobs):
            seed_submitted_application(
                self._db,
                job=employer_job,
                candidate_id=self.candidate.id,
                submitted_at=f"2026-12-{10 + index:02d}T10:00:00Z",
            )

        monthly = self.app_repo.count_submitted_between("2026-12-01T00:00:00Z", "2027-01-01T00:00:00Z")
        extra_job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_nl_data_001")
        JobRepository(self._db).upsert(extra_job)
        employer = self.app_repo.count_submitted_for_employer_since(extra_job.employer, "2026-12-01T00:00:00Z")
        last = self.app_repo.last_submitted_at_for_employer(extra_job.employer)
        self.assertEqual(monthly, 3)
        self.assertEqual(employer, 0)
        self.assertIsNone(last)

        application = make_application(job=extra_job, candidate_id=self.candidate.id)
        self.app_repo.create(application)
        document = make_document(
            candidate_id=self.candidate.id,
            application_id=application.id,
            job_id=extra_job.id,
            document_type=DocumentType.RESUME,
        )
        answer = make_answer(
            application_id=application.id,
            question_key="qa",
            question_text="QA question",
            answer_text="QA answer",
        )
        self.doc_repo.create(document)
        self.answer_repo.create(answer)
        score = JobScore(
            job_id=extra_job.id,
            stage_b_score=95,
            explanation="QA",
            scoring_model="qa",
            prompt_version="qa",
            scored_at="2026-12-13T00:00:00Z",
            job_description_snapshot=extra_job.description,
        )
        eligibility = EligibilityResult((EligibilityCheck("qa", CheckStatus.PASS, "qa"),))
        context = SubmissionContext(
            application=application,
            job=extra_job,
            job_score=score,
            eligibility=eligibility,
            candidate=self.candidate,
            documents=(document,),
            answers=(answer,),
            candidate_profile_complete=True,
            candidate_information_verified=True,
            duplicate_exists=False,
            monthly_submissions=monthly,
            daily_submissions=3,
            employer_submissions_today=employer,
            last_employer_submission_at=None,
            now=NOW,
            explicit_authorization=True,
        )
        decision = SubmissionPolicyEngine(self.config.submission_policy).evaluate(context)
        self.assertTrue(decision.eligible)
        self.assertTrue(decision.requires_human_approval)

    def test_duplicate_application_is_blocked_by_unique_constraint(self) -> None:
        job = self.jobs[0]
        seed_submitted_application(
            self._db,
            job=job,
            candidate_id=self.candidate.id,
            submitted_at="2026-12-13T01:00:00Z",
        )
        self.assertTrue(self.app_repo.has_duplicate(job.id, self.candidate.id))
        second = make_application(job=job, candidate_id=self.candidate.id)
        with self.assertRaises(sqlite3.IntegrityError):
            self.app_repo.create(second)

    def test_limit_values_cannot_be_negative(self) -> None:
        job = self.jobs[0]
        application = make_application(job=job, candidate_id=self.candidate.id)
        score = JobScore(
            job_id=job.id,
            stage_b_score=95,
            explanation="QA",
            scoring_model="qa",
            prompt_version="qa",
            scored_at="2026-12-13T00:00:00Z",
            job_description_snapshot=job.description,
        )
        eligibility = EligibilityResult((EligibilityCheck("qa", CheckStatus.PASS, "qa"),))
        context = SubmissionContext(
            application=application,
            job=job,
            job_score=score,
            eligibility=eligibility,
            candidate=self.candidate,
            documents=(),
            answers=(),
            candidate_profile_complete=True,
            candidate_information_verified=True,
            duplicate_exists=False,
            monthly_submissions=-1,
            daily_submissions=0,
            employer_submissions_today=0,
            now=NOW,
            explicit_authorization=True,
        )
        decision = SubmissionPolicyEngine(self.config.submission_policy).evaluate(context)
        self.assertFalse(decision.eligible)


if __name__ == "__main__":
    unittest.main()
