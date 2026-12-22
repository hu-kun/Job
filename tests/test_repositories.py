from __future__ import annotations

from tests.support import seed_candidate

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from job_agent.database import (
    ApplicationAnswerRepository,
    ApplicationRepository,
    AuditRepository,
    CandidateRepository,
    Database,
    DocumentRepository,
    EmailRepository,
    EmployerAccountRepository,
    JobRepository,
    JobScoreRepository,
    SubmissionPermissionRepository,
    WorkflowEventRepository,
)
from job_agent.fixtures import load_candidate, load_job_scores, load_jobs
from job_agent.models import (
    AnswerCategory,
    ApplicationAnswerRecord,
    ApplicationRecord,
    ApplicationStatus,
    AuditRecord,
    DocumentFormat,
    DocumentRecord,
    DocumentType,
    DocumentValidationStatus,
    EmailRecord,
    EmployerAccountRecord,
    PolicyDecision,
    SubmissionMode,
    SubmissionPermissionRecord,
    WorkflowEvent,
    new_id,
    utc_now,
)
from tests.support import seed_submitted_application


ROOT = Path(__file__).resolve().parents[1]


class RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-repositories-")
        self.db = Database(Path(self.tmp.name) / "test.sqlite3")
        self.db.initialize()
        self.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        self.jobs = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")
        self.scores = load_job_scores(ROOT / "data/jobs/synthetic_job_scores.json")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_candidate_round_trip(self) -> None:
        repo = CandidateRepository(self.db)
        seed_candidate(self.db, self.candidate)
        loaded = repo.get(self.candidate.id)
        assert loaded is not None
        self.assertEqual(loaded.identity.full_name, "Alex Chen")
        self.assertEqual(len(loaded.education), 2)
        self.assertEqual(len(loaded.employment), 3)
        self.assertEqual(len(loaded.achievements), 4)
        self.assertEqual(len(loaded.skills), 12)
        self.assertEqual(len(loaded.immigration_profiles), 5)
        self.assertEqual(len(loaded.resumes), 1)
        self.assertEqual(len(loaded.cover_letter_templates), 1)
        self.assertEqual(len(loaded.verified_answers), 6)
        self.assertIsNotNone(loaded.salary_expectation_for(self.candidate.preferences.preferred_countries[0]))

    def test_candidate_child_counts(self) -> None:
        seed_candidate(self.db, self.candidate)
        with self.db.connect() as conn:
            for table, expected in (
                ("education", 2),
                ("employment_history", 3),
                ("achievements", 4),
                ("candidate_skills", 12),
                ("research_experience", 1),
                ("immigration_profiles", 5),
                ("resumes", 1),
                ("cover_letter_templates", 1),
                ("verified_application_answers", 6),
            ):
                value = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                self.assertEqual(value, expected, table)

    def test_job_upsert_keeps_ambiguous_source_records(self) -> None:
        repo = JobRepository(self.db)
        original = next(job for job in self.jobs if job.id == "job_sg_data_001")
        duplicate = next(job for job in self.jobs if job.id == "job_sg_data_dup_001")
        first_id = repo.upsert(original)
        second_id = repo.upsert(duplicate)
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(repo.count(), 2)
        self.assertEqual(original.identity_key, duplicate.identity_key)

    def test_job_upsert_merges_same_application_url(self) -> None:
        repo = JobRepository(self.db)
        original = next(job for job in self.jobs if job.id == "job_sg_data_001")
        same_url = replace(
            original,
            id="job_same_url",
            source="lever",
            source_job_id="same-url-1",
            apply_url=original.apply_url,
        )
        first_id = repo.upsert(original)
        second_id = repo.upsert(same_url)
        self.assertEqual(first_id, second_id)
        self.assertEqual(repo.count(), 1)

    def test_all_jobs_upsert(self) -> None:
        repo = JobRepository(self.db)
        for job in self.jobs:
            repo.upsert(job)
        self.assertEqual(repo.count(), 12)  # distinct source records; identity ambiguity is a review flag
        open_jobs = repo.list_open()
        self.assertTrue(any(job.id == "job_sg_data_001" for job in open_jobs))
        self.assertFalse(any(job.id == "job_sg_data_closed_001" for job in open_jobs))

    def test_job_score_round_trip(self) -> None:
        job_repo = JobRepository(self.db)
        job = next(job for job in self.jobs if job.id == "job_sg_data_001")
        job_repo.upsert(job)
        score = next(item for item in self.scores if item.job_id == job.id)
        repo = JobScoreRepository(self.db)
        repo.create(score)
        loaded = repo.latest_for_job(job.id)
        assert loaded is not None
        self.assertEqual(loaded.stage_b_score, 91)
        self.assertEqual(loaded.prompt_version, score.prompt_version)

    def test_application_duplicate_and_counters(self) -> None:
        job_repo = JobRepository(self.db)
        job = next(job for job in self.jobs if job.id == "job_sg_data_001")
        job_repo.upsert(job)
        seed_candidate(self.db, self.candidate)
        repo = ApplicationRepository(self.db)
        seed_submitted_application(
            self.db,
            job=job,
            candidate_id=self.candidate.id,
            submitted_at="2026-12-13T01:00:00Z",
        )
        self.assertTrue(repo.has_duplicate(job.id, self.candidate.id))
        self.assertEqual(repo.count_submitted_between("2026-12-01T00:00:00Z", "2027-01-01T00:00:00Z"), 1)
        self.assertEqual(repo.count_submitted_for_employer_since(job.employer, "2026-12-01T00:00:00Z"), 1)
        self.assertEqual(repo.last_submitted_at_for_employer(job.employer), "2026-12-13T01:00:00Z")

    def test_documents_and_answers(self) -> None:
        job_repo = JobRepository(self.db)
        job = next(job for job in self.jobs if job.id == "job_sg_data_001")
        job_repo.upsert(job)
        seed_candidate(self.db, self.candidate)
        app_repo = ApplicationRepository(self.db)
        application = ApplicationRecord(
            id=new_id("app"),
            job_id=job.id,
            candidate_id=self.candidate.id,
            status=ApplicationStatus.READY,
            application_url=job.apply_url,
            ats_platform=job.ats_platform,
        )
        app_repo.create(application)

        doc_repo = DocumentRepository(self.db)
        document = DocumentRecord(
            id=new_id("doc"),
            application_id=application.id,
            job_id=job.id,
            candidate_id=self.candidate.id,
            document_type=DocumentType.RESUME,
            version=1,
            file_path="data/generated/resume.md",
            file_format=DocumentFormat.MD,
            content_hash="hash",
            validation_status=DocumentValidationStatus.PASSED,
            validation_report={
                "validated": True,
                "passed": True,
                "claims_checked": 1,
                "validator_version": "qa-test",
                "evidence_ids": ["qa-evidence"],
            },
        )
        doc_repo.create(document)
        docs = doc_repo.list_for_application(application.id)
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0].validation_status, DocumentValidationStatus.PASSED)

        answer_repo = ApplicationAnswerRepository(self.db)
        answer = ApplicationAnswerRecord(
            id=new_id("answer"),
            application_id=application.id,
            question_key="why-us",
            question_text="Why us?",
            answer_text="Synthetic verified answer.",
            source="verified_candidate_record",
            verified=True,
            policy_category=AnswerCategory.OTHER,
        )
        answer_repo.create(answer)
        self.assertEqual(len(answer_repo.list_for_application(application.id)), 1)

    def test_audit_hash_chain(self) -> None:
        job_repo = JobRepository(self.db)
        job = next(job for job in self.jobs if job.id == "job_sg_data_001")
        job_repo.upsert(job)
        seed_candidate(self.db, self.candidate)
        app_repo = ApplicationRepository(self.db)
        application = ApplicationRecord(
            id=new_id("app"),
            job_id=job.id,
            candidate_id=self.candidate.id,
            status=ApplicationStatus.READY,
            application_url=job.apply_url,
            ats_platform=job.ats_platform,
        )
        app_repo.create(application)
        audit = AuditRepository(self.db)
        first = audit.append(
            AuditRecord(
                id=new_id("audit"),
                application_id=application.id,
                job_id=job.id,
                event_type="submitted",
                actor="human",
                candidate_profile_version=self.candidate.version,
                document_versions={"resume": 1},
                answers={},
                policy_decision={"decision": "allowed"},
                timestamp=utc_now(),
                previous_hash=None,
                record_hash="",
            )
        )
        second = audit.append(
            AuditRecord(
                id=new_id("audit"),
                application_id=application.id,
                job_id=job.id,
                event_type="confirmed",
                actor="system",
                candidate_profile_version=self.candidate.version,
                document_versions={"resume": 1},
                answers={},
                policy_decision={"decision": "allowed"},
                timestamp=utc_now(),
                previous_hash=None,
                record_hash="",
            )
        )
        self.assertIsNone(first.previous_hash)
        self.assertEqual(second.previous_hash, first.record_hash)
        self.assertNotEqual(first.record_hash, second.record_hash)
        self.assertEqual(len(audit.list_for_application(application.id)), 2)

    def test_permission_workflow_and_email(self) -> None:
        job_repo = JobRepository(self.db)
        job = next(job for job in self.jobs if job.id == "job_sg_data_001")
        job_repo.upsert(job)
        seed_candidate(self.db, self.candidate)
        application = ApplicationRecord(
            id=new_id("app"),
            job_id=job.id,
            candidate_id=self.candidate.id,
            status=ApplicationStatus.READY,
            application_url=job.apply_url,
            ats_platform=job.ats_platform,
        )
        ApplicationRepository(self.db).create(application)

        permission = SubmissionPermissionRecord(
            id=new_id("permission"),
            application_id=application.id,
            policy_version="1",
            decision=PolicyDecision.REVIEW_REQUIRED,
            mode=SubmissionMode.SUPERVISED,
            reasons=("explicit authorization missing",),
            conditions={"score": 91},
        )
        SubmissionPermissionRepository(self.db).record(permission)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT decision, mode FROM submission_permissions WHERE application_id = ?",
                (application.id,),
            ).fetchone()
        self.assertEqual(row["decision"], "review_required")
        self.assertEqual(row["mode"], "supervised")

        events = WorkflowEventRepository(self.db)
        event = WorkflowEvent(
            id=new_id("event"),
            application_id=application.id,
            job_id=job.id,
            event_type="ready",
            from_state=ApplicationStatus.TAILORED,
            to_state=ApplicationStatus.READY,
            idempotency_key="ready-1",
        )
        first = events.append(event)
        second = events.append(event)
        self.assertEqual(first.id, second.id)

        employer = EmployerAccountRecord(
            id=new_id("employer"),
            employer_name="Synthetic Data Co",
            employer_domain="synthetic-data.example.test",
            ats_platform="greenhouse",
            registration_status="existing",
            account_email="alex.chen@example.test",
            verification_status="verified",
            login_status="logged_in",
            existing_account_detected=True,
            credential_reference="macos-keychain:job-agent-synthetic",
        )
        account_repo = EmployerAccountRepository(self.db)
        account_repo.create(employer)
        loaded = account_repo.get(employer.id)
        assert loaded is not None
        self.assertEqual(loaded.credential_reference, "macos-keychain:job-agent-synthetic")
        with self.db.connect() as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(employer_accounts)")}
        self.assertNotIn("password", columns)

        email = EmailRecord(
            id=new_id("email"),
            gmail_message_id="synthetic-message-1",
            from_address="no-reply@synthetic-data.example.test",
            subject="Application received",
            received_at="2026-12-13T02:00:00Z",
            snippet="Synthetic confirmation.",
            category="confirmation",
        )
        EmailRepository(self.db).create(email)
        with self.db.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM emails").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
