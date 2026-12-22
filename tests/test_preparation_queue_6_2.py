from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from job_agent.config import load_project_config
from job_agent.database import ApplicationRepository, CandidateRepository, DocumentRepository, JobRepository, JobScoreRepository
from job_agent.fixtures import load_jobs
from job_agent.models import ApplicationStatus, JobScore
from job_agent.queue import (
    PreparationError,
    PreparationFatalError,
    PreparationIdempotencyConflict,
    PreparationLimitReached,
    PreparationService,
    PreparationTaskRepository,
    PreparationWorker,
    TaskStatus,
    TaskType,
)
from tests.fakes import DeterministicEvaluator
from tests.support import (
    ROOT,
    all_markets_verified_candidate,
    make_application,
    seed_candidate,
    seed_submitted_application,
    temporary_database,
)


class PreparationQueue62Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-queue-")
        self.output = Path(self.tmp.name) / "generated"
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(ROOT)
        self.candidate = all_markets_verified_candidate()
        seed_candidate(self.db, self.candidate)
        self.job = replace(
            next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_cn_data_001"),
            ats_platform="greenhouse",
        )
        JobRepository(self.db).upsert(self.job)
        self.evaluator = DeterministicEvaluator(default_score=88.0)
        self.repo = PreparationTaskRepository(self.db)

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def service(self, *, evaluator=None) -> PreparationService:
        return PreparationService(
            self.db, self.config, evaluator=evaluator if evaluator is not None else self.evaluator,
            output_dir=str(self.output),
        )

    def app(self):
        application = make_application(job=self.job, candidate_id=self.candidate.id)
        ApplicationRepository(self.db).create(application)
        return application

    def test_task_creation_and_persistence(self) -> None:
        task = self.service().enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        loaded = self.repo.get(task.id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.status, TaskStatus.PENDING)
        self.assertEqual(loaded.task_type, TaskType.SCORE_JOB)
        self.assertEqual(loaded.attempts, 0)
        self.assertEqual(loaded.job_id, self.job.id)
        self.assertNotIn("description", loaded.payload)

    def test_duplicate_task_is_prevented(self) -> None:
        service = self.service()
        first = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        second = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        self.assertEqual(first.id, second.id)
        self.assertEqual(len(self.repo.list()), 1)

    def test_same_key_with_different_payload_conflicts(self) -> None:
        task = self.service().enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        with self.assertRaises(PreparationIdempotencyConflict):
            self.repo.enqueue(
                task_type=TaskType.SCORE_JOB,
                job_id=self.job.id,
                candidate_id=self.candidate.id,
                application_id=None,
                idempotency_key=task.idempotency_key,
                payload={"different": True},
                payload_hash="different-hash",
            )

    def test_successful_task_execution_persists_result(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        worker = PreparationWorker(service)
        self.assertTrue(worker.run_once())
        loaded = self.repo.get(task.id)
        self.assertEqual(loaded.status, TaskStatus.COMPLETED)
        self.assertEqual(loaded.result["status"], "assessed")
        assessment = loaded.result["assessment"]
        self.assertGreaterEqual(assessment["overall_score"], 0)
        self.assertLessEqual(assessment["overall_score"], 100)
        self.assertIsNotNone(JobScoreRepository(self.db).latest_for_job(self.job.id))

    def test_failure_moves_to_retry_wait(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id, max_attempts=3)
        original = service.dispatch
        service.dispatch = lambda _task: (_ for _ in ()).throw(RuntimeError("temporary"))
        try:
            PreparationWorker(service).run_once()
        finally:
            service.dispatch = original
        loaded = self.repo.get(task.id)
        self.assertEqual(loaded.status, TaskStatus.RETRY_WAIT)
        self.assertEqual(loaded.attempts, 1)
        self.assertTrue(loaded.error_summary)

    def test_retry_exhaustion_moves_to_failed(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id, max_attempts=1)
        service.dispatch = lambda _task: (_ for _ in ()).throw(RuntimeError("fatal"))
        PreparationWorker(service).run_once()
        self.assertEqual(self.repo.get(task.id).status, TaskStatus.FAILED)

    def test_worker_recovers_running_task_after_interruption(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        claimed = self.repo.claim_next()
        self.assertEqual(claimed.status, TaskStatus.RUNNING)
        self.assertEqual(self.repo.recover_running(), 1)
        self.assertEqual(self.repo.get(task.id).status, TaskStatus.PENDING)
        self.assertTrue(PreparationWorker(service).run_once())
        self.assertEqual(self.repo.get(task.id).status, TaskStatus.COMPLETED)

    def test_worker_stops_gracefully(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        worker = PreparationWorker(service, sleep=lambda _seconds: None)
        worker.stop()
        self.assertEqual(worker.run(), 0)
        self.assertEqual(self.repo.get(task.id).status, TaskStatus.PENDING)

    def test_concurrent_workers_claim_only_one_task(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = [future.result(timeout=20) for future in [executor.submit(PreparationWorker(service).run_once), executor.submit(PreparationWorker(service).run_once)]]
        self.assertEqual(results.count(True), 1)
        self.assertEqual(self.repo.get(task.id).status, TaskStatus.COMPLETED)

    def test_document_generation_task_uses_production_generator(self) -> None:
        application = self.app()
        service = self.service()
        task = service.enqueue(
            TaskType.GENERATE_DOCUMENTS,
            job_id=self.job.id,
            candidate_id=self.candidate.id,
            application_id=application.id,
        )
        self.assertTrue(PreparationWorker(service).run_once())
        loaded = self.repo.get(task.id)
        self.assertEqual(loaded.status, TaskStatus.COMPLETED)
        self.assertEqual(len(DocumentRepository(self.db).list_for_application(application.id)), 2)

    def test_package_preparation_uses_package_service(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.PREPARE_PACKAGE, job_id=self.job.id, candidate_id=self.candidate.id)
        self.assertTrue(PreparationWorker(service).run_once())
        loaded = self.repo.get(task.id)
        self.assertEqual(loaded.status, TaskStatus.COMPLETED)
        self.assertIn(loaded.result["package"]["status"], {"PREPARED", "NEEDS_INFORMATION"})
        self.assertIn("assessment", loaded.result["package"])
        self.assertIn("missing_information", loaded.result["package"])

    def test_monthly_limit_is_enforced_from_database(self) -> None:
        submitted_at = datetime.now(timezone.utc).replace(day=1, hour=12).isoformat()
        jobs = JobRepository(self.db)
        for index in range(300):
            item = replace(
                self.job,
                id=f"queue-limit-{index}",
                source="queue-limit",
                source_job_id=f"queue-limit-{index}",
                employer=f"Queue Employer {index}",
                apply_url=f"https://example.test/queue-limit/{index}",
            )
            jobs.upsert(item)
            seed_submitted_application(
                self.db, job=item, candidate_id=self.candidate.id, submitted_at=submitted_at
            )
        service = self.service()
        task = service.enqueue(TaskType.PREPARE_PACKAGE, job_id=self.job.id, candidate_id=self.candidate.id)
        PreparationWorker(service).run_once()
        loaded = self.repo.get(task.id)
        self.assertEqual(loaded.status, TaskStatus.FAILED)
        self.assertIn("maximum", loaded.error_summary.lower())

    def test_enqueue_validation_and_task_errors(self) -> None:
        service = self.service()
        with self.assertRaises(PreparationError):
            service.enqueue(TaskType.SCORE_JOB, job_id="missing-job", candidate_id=self.candidate.id)
        with self.assertRaises(PreparationError):
            service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id="missing-candidate")
        with self.assertRaises(PreparationError):
            service.enqueue(TaskType.GENERATE_DOCUMENTS, job_id=self.job.id, candidate_id=self.candidate.id)
        application = self.app()
        with self.assertRaises(PreparationError):
            service.enqueue(
                TaskType.GENERATE_DOCUMENTS, job_id=self.job.id,
                candidate_id=self.candidate.id, application_id="missing-app",
            )
        with self.assertRaises(PreparationError):
            self.repo.cancel("missing-task")
        pending = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        self.repo.claim_next()
        with self.assertRaises(PreparationError):
            self.repo.cancel(pending.id)
        unclaimed = service.enqueue(
            TaskType.GENERATE_DOCUMENTS, job_id=self.job.id,
            candidate_id=self.candidate.id, application_id=application.id,
        )
        with self.assertRaises(PreparationError):
            self.repo.complete(unclaimed.id, {})

    def test_retry_wait_can_be_promoted_and_cancelled(self) -> None:
        from datetime import datetime, timezone
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        self.repo.claim_next()
        self.repo.fail(task.id, "temporary")
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE preparation_tasks SET available_at = ? WHERE id = ?",
                (datetime.now(timezone.utc).isoformat(), task.id),
            )
        self.assertEqual(self.repo.promote_retries(), 1)
        self.repo.cancel(task.id)
        self.assertEqual(self.repo.get(task.id).status, TaskStatus.CANCELLED)

    def test_worker_run_processes_task_then_stops(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        worker = PreparationWorker(service, sleep=lambda _seconds: None)
        original = service.dispatch

        def dispatch(item):
            result = original(item)
            worker.stop()
            return result

        service.dispatch = dispatch
        self.assertEqual(worker.run(), 1)
        self.assertEqual(self.repo.get(task.id).status, TaskStatus.COMPLETED)

    def test_package_preparation_handles_missing_job(self) -> None:
        service = self.service()
        task = service.enqueue(TaskType.PREPARE_PACKAGE, job_id=self.job.id, candidate_id=self.candidate.id)
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM jobs WHERE id = ?", (self.job.id,))
        PreparationWorker(service).run_once()
        self.assertEqual(self.repo.get(task.id).status, TaskStatus.FAILED)

    def test_document_task_reuses_existing_valid_documents(self) -> None:
        application = self.app()
        service = self.service()
        first = service.enqueue(
            TaskType.GENERATE_DOCUMENTS, job_id=self.job.id,
            candidate_id=self.candidate.id, application_id=application.id,
        )
        PreparationWorker(service).run_once()
        # Create a second task with a different idempotency key for the same
        # application; existing valid documents should be reused.
        task = service.repository.enqueue(
            task_type=TaskType.GENERATE_DOCUMENTS,
            job_id=self.job.id,
            candidate_id=self.candidate.id,
            application_id=application.id,
            idempotency_key="queue-reuse-docs",
            payload={"task_type": "generate_documents"},
            payload_hash="queue-reuse-hash",
        )
        PreparationWorker(service).run_once()
        loaded = self.repo.get(task.id)
        self.assertEqual(loaded.status, TaskStatus.COMPLETED)
        self.assertTrue(all(item.get("reused") for item in loaded.result["documents"]))

    def test_score_task_assesses_closed_job(self) -> None:
        closed = replace(
            self.job, id="queue-closed-job", source_job_id="queue-closed",
            apply_url="https://example.test/queue-closed", is_open=False,
        )
        JobRepository(self.db).upsert(closed)
        service = self.service()
        task = service.enqueue(TaskType.SCORE_JOB, job_id=closed.id, candidate_id=self.candidate.id)
        PreparationWorker(service).run_once()
        loaded = self.repo.get(task.id)
        self.assertEqual(loaded.status, TaskStatus.COMPLETED)
        self.assertEqual(loaded.result["status"], "assessed")
        self.assertLessEqual(loaded.result["assessment"]["overall_score"], 100)

    def test_no_submission_task_type_exists(self) -> None:
        self.assertNotIn("submit", {item.value for item in TaskType})
        with self.assertRaises(ValueError):
            self.service().enqueue("submit", job_id=self.job.id, candidate_id=self.candidate.id)

    def test_missing_evaluator_uses_deterministic_assessment(self) -> None:
        service = PreparationService(
            self.db, self.config, evaluator=None, output_dir=str(self.output)
        )
        task = service.enqueue(TaskType.SCORE_JOB, job_id=self.job.id, candidate_id=self.candidate.id)
        PreparationWorker(service).run_once()
        loaded = self.repo.get(task.id)
        self.assertEqual(loaded.status, TaskStatus.COMPLETED)
        self.assertEqual(loaded.result["assessment"]["evaluation_source"], "deterministic")


if __name__ == "__main__":
    unittest.main()
