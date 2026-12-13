"""Shared QA test support: temporary databases, fixtures, and deterministic data."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from job_agent.config import load_project_config
from job_agent.database import Database
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.models import (
    AnswerCategory,
    ApplicationAnswerRecord,
    ApplicationRecord,
    ApplicationStatus,
    DocumentFormat,
    DocumentRecord,
    DocumentType,
    DocumentValidationStatus,
    ImmigrationProfile,
    Job,
    Market,
    VerificationStatus,
    WorkPermitEligibility,
    new_id,
    utc_now,
)
from job_agent.eligibility import ImmigrationRules


ROOT = Path(__file__).resolve().parents[1]
QA_FIXTURES = ROOT / "tests" / "fixtures"


@contextmanager
def temporary_database():
    """Every test gets its own SQLite database; never the development DB."""
    with tempfile.TemporaryDirectory(prefix="job-agent-qa-db-") as tmp:
        db = Database(Path(tmp) / "qa.sqlite3")
        db.initialize()
        yield db


@contextmanager
def test_environment():
    """Mark tests clearly and keep external credentials out of the process."""
    with tempfile.TemporaryDirectory(prefix="job-agent-qa-home-") as tmp:
        env = {
            "JOB_AGENT_ENV": "test",
            "OPENAPPLY_HOME": tmp,
        }
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("DEEPSEEK_API_KEY", None)
            yield


def project_config():
    return load_project_config(ROOT)


def qa_raw_jobs() -> list[dict]:
    with (QA_FIXTURES / "qa_discovery_jobs.json").open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data["jobs"]


def all_markets_verified_candidate():
    """Synthetic candidate with every market profile marked verified.

    This is test data only. It does not change production behavior or turn an
    unknown production value into a known one.
    """
    candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
    profiles: list[ImmigrationProfile] = []
    for profile in candidate.immigration_profiles:
        permit = (
            WorkPermitEligibility.ELIGIBLE
            if profile.requires_employer_sponsorship
            else profile.work_permit_eligibility
        )
        profiles.append(
            replace(
                profile,
                work_permit_eligibility=permit,
                employer_sponsorship_available=(
                    True if profile.requires_employer_sponsorship else profile.employer_sponsorship_available
                ),
                verification_status=VerificationStatus.VERIFIED,
            )
        )
    return replace(candidate, immigration_profiles=tuple(profiles))


def known_rules(market: Market | None = None) -> ImmigrationRules:
    """Test-only rules that permit deterministic pass-path coverage."""
    return ImmigrationRules(
        version="qa-test-rules",
        employer_sponsorship_supported=True,
        work_permit_eligibility=WorkPermitEligibility.ELIGIBLE,
        human_review_required=False,
        notes="Test-only rules; not production immigration guidance.",
    )


def make_document(
    *,
    candidate_id: str,
    application_id: str | None,
    job_id: str | None,
    document_type: DocumentType = DocumentType.RESUME,
    version: int = 1,
    validation_status: DocumentValidationStatus = DocumentValidationStatus.PASSED,
    file_path: str = "data/generated/qa-resume.md",
) -> DocumentRecord:
    return DocumentRecord(
        id=new_id("doc"),
        application_id=application_id,
        job_id=job_id,
        candidate_id=candidate_id,
        document_type=document_type,
        version=version,
        file_path=file_path,
        file_format=DocumentFormat.MD,
        content_hash=f"sha256:qa-{document_type.value}-{version}",
        validation_status=validation_status,
        validation_report={
            "validated": True,
            "passed": validation_status is DocumentValidationStatus.PASSED,
            "claims_checked": 1,
            "validator_version": "qa-test-fixture",
            "evidence_ids": ["qa-test-evidence"],
            "candidate_version": 1,
        },
    )


def make_answer(
    *,
    application_id: str,
    question_key: str,
    question_text: str,
    answer_text: str | None,
    category: AnswerCategory = AnswerCategory.OTHER,
    verified: bool = True,
    review_required: bool = False,
) -> ApplicationAnswerRecord:
    return ApplicationAnswerRecord(
        id=new_id("answer"),
        application_id=application_id,
        question_key=question_key,
        question_text=question_text,
        answer_text=answer_text,
        source="qa_synthetic",
        verified=verified,
        policy_category=category,
        review_required=review_required,
    )


def make_application(
    *,
    job: Job,
    candidate_id: str,
    status: ApplicationStatus = ApplicationStatus.READY,
) -> ApplicationRecord:
    return ApplicationRecord(
        id=new_id("app"),
        job_id=job.id,
        candidate_id=candidate_id,
        status=status,
        application_url=job.apply_url,
        ats_platform=job.ats_platform,
    )


def seed_jobs(db: Database, jobs: list[Job]):
    from job_agent.database import JobRepository

    repo = JobRepository(db)
    for job in jobs:
        repo.upsert(job)
    return repo


def seed_submitted_application(
    db: Database,
    *,
    job: Job,
    candidate_id: str,
    submitted_at: str,
) -> str:
    """Test-only historical fixture.

    Production code must use SubmissionService.record_submission_outcome for a
    confirmed submission. This helper exists only to seed prior submissions for
    counter/duplicate tests and deliberately bypasses the application-layer
    guard at the SQL level.
    """
    application_id = new_id("app")
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO applications (
                id, job_id, candidate_id, status, application_url,
                ats_platform, version, submitted_at, created_at, updated_at
            ) VALUES (?, ?, ?, 'submitted', ?, ?, 1, ?, ?, ?)
            """,
            (
                application_id,
                job.id,
                candidate_id,
                job.apply_url,
                job.ats_platform,
                submitted_at,
                submitted_at,
                submitted_at,
            ),
        )
    return application_id
