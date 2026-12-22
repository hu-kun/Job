from __future__ import annotations

from tests.support import seed_candidate

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from job_agent.applications import SubmissionOutcome, status_for_submission_outcome
from job_agent.config import load_project_config
from job_agent.database import (
    ApplicationAnswerRepository,
    ApplicationRepository,
    CandidateRepository,
    DocumentRepository,
    JobRepository,
    JobScoreRepository,
)
from job_agent.discovery import JobDeduplicator
from job_agent.eligibility import EligibilityEngine
from job_agent.evaluation import JobEvaluationService, rank_scores
from job_agent.models import (
    AnswerCategory,
    ApplicationStatus,
    DocumentType,
    Market,
    SubmissionContext,
)
from job_agent.policies import SubmissionPolicyEngine
from tests.fakes import DeterministicEvaluator, RawDiscoverySource, SyntheticDocumentGenerator
from tests.support import (
    all_markets_verified_candidate,
    known_rules,
    make_answer,
    make_application,
    qa_raw_jobs,
    temporary_database,
)


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class EndToEndSimulationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-qa-e2e-")
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(Path(__file__).resolve().parents[1])
        self.candidate = all_markets_verified_candidate()
        seed_candidate(self.db, self.candidate)

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_full_synthetic_pipeline(self) -> None:
        # 1-2. Discovery and normalization.
        discovered = RawDiscoverySource(
            "qa_raw",
            qa_raw_jobs(),
            self.config.markets,
        ).discover()
        self.assertEqual(len(discovered), 17)
        self.assertEqual(
            {job.country_code for job in discovered},
            {Market.CN, Market.SG, Market.US, Market.CA, Market.NL},
        )
        self.assertEqual(
            {job.title for job in discovered},
            {"Data Engineer", "Technical Product Manager", "Technical Program Manager"},
        )

        # 3. Duplicate detection.
        dedupe = JobDeduplicator().deduplicate(discovered)
        self.assertEqual(len(dedupe.jobs), 17)
        self.assertEqual(len(dedupe.groups), 0)
        self.assertEqual(len(dedupe.ambiguous_groups), 2)
        ambiguous_ids = {
            candidate
            for group in dedupe.ambiguous_groups
            for candidate in group.candidate_ids
        }
        self.assertIn("qa_sg_data_dup", ambiguous_ids)
        self.assertIn("qa_us_tpm_dup", ambiguous_ids)

        # Persist unique jobs.
        job_repo = JobRepository(self.db)
        for job in dedupe.jobs:
            job_repo.upsert(job)
        self.assertEqual(job_repo.count(), 17)

        # 4-5. Eligibility and scoring.
        score_map = {}
        for job in dedupe.jobs:
            if job.title == "Data Engineer":
                score_map[job.id] = 92
            elif job.title == "Technical Product Manager":
                score_map[job.id] = 90
            else:
                score_map[job.id] = 87
        evaluator = DeterministicEvaluator(score_map)
        service = JobEvaluationService(
            EligibilityEngine(),
            evaluator,
            JobScoreRepository(self.db),
        )
        outcomes = []
        for job in dedupe.jobs:
            outcome = service.evaluate(job, self.candidate, known_rules(job.country_code))
            outcomes.append(outcome)

        self.assertTrue(any(outcome.skipped_reason == "hard_eligibility_failed" for outcome in outcomes))
        self.assertTrue(any(outcome.eligibility.review_required for outcome in outcomes))
        self.assertTrue(any(outcome.stage_a_passed and outcome.score is not None for outcome in outcomes))
        self.assertEqual(len(evaluator.calls), sum(1 for outcome in outcomes if outcome.score is not None))

        # 6. Ranking and suitable-job selection.
        all_scores = [outcome.score for outcome in outcomes if outcome.score is not None]
        ranked = rank_scores(all_scores, min_score=85, limit=5)
        self.assertEqual(len(ranked), 5)
        self.assertEqual(list(ranked), sorted(ranked, key=lambda score: (-score.stage_b_score, score.job_id)))
        selected = [
            outcome for outcome in outcomes
            if outcome.stage_a_passed
            and outcome.score is not None
            and outcome.score.stage_b_score >= 85
            and outcome.job.ats_platform in set(self.config.submission_policy.permitted_ats)
            and outcome.job.id not in ambiguous_ids
        ][:3]
        self.assertTrue(selected)

        # 7-9. Documents, answers, application records, and policy.
        generator = SyntheticDocumentGenerator()
        doc_repo = DocumentRepository(self.db)
        answer_repo = ApplicationAnswerRepository(self.db)
        app_repo = ApplicationRepository(self.db)
        policy = SubmissionPolicyEngine(self.config.submission_policy)
        created_applications = []
        for outcome in selected:
            job = outcome.job
            application = make_application(job=job, candidate_id=self.candidate.id, status=ApplicationStatus.READY)
            app_repo.create(application)
            resume = generator.generate_resume(self.candidate, job, Path(self.tmp.name))
            cover = generator.generate_cover_letter(self.candidate, job, Path(self.tmp.name))
            for document in (resume, cover):
                document = replace(document, application_id=application.id)
                doc_repo.create(document)
            answers = tuple(
                make_answer(
                    application_id=application.id,
                    question_key=answer.question_key,
                    question_text=answer.question_text,
                    answer_text=answer.answer_text or "",
                    category=answer.category,
                )
                for answer in self.candidate.verified_answers
                if answer.verified and not answer.review_required and answer.answer_text
            )
            for answer in answers:
                answer_repo.create(answer)
            context = SubmissionContext(
                application=application,
                job=job,
                job_score=outcome.score,
                eligibility=outcome.eligibility,
                candidate=self.candidate,
                documents=doc_repo.list_for_application(application.id),
                answers=answer_repo.list_for_application(application.id),
                candidate_profile_complete=True,
                candidate_information_verified=True,
                duplicate_exists=False,
                monthly_submissions=0,
                daily_submissions=0,
                employer_submissions_today=0,
                now=NOW,
                explicit_authorization=True,
            )
            decision = policy.evaluate(context)
            self.assertTrue(decision.eligible, decision.reasons)
            self.assertFalse(decision.auto_submit_allowed)
            self.assertTrue(decision.requires_human_approval)
            created_applications.append((application, decision))

        self.assertEqual(len(created_applications), 3)

        # 10. Status tracking: stop at human review; never simulate a real submission.
        application, _ = created_applications[0]
        app_repo.update_status(application.id, ApplicationStatus.APPLYING, "qa_simulated_fill")
        app_repo.update_status(application.id, ApplicationStatus.REVIEW_REQUIRED, "qa_human_approval_pending")
        stored = app_repo.get(application.id)
        assert stored is not None
        self.assertEqual(stored.status, ApplicationStatus.REVIEW_REQUIRED)
        with self.db.connect() as conn:
            statuses = [row[0] for row in conn.execute("SELECT status FROM applications").fetchall()]
            event_count = conn.execute("SELECT count(*) FROM workflow_events").fetchone()[0]
            documents = conn.execute("SELECT count(*) FROM documents").fetchone()[0]
            answers = conn.execute("SELECT count(*) FROM application_answers").fetchone()[0]
        self.assertNotIn("submitted", statuses)
        self.assertGreaterEqual(event_count, 2)
        self.assertGreater(documents, 0)
        self.assertGreater(answers, 0)

    def test_unverified_answer_blocks_application(self) -> None:
        job = next(
            job for job in RawDiscoverySource("qa_raw", qa_raw_jobs(), self.config.markets).discover()
            if job.id == "qa_sg_data"
        )
        application = make_application(job=job, candidate_id=self.candidate.id)
        document = SyntheticDocumentGenerator().generate_resume(self.candidate, job, Path(self.tmp.name))
        document = replace(document, application_id=application.id)
        answer = make_answer(
            application_id=application.id,
            question_key="criminal_history",
            question_text="Have you ever been convicted?",
            answer_text=None,
            category=AnswerCategory.CRIMINAL_HISTORY,
            verified=False,
            review_required=True,
        )
        from job_agent.models import CheckStatus, EligibilityCheck, EligibilityResult, JobScore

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
            documents=(document,),
            answers=(answer,),
            candidate_profile_complete=True,
            candidate_information_verified=True,
            duplicate_exists=False,
            monthly_submissions=0,
            daily_submissions=0,
            employer_submissions_today=0,
            now=NOW,
            explicit_authorization=True,
        )
        decision = SubmissionPolicyEngine(self.config.submission_policy).evaluate(context)
        self.assertFalse(decision.eligible)
        self.assertFalse(decision.auto_submit_allowed)
        self.assertIn("criminal_history", decision.required_reviews)


if __name__ == "__main__":
    unittest.main()
