"""Application preparation package for human review.

A package combines a persisted assessment, tailored documents, validation and
missing-information flags. It is never a submission authorization.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from ..candidate.knowledge_base import CandidateKnowledgeBase
from ..config import ProjectConfig
from ..database.connection import Database
from ..database.repositories import (
    ApplicationRepository,
    CandidateRepository,
    DocumentRepository,
    JobRepository,
)
from ..documents import DocumentGenerationService, document_is_current
from ..candidate.provenance import EvidenceService
from ..evaluation.assessment import JobAssessment, JobAssessmentService
from ..models import (
    ApplicationRecord,
    ApplicationStatus,
    DocumentType,
    DocumentValidationStatus,
    new_id,
    utc_now,
)


class PackageError(RuntimeError):
    pass


@dataclass(frozen=True)
class ApplicationPackage:
    id: str
    job_id: str
    candidate_id: str
    application_id: str | None
    assessment_id: str
    candidate_version: int
    job_content_hash: str
    resume_document_id: str | None
    cover_document_id: str | None
    status: str
    missing_information: tuple[str, ...]
    policy_decision: dict[str, Any]
    created_at: str
    updated_at: str

    def as_dict(self, assessment: JobAssessment | None = None, job: Any = None) -> dict[str, Any]:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "candidate_id": self.candidate_id,
            "application_id": self.application_id,
            "assessment_id": self.assessment_id,
            "candidate_version": self.candidate_version,
            "job_content_hash": self.job_content_hash,
            "resume_document_id": self.resume_document_id,
            "cover_document_id": self.cover_document_id,
            "status": self.status,
            "missing_information": list(self.missing_information),
            "policy_decision": self.policy_decision,
            "assessment": assessment.as_dict() if assessment else None,
            "job": {
                "id": job.id,
                "employer": job.employer,
                "title": job.title,
                "source_url": job.apply_url,
                "location": job.location_text,
            } if job else None,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class ApplicationPackageRepository:
    def __init__(self, db: Database):
        self.db = db

    def get(self, package_id: str) -> ApplicationPackage | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM application_packages WHERE id = ?", (package_id,)).fetchone()
        return self._row(row) if row else None

    def find(self, job_id: str, candidate_id: str) -> ApplicationPackage | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM application_packages WHERE job_id = ? AND candidate_id = ?",
                (job_id, candidate_id),
            ).fetchone()
        return self._row(row) if row else None

    def save(self, package: ApplicationPackage) -> None:
        with self.db.transaction(immediate=True) as conn:
            existing = conn.execute(
                "SELECT id FROM application_packages WHERE job_id = ? AND candidate_id = ?",
                (package.job_id, package.candidate_id),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE application_packages
                    SET application_id = ?, assessment_id = ?, candidate_version = ?,
                        job_content_hash = ?, resume_document_id = ?, cover_document_id = ?,
                        status = ?, missing_info_json = ?, policy_decision_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        package.application_id, package.assessment_id,
                        package.candidate_version, package.job_content_hash,
                        package.resume_document_id, package.cover_document_id,
                        package.status, json.dumps(list(package.missing_information)),
                        json.dumps(package.policy_decision), package.updated_at,
                        existing["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO application_packages (
                        id, job_id, candidate_id, application_id, assessment_id,
                        candidate_version, job_content_hash, resume_document_id,
                        cover_document_id, status, missing_info_json,
                        policy_decision_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        package.id, package.job_id, package.candidate_id,
                        package.application_id, package.assessment_id,
                        package.candidate_version, package.job_content_hash,
                        package.resume_document_id, package.cover_document_id,
                        package.status, json.dumps(list(package.missing_information)),
                        json.dumps(package.policy_decision), package.created_at,
                        package.updated_at,
                    ),
                )

    def _row(self, row) -> ApplicationPackage:
        return ApplicationPackage(
            id=row["id"], job_id=row["job_id"], candidate_id=row["candidate_id"],
            application_id=row["application_id"], assessment_id=row["assessment_id"],
            candidate_version=int(row["candidate_version"]),
            job_content_hash=row["job_content_hash"],
            resume_document_id=row["resume_document_id"],
            cover_document_id=row["cover_document_id"], status=row["status"],
            missing_information=tuple(json.loads(row["missing_info_json"] or "[]")),
            policy_decision=json.loads(row["policy_decision_json"] or "{}"),
            created_at=row["created_at"], updated_at=row["updated_at"],
        )


class ApplicationPackageService:
    def __init__(
        self,
        db: Database,
        config: ProjectConfig,
        *,
        evaluator=None,
        output_dir: str | Path | None = None,
    ):
        self.db = db
        self.config = config
        self.jobs = JobRepository(db)
        self.candidates = CandidateRepository(db)
        self.applications = ApplicationRepository(db)
        self.documents = DocumentRepository(db)
        self.assessments = JobAssessmentService(db, config, evaluator=evaluator)
        self.repository = ApplicationPackageRepository(db)
        self.output_dir = Path(output_dir or config.settings.paths.generated_dir)
        self.evidence_service = EvidenceService(db, config.settings.paths.evidence_dir, private_root=config.settings.paths.private_dir)
        from ..applications.submission_service import SubmissionService
        self.submission = SubmissionService(db, config)

    def prepare(self, candidate_id: str, job_id: str, *, regenerate_documents: bool = False) -> ApplicationPackage:
        candidate = self.candidates.get(candidate_id)
        job = self.jobs.get(job_id)
        if candidate is None or job is None:
            raise PackageError("Candidate or job not found.")
        assessment = self.assessments.assess(candidate_id, job_id)
        missing = list(assessment.missing_information)
        if assessment.recommendation in {"NEEDS_INFORMATION", "NOT_RECOMMENDED"}:
            missing.append(f"Assessment recommendation: {assessment.recommendation}.")
        validation = CandidateKnowledgeBase(candidate).validate_facts()
        if not validation.passed:
            missing.extend(issue.message for issue in validation.issues if issue.review_required)
        application = self.applications.find_for_job_and_candidate(job.id, candidate.id)
        if application is None:
            application = ApplicationRecord(
                id=new_id("app"),
                job_id=job.id,
                candidate_id=candidate.id,
                status=ApplicationStatus.QUALIFIED,
                application_url=job.apply_url,
                ats_platform=job.ats_platform,
            )
            self.applications.create(application)
        if application.status in {
            ApplicationStatus.SUBMITTED, ApplicationStatus.ACKNOWLEDGED,
            ApplicationStatus.INTERVIEWING, ApplicationStatus.OFFERED,
            ApplicationStatus.REJECTED, ApplicationStatus.WITHDRAWN,
            ApplicationStatus.CLOSED, ApplicationStatus.APPLYING,
        }:
            raise PackageError(f"Application is already in {application.status.value}.")

        docs = self._prepare_documents(
            candidate, job, application, regenerate_documents=regenerate_documents
        )
        if docs is None:
            missing.append("Document generation could not complete from verified evidence.")
            status = "NEEDS_INFORMATION"
            policy: dict[str, Any] = {}
        else:
            if application.status is ApplicationStatus.QUALIFIED:
                self.applications.update_status(
                    application.id, ApplicationStatus.TAILORED,
                    "documents_generated", "Package documents generated.",
                )
                self.applications.update_status(
                    application.id, ApplicationStatus.READY,
                    "documents_ready", "Package documents passed validation.",
                )
            elif application.status is ApplicationStatus.REVIEW_REQUIRED:
                self.applications.update_status(
                    application.id, ApplicationStatus.READY,
                    "documents_ready", "Package documents passed validation.",
                )
            evaluation = self.submission.evaluate(application.id)
            policy = {
                "decision": evaluation.decision.decision.value,
                "preview_decision": (
                    evaluation.preview_decision.decision.value
                    if evaluation.preview_decision else None
                ),
                "eligible_for_human_approval": evaluation.eligible_for_human_approval,
                "reasons": list(evaluation.reasons),
            }
            status = "PREPARED" if not missing else "NEEDS_INFORMATION"
        existing = self.repository.find(job.id, candidate.id)
        package = ApplicationPackage(
            id=existing.id if existing else new_id("package"),
            job_id=job.id,
            candidate_id=candidate.id,
            application_id=application.id,
            assessment_id=assessment.id,
            candidate_version=candidate.version,
            job_content_hash=assessment.job_content_hash,
            resume_document_id=docs["resume"] if docs else None,
            cover_document_id=docs["cover"] if docs else None,
            status=status,
            missing_information=tuple(dict.fromkeys(missing)),
            policy_decision=policy,
            created_at=existing.created_at if existing else utc_now(),
            updated_at=utc_now(),
        )
        self.repository.save(package)
        return package

    def _prepare_documents(
        self,
        candidate,
        job,
        application: ApplicationRecord,
        *,
        regenerate_documents: bool,
    ) -> dict[str, str] | None:
        existing = self.documents.list_for_application(application.id)
        latest: dict[DocumentType, Any] = {}
        for document in existing:
            current = latest.get(document.document_type)
            if current is None or document.version > current.version:
                latest[document.document_type] = document
        valid = {
            document_type: document for document_type, document in latest.items()
            if document_is_current(document, candidate, job, self.evidence_service)
        }
        result: dict[str, str] = {}
        generator = DocumentGenerationService(
            self.output_dir, self.documents, evidence_service=self.evidence_service
        )
        for document_type in (DocumentType.RESUME, DocumentType.COVER_LETTER):
            if document_type in valid and not regenerate_documents:
                result[document_type.value.replace("_letter", "")] = valid[document_type].id
                continue
            try:
                if document_type is DocumentType.RESUME:
                    generated = generator.generate_resume(candidate, job, application_id=application.id)
                else:
                    generated = generator.generate_cover_letter(candidate, job, application_id=application.id)
            except Exception:
                return None
            result[document_type.value.replace("_letter", "")] = generated.document_record.id if generated.document_record else ""
        return result
