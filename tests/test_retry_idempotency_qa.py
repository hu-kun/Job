from __future__ import annotations

from tests.support import seed_candidate

from dataclasses import replace
from datetime import datetime, timezone
import sqlite3
import unittest

from job_agent.applications import InvalidTransition, can_transition
from job_agent.config import load_project_config
from job_agent.database import (
    ApplicationRepository,
    AuditRepository,
    CandidateRepository,
    JobRepository,
    SubmissionPermissionRepository,
    WorkflowEventRepository,
)
from job_agent.fixtures import load_jobs
from job_agent.models import (
    ApplicationStatus,
    AuditRecord,
    PolicyDecision,
    SubmissionMode,
    SubmissionPermissionRecord,
    WorkflowEvent,
    new_id,
    utc_now,
)
from tests.support import ROOT, all_markets_verified_candidate, make_application, seed_submitted_application, temporary_database


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


class RetryIdempotencyQATests(unittest.TestCase):
    def setUp(self) -> None:
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.candidate = all_markets_verified_candidate()
        seed_candidate(self.db, self.candidate)
        self.job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_sg_data_001")
        JobRepository(self.db).upsert(self.job)
        self.app_id = seed_submitted_application(
            self.db,
            job=self.job,
            candidate_id=self.candidate.id,
            submitted_at="2026-12-13T10:00:00Z",
        )
        self.app = ApplicationRepository(self.db).get(self.app_id)
        assert self.app is not None

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)

    def test_workflow_event_idempotency_key_prevents_duplicate_retry_events(self) -> None:
        repo = WorkflowEventRepository(self.db)
        event = WorkflowEvent(
            id=new_id("event"),
            application_id=self.app.id,
            job_id=self.job.id,
            event_type="submit_attempt",
            idempotency_key="qa-submit-attempt-1",
        )
        first = repo.append(event)
        second = repo.append(event)
        self.assertEqual(first.id, second.id)
        with self.db.connect() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM workflow_events WHERE idempotency_key = ?", ("qa-submit-attempt-1",)).fetchone()[0],
                1,
            )

    def test_submission_permission_is_upserted_per_policy_version(self) -> None:
        repo = SubmissionPermissionRepository(self.db)
        permission = SubmissionPermissionRecord(
            id=new_id("permission"),
            application_id=self.app.id,
            policy_version="1",
            decision=PolicyDecision.REVIEW_REQUIRED,
            mode=SubmissionMode.SUPERVISED,
            reasons=("human approval required",),
            conditions={"score": 95},
        )
        repo.record(permission)
        updated = replace(permission, decision=PolicyDecision.ALLOWED, reasons=("human approved",))
        repo.record(updated)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT decision, reasons_json FROM submission_permissions WHERE application_id = ?",
                (self.app.id,),
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["decision"], "allowed")

    def test_duplicate_application_cannot_be_recreated_on_retry(self) -> None:
        repo = ApplicationRepository(self.db)
        retry = make_application(job=self.job, candidate_id=self.candidate.id)
        with self.assertRaises(sqlite3.IntegrityError):
            repo.create(retry)
        self.assertTrue(repo.has_duplicate(self.job.id, self.candidate.id))

    def test_audit_hash_chain_and_append_only_behavior(self) -> None:
        repo = AuditRepository(self.db)
        first = repo.append(
            AuditRecord(
                id=new_id("audit"),
                application_id=self.app.id,
                job_id=self.job.id,
                event_type="submitted",
                actor="human",
                candidate_profile_version=self.candidate.version,
                document_versions={"resume": 1},
                answers={"qa": "answer"},
                policy_decision={"decision": "allowed"},
                timestamp=utc_now(),
                previous_hash=None,
                record_hash="",
            )
        )
        second = repo.append(
            AuditRecord(
                id=new_id("audit"),
                application_id=self.app.id,
                job_id=self.job.id,
                event_type="confirmation",
                actor="system",
                candidate_profile_version=self.candidate.version,
                document_versions={"resume": 1},
                answers={"qa": "answer"},
                policy_decision={"decision": "allowed"},
                timestamp=utc_now(),
                previous_hash=None,
                record_hash="",
            )
        )
        self.assertEqual(second.previous_hash, first.record_hash)
        self.assertTrue(repo.verify_chain())
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute("UPDATE audit_logs SET actor = 'tampered' WHERE id = ?", (first.id,))

    def test_submitted_application_cannot_transition_back_to_applying(self) -> None:
        self.assertFalse(can_transition(ApplicationStatus.SUBMITTED, ApplicationStatus.APPLYING))
        self.assertFalse(can_transition(ApplicationStatus.SUBMITTED, ApplicationStatus.READY))
        with self.assertRaises(InvalidTransition):
            ApplicationRepository(self.db).update_status(self.app.id, ApplicationStatus.APPLYING)

    def test_audit_chain_detects_tampering_when_trigger_is_disabled(self) -> None:
        repo = AuditRepository(self.db)
        repo.append(
            AuditRecord(
                id=new_id("audit"),
                application_id=self.app.id,
                job_id=self.job.id,
                event_type="synthetic",
                actor="qa",
                candidate_profile_version=self.candidate.version,
                document_versions={},
                answers={},
                policy_decision={},
                timestamp=utc_now(),
                previous_hash=None,
                record_hash="",
            )
        )
        self.assertTrue(repo.verify_chain())
        with self.db.transaction() as conn:
            conn.execute("DROP TRIGGER audit_logs_no_update")
            conn.execute("UPDATE audit_logs SET actor = 'tampered'")
        self.assertFalse(repo.verify_chain())


if __name__ == "__main__":
    unittest.main()
