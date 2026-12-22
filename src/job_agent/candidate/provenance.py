"""Candidate provenance, evidence management and persisted validation.

SQLite remains the canonical candidate store. Evidence payloads are immutable,
content-addressed files managed through the strict SensitiveStorage API. No
imported or AI-asserted fact is automatically promoted to VERIFIED.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import sqlite3
from typing import Any

from ..database.connection import Database
from ..database.repositories import AuditRepository, CandidateRepository, DocumentRepository
from ..fixtures import candidate_from_dict, candidate_to_dict
from ..models import (
    AuditRecord,
    Achievement,
    CandidateProfile,
    EducationRecord,
    EmploymentRecord,
    ImmigrationProfile,
    ResearchExperience,
    Skill,
    VerificationStatus,
    VerifiedAnswer,
    new_id,
    utc_now,
)
from ..security.sensitive_storage import SensitiveStorage, SensitiveStorageError
from .validation import (
    CandidateKnowledgeBaseValidator,
    CandidateValidationReport,
)


MAX_EVIDENCE_BYTES = 10 * 1024 * 1024
MAX_REFERENCE_CHARS = 10_000
_ALLOWED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".md"}
_ALLOWED_TYPES = {"stored_artifact", "external_url", "free_text_reference"}
_RECORD_TYPES = {"education", "employment", "achievement", "skill", "research", "immigration", "answer"}
_FIELD_TYPES = {
    "education": {"institution", "degree", "discipline", "start_date", "end_date", "location"},
    "employment": {"employer", "title", "start_date", "end_date", "location", "summary"},
    "achievement": {"title", "description"},
    "skill": {"name"},
    "research": {"institution", "role", "topic", "description"},
    "immigration": {"citizenship_country", "current_residence_country", "residence_status", "work_authorization_status", "work_permit_eligibility", "requires_employer_sponsorship", "employer_sponsorship_available"},
    "answer": {"answer_text"},
}


def _normalize_field_key(record_type: str, value: str | None) -> str | None:
    if not value:
        return None
    if record_type in _FIELD_TYPES and value in _FIELD_TYPES[record_type]:
        return value
    suffix = value.rsplit(":", 1)[-1]
    if record_type in _FIELD_TYPES and suffix in _FIELD_TYPES[record_type]:
        return suffix
    raise EvidenceValidationError("Unsupported field-level evidence target.")


class CandidateProvenanceError(RuntimeError):
    pass


class EvidenceIntegrityError(CandidateProvenanceError):
    pass


class EvidenceValidationError(CandidateProvenanceError):
    pass


class ProfileVersionConflict(CandidateProvenanceError):
    pass


@dataclass(frozen=True)
class ProfileVersionRecord:
    id: str
    candidate_id: str
    version: int
    snapshot_json: str
    snapshot_hash: str
    reason: str | None
    actor: str
    created_at: str
    operation_id: str | None = None


@dataclass(frozen=True)
class EvidenceRecord:
    id: str
    candidate_id: str
    evidence_type: str
    source_label: str | None
    relative_path: str | None
    content_hash: str
    mime_type: str | None
    size_bytes: int | None
    reference_value: str | None
    captured_at: str
    deleted_at: str | None
    created_at: str


@dataclass(frozen=True)
class EvidenceLinkRecord:
    id: str
    evidence_id: str
    candidate_id: str
    record_type: str
    record_id: str
    fact_key: str | None
    created_at: str
    reviewed_at: str | None = None
    reviewed_by: str | None = None


@dataclass(frozen=True)
class EvidenceDeletionRecord:
    id: str
    candidate_id: str
    evidence_id: str
    relative_path: str | None
    content_hash: str
    status: str
    reason: str | None
    actor: str
    requested_at: str
    invalidated_at: str | None
    artifact_deleted_at: str | None
    completed_at: str | None
    last_error: str | None
    invalidation_version: int | None = None


@dataclass(frozen=True)
class ValidationReportRecord:
    id: str
    candidate_id: str
    candidate_version: int
    validator_version: str
    report_json: str
    passed: bool
    invalidated_at: str | None
    created_at: str


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _report_dict(report: CandidateValidationReport) -> dict[str, Any]:
    return {
        "profile_version": report.profile_version,
        "validator_version": report.validator_version,
        "passed": report.passed,
        "generated_at": report.generated_at,
        "conflicted_fact_ids": list(report.conflicted_fact_ids),
        "unknown_fact_ids": list(report.unknown_fact_ids),
        "unverified_fact_ids": list(report.unverified_fact_ids),
        "duplicate_evidence_ids": list(report.duplicate_evidence_ids),
        "facts": [
            {
                "fact_id": fact.fact_id,
                "candidate_id": fact.candidate_id,
                "category": fact.category,
                "value": fact.value,
                "verification_state": fact.verification_state.value,
                "evidence_ids": list(fact.evidence_ids),
                "evidence_source": fact.evidence_source,
                "created_at": fact.created_at,
                "updated_at": fact.updated_at,
                "profile_version": fact.profile_version,
            }
            for fact in report.facts
        ],
        "issues": [
            {
                "code": issue.code,
                "message": issue.message,
                "fact_ids": list(issue.fact_ids),
                "severity": issue.severity,
                "review_required": issue.review_required,
            }
            for issue in report.issues
        ],
    }


class CandidateProvenanceRepository:
    def __init__(self, db: Database):
        self.db = db

    def latest_profile_version(self, candidate_id: str) -> ProfileVersionRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM candidate_profile_versions WHERE candidate_id = ? ORDER BY version DESC LIMIT 1",
                (candidate_id,),
            ).fetchone()
        return self._profile_version(row) if row else None

    def find_profile_version_by_operation(
        self, candidate_id: str, operation_id: str, *, conn: sqlite3.Connection | None = None
    ) -> ProfileVersionRecord | None:
        if conn is None:
            with self.db.connect() as own:
                row = own.execute(
                    "SELECT * FROM candidate_profile_versions WHERE candidate_id = ? AND operation_id = ?",
                    (candidate_id, operation_id),
                ).fetchone()
            return self._profile_version(row) if row else None
        row = conn.execute(
            "SELECT * FROM candidate_profile_versions WHERE candidate_id = ? AND operation_id = ?",
            (candidate_id, operation_id),
        ).fetchone()
        return self._profile_version(row) if row else None

    def _unused_find_profile_version(self, candidate_id: str, operation_id: str) -> ProfileVersionRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM candidate_profile_versions WHERE candidate_id = ? AND operation_id = ?",
                (candidate_id, operation_id),
            ).fetchone()
        return self._profile_version(row) if row else None

    def get_profile_version(self, candidate_id: str, version: int) -> ProfileVersionRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM candidate_profile_versions WHERE candidate_id = ? AND version = ?",
                (candidate_id, version),
            ).fetchone()
        return self._profile_version(row) if row else None

    def _profile_version(self, row: sqlite3.Row) -> ProfileVersionRecord:
        return ProfileVersionRecord(
            id=row["id"],
            candidate_id=row["candidate_id"],
            version=int(row["version"]),
            snapshot_json=row["snapshot_json"],
            snapshot_hash=row["snapshot_hash"],
            reason=row["reason"],
            actor=row["actor"],
            created_at=row["created_at"],
            operation_id=row["operation_id"] if "operation_id" in row.keys() else None,
        )

    def insert_profile_version(self, record: ProfileVersionRecord, *, conn: sqlite3.Connection | None = None) -> None:
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                self._insert_profile_version(own, record)
            return
        self._insert_profile_version(conn, record)

    def _insert_profile_version(self, conn: sqlite3.Connection, record: ProfileVersionRecord) -> None:
        try:
            conn.execute(
                """
                INSERT INTO candidate_profile_versions (
                    id, candidate_id, version, snapshot_json, snapshot_hash,
                    reason, actor, created_at, operation_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id, record.candidate_id, record.version,
                    record.snapshot_json, record.snapshot_hash, record.reason,
                    record.actor, record.created_at, record.operation_id,
                ),
            )
        except sqlite3.IntegrityError:
            existing = self.get_profile_version(record.candidate_id, record.version)
            if existing is None or existing.snapshot_hash != record.snapshot_hash:
                raise ProfileVersionConflict(
                    "Candidate version already exists with a different snapshot."
                ) from None
            raise

    def insert_validation_report(self, record: ValidationReportRecord, *, conn: sqlite3.Connection | None = None) -> None:
        if conn is None:
            with self.db.transaction() as own:
                self._insert_validation_report(own, record)
            return
        self._insert_validation_report(conn, record)

    def _insert_validation_report(self, conn: sqlite3.Connection, record: ValidationReportRecord) -> None:
        conn.execute(
            """
            INSERT INTO candidate_validation_reports (
                id, candidate_id, candidate_version, validator_version,
                report_json, passed, invalidated_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id, record.candidate_id, record.candidate_version,
                record.validator_version, record.report_json, int(record.passed),
                record.invalidated_at, record.created_at,
            ),
        )

    def latest_validation_report(self, candidate_id: str) -> ValidationReportRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM candidate_validation_reports
                WHERE candidate_id = ?
                ORDER BY created_at DESC, rowid DESC LIMIT 1
                """,
                (candidate_id,),
            ).fetchone()
        return self._report_record(row) if row else None

    def _report_record(self, row: sqlite3.Row) -> ValidationReportRecord:
        return ValidationReportRecord(
            id=row["id"],
            candidate_id=row["candidate_id"],
            candidate_version=int(row["candidate_version"]),
            validator_version=row["validator_version"],
            report_json=row["report_json"],
            passed=bool(row["passed"]),
            invalidated_at=row["invalidated_at"],
            created_at=row["created_at"],
        )

    def invalidate_reports(
        self,
        candidate_id: str,
        *,
        at: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        timestamp = at or utc_now()
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                return self._invalidate_reports(own, candidate_id, timestamp)
        return self._invalidate_reports(conn, candidate_id, timestamp)

    def _invalidate_reports(
        self, conn: sqlite3.Connection, candidate_id: str, timestamp: str
    ) -> int:
        cursor = conn.execute(
            """
            UPDATE candidate_validation_reports
            SET invalidated_at = ?
            WHERE candidate_id = ? AND invalidated_at IS NULL
            """,
            (timestamp, candidate_id),
        )
        return int(cursor.rowcount)

    def insert_evidence(self, record: EvidenceRecord) -> EvidenceRecord:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO candidate_evidence (
                    id, candidate_id, evidence_type, source_label, relative_path,
                    content_hash, mime_type, size_bytes, reference_value,
                    captured_at, deleted_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id, record.candidate_id, record.evidence_type,
                    record.source_label, record.relative_path, record.content_hash,
                    record.mime_type, record.size_bytes, record.reference_value,
                    record.captured_at, record.deleted_at, record.created_at,
                ),
            )
        return record

    def find_evidence(self, candidate_id: str, content_hash: str, evidence_type: str) -> EvidenceRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM candidate_evidence
                WHERE candidate_id = ? AND content_hash = ? AND evidence_type = ?
                """,
                (candidate_id, content_hash, evidence_type),
            ).fetchone()
        return self._evidence(row) if row else None

    def get_evidence(self, candidate_id: str, evidence_id: str) -> EvidenceRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM candidate_evidence WHERE candidate_id = ? AND id = ?",
                (candidate_id, evidence_id),
            ).fetchone()
        return self._evidence(row) if row else None

    def list_evidence(self, candidate_id: str) -> list[EvidenceRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM candidate_evidence WHERE candidate_id = ? ORDER BY created_at",
                (candidate_id,),
            ).fetchall()
        return [self._evidence(row) for row in rows]

    def _evidence(self, row: sqlite3.Row) -> EvidenceRecord:
        return EvidenceRecord(
            id=row["id"],
            candidate_id=row["candidate_id"],
            evidence_type=row["evidence_type"],
            source_label=row["source_label"],
            relative_path=row["relative_path"],
            content_hash=row["content_hash"],
            mime_type=row["mime_type"],
            size_bytes=row["size_bytes"],
            reference_value=row["reference_value"],
            captured_at=row["captured_at"],
            deleted_at=row["deleted_at"],
            created_at=row["created_at"],
        )

    def mark_evidence_deleted(
        self,
        candidate_id: str,
        evidence_id: str,
        at: str | None = None,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        if conn is None:
            with self.db.transaction() as own:
                self._mark_evidence_deleted(own, candidate_id, evidence_id, at)
            return
        self._mark_evidence_deleted(conn, candidate_id, evidence_id, at)

    def _mark_evidence_deleted(self, conn, candidate_id: str, evidence_id: str, at: str | None) -> None:
        conn.execute(
            "UPDATE candidate_evidence SET deleted_at = ? WHERE candidate_id = ? AND id = ?",
            (at or utc_now(), candidate_id, evidence_id),
        )

    def request_deletion(
        self, record: EvidenceDeletionRecord, *, conn: sqlite3.Connection | None = None
    ) -> EvidenceDeletionRecord:
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                return self._request_deletion(own, record)
        return self._request_deletion(conn, record)

    def _request_deletion(self, conn, record: EvidenceDeletionRecord) -> EvidenceDeletionRecord:
        conn.execute(
                """
                INSERT INTO evidence_deletions (
                    id, candidate_id, evidence_id, relative_path, content_hash,
                    status, reason, actor, requested_at, invalidated_at,
                    artifact_deleted_at, completed_at, last_error, invalidation_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(candidate_id, evidence_id) DO NOTHING
                """,
                (
                    record.id, record.candidate_id, record.evidence_id,
                    record.relative_path, record.content_hash, record.status,
                    record.reason, record.actor, record.requested_at,
                    record.invalidated_at, record.artifact_deleted_at,
                    record.completed_at, record.last_error, record.invalidation_version,
                ),
            )
        existing = self._get_deletion(conn, record.candidate_id, record.evidence_id)
        if existing is None:
            raise CandidateProvenanceError("Evidence deletion intent could not be persisted.")
        return existing

    def get_deletion(
        self, candidate_id: str, evidence_id: str, *, conn: sqlite3.Connection | None = None
    ) -> EvidenceDeletionRecord | None:
        if conn is None:
            with self.db.connect() as own:
                row = own.execute(
                    "SELECT * FROM evidence_deletions WHERE candidate_id = ? AND evidence_id = ?",
                    (candidate_id, evidence_id),
                ).fetchone()
            return self._deletion(row) if row else None
        return self._get_deletion(conn, candidate_id, evidence_id)

    def _get_deletion(self, conn, candidate_id: str, evidence_id: str) -> EvidenceDeletionRecord | None:
        row = conn.execute(
                "SELECT * FROM evidence_deletions WHERE candidate_id = ? AND evidence_id = ?",
                (candidate_id, evidence_id),
            ).fetchone()
        return self._deletion(row) if row else None

    def list_pending_deletions(self) -> list[EvidenceDeletionRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM evidence_deletions
                WHERE status IN ('requested', 'invalidated', 'artifact_deleted', 'failed')
                ORDER BY requested_at
                """
            ).fetchall()
        return [self._deletion(row) for row in rows]

    def _deletion(self, row: sqlite3.Row) -> EvidenceDeletionRecord:
        return EvidenceDeletionRecord(
            id=row["id"], candidate_id=row["candidate_id"],
            evidence_id=row["evidence_id"], relative_path=row["relative_path"],
            content_hash=row["content_hash"], status=row["status"],
            reason=row["reason"], actor=row["actor"],
            requested_at=row["requested_at"], invalidated_at=row["invalidated_at"],
            artifact_deleted_at=row["artifact_deleted_at"],
            completed_at=row["completed_at"], last_error=row["last_error"],
            invalidation_version=(
                row["invalidation_version"] if "invalidation_version" in row.keys() else None
            ),
        )

    def update_deletion(
        self,
        deletion_id: str,
        *,
        status: str | None = None,
        invalidated_at: str | None = None,
        artifact_deleted_at: str | None = None,
        completed_at: str | None = None,
        last_error: str | None = None,
        invalidation_version: int | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        fields: list[str] = []
        values: list[Any] = []
        for name, value in (
            ("status", status), ("invalidated_at", invalidated_at),
            ("artifact_deleted_at", artifact_deleted_at),
            ("completed_at", completed_at), ("last_error", last_error),
            ("invalidation_version", invalidation_version),
        ):
            if value is not None:
                fields.append(f"{name} = ?")
                values.append(value)
        if not fields:
            return
        values.append(deletion_id)
        if conn is None:
            with self.db.transaction() as own:
                self._update_deletion(own, fields, values)
            return
        self._update_deletion(conn, fields, values)

    def _update_deletion(self, conn, fields: list[str], values: list[Any]) -> None:
        conn.execute(
            f"UPDATE evidence_deletions SET {', '.join(fields)} WHERE id = ?",
            values,
        )

    def artifact_referenced(self, relative_path: str, *, excluding_evidence_id: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM candidate_evidence
                WHERE relative_path = ? AND id != ? AND deleted_at IS NULL
                LIMIT 1
                """,
                (relative_path, excluding_evidence_id),
            ).fetchone()
        return row is not None

    def mark_link_reviewed(
        self, link_id: str, *, actor: str, at: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        timestamp = at or utc_now()
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                self.mark_link_reviewed(link_id, actor=actor, at=timestamp, conn=own)
            return
        conn.execute(
            "UPDATE candidate_evidence_links SET reviewed_at = ?, reviewed_by = ? WHERE id = ?",
            (timestamp, actor, link_id),
        )

    def insert_link(self, record: EvidenceLinkRecord, *, conn: sqlite3.Connection | None = None) -> None:
        if conn is None:
            with self.db.transaction() as own:
                self.insert_link(record, conn=own)
            return
        conn.execute(
            """
            INSERT INTO candidate_evidence_links (
                id, evidence_id, candidate_id, record_type, record_id,
                fact_key, created_at, reviewed_at, reviewed_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id, record.evidence_id, record.candidate_id,
                record.record_type, record.record_id, record.fact_key or "",
                record.created_at, record.reviewed_at, record.reviewed_by,
            ),
        )

    def list_links_for_record(
        self,
        candidate_id: str,
        record_type: str,
        record_id: str,
    ) -> list[EvidenceLinkRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM candidate_evidence_links
                WHERE candidate_id = ? AND record_type = ? AND record_id = ?
                """,
                (candidate_id, record_type, record_id),
            ).fetchall()
        return [
            EvidenceLinkRecord(
                id=row["id"], evidence_id=row["evidence_id"],
                candidate_id=row["candidate_id"], record_type=row["record_type"],
                record_id=row["record_id"], fact_key=row["fact_key"],
                created_at=row["created_at"],
                reviewed_at=row["reviewed_at"] if "reviewed_at" in row.keys() else None,
                reviewed_by=row["reviewed_by"] if "reviewed_by" in row.keys() else None,
            )
            for row in rows
        ]

    def delete_link(self, link_id: str, *, conn: sqlite3.Connection | None = None) -> None:
        if conn is None:
            with self.db.transaction() as own:
                self.delete_link(link_id, conn=own)
            return
        conn.execute("DELETE FROM candidate_evidence_links WHERE id = ?", (link_id,))

    def list_links(self, candidate_id: str, evidence_id: str) -> list[EvidenceLinkRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM candidate_evidence_links WHERE candidate_id = ? AND evidence_id = ?",
                (candidate_id, evidence_id),
            ).fetchall()
        return [
            EvidenceLinkRecord(
                id=row["id"], evidence_id=row["evidence_id"],
                candidate_id=row["candidate_id"], record_type=row["record_type"],
                record_id=row["record_id"], fact_key=row["fact_key"],
                created_at=row["created_at"],
                reviewed_at=row["reviewed_at"] if "reviewed_at" in row.keys() else None,
                reviewed_by=row["reviewed_by"] if "reviewed_by" in row.keys() else None,
            )
            for row in rows
        ]


class CandidateAuditService:
    def __init__(self, db: Database):
        self.audit = AuditRepository(db)

    def record(
        self,
        event_type: str,
        *,
        candidate_id: str,
        actor: str,
        candidate_version: int,
        metadata: dict[str, Any] | None = None,
        operation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> AuditRecord:
        if operation_id:
            existing = self.audit.find_by_operation(operation_id, conn=conn)
            if existing is not None:
                return existing
        # Audit metadata contains identifiers, hashes and reasons only. It
        # never contains evidence content or unnecessary personal information.
        return self.audit.append(
            AuditRecord(
                id=new_id("audit"),
                application_id=None,
                job_id=None,
                candidate_id=candidate_id,
                event_type=event_type,
                actor=actor,
                candidate_profile_version=candidate_version,
                document_versions={},
                answers={},
                policy_decision=metadata or {},
                timestamp=utc_now(),
                previous_hash=None,
                record_hash="",
                payload_version=1,
                operation_id=operation_id,
            ),
            conn=conn,
        )


class CandidateProvenanceService:
    def __init__(self, db: Database):
        self.db = db
        self.candidates = CandidateRepository(db)
        self.repo = CandidateProvenanceRepository(db)
        self.validator = CandidateKnowledgeBaseValidator()
        self.audit = CandidateAuditService(db)

    def save_profile(
        self,
        candidate: CandidateProfile,
        *,
        actor: str,
        reason: str | None = None,
        event_type: str = "candidate_profile_version",
        operation_id: str | None = None,
    ) -> CandidateValidationReport:
        return self._save_profile(
            candidate, actor=actor, reason=reason, allow_verified=False,
            event_type=event_type, operation_id=operation_id,
        )

    def _save_verified_profile(
        self,
        candidate: CandidateProfile,
        *,
        actor: str,
        reason: str | None = None,
        event_type: str = "candidate_fact_verified",
        metadata: dict[str, Any] | None = None,
        operation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> CandidateValidationReport:
        return self._save_profile(
            candidate, actor=actor, reason=reason, allow_verified=True,
            event_type=event_type, audit_metadata=metadata,
            operation_id=operation_id, conn=conn,
        )

    def _save_profile(
        self,
        candidate: CandidateProfile,
        *,
        actor: str,
        reason: str | None,
        allow_verified: bool,
        event_type: str,
        audit_metadata: dict[str, Any] | None = None,
        operation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> CandidateValidationReport:
        if not actor.strip():
            raise CandidateProvenanceError("A named actor is required for profile changes.")
        snapshot = candidate_to_dict(candidate)
        snapshot_json = _canonical_json(snapshot)
        snapshot_hash = hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest()
        latest = self.repo.latest_profile_version(candidate.id)
        if latest is not None:
            if candidate.version == latest.version and latest.snapshot_hash != snapshot_hash:
                raise ProfileVersionConflict("Version already exists with a different profile snapshot.")
            if candidate.version <= latest.version:
                if latest.snapshot_hash == snapshot_hash:
                    report = self.validator.validate(candidate)
                    return report
                raise ProfileVersionConflict("Candidate version must increase for a changed profile.")
        report = self.validator.validate(candidate)
        record = ProfileVersionRecord(
            id=new_id("cprof"),
            candidate_id=candidate.id,
            version=candidate.version,
            snapshot_json=snapshot_json,
            snapshot_hash=snapshot_hash,
            reason=reason,
            actor=actor.strip(),
            created_at=utc_now(),
            operation_id=operation_id,
        )
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                self._save_profile_conn(
                    own, candidate, record, report, snapshot_hash, actor,
                    reason, allow_verified, event_type, audit_metadata, operation_id,
                )
        else:
            self._save_profile_conn(
                conn, candidate, record, report, snapshot_hash, actor,
                reason, allow_verified, event_type, audit_metadata, operation_id,
            )
        return report

    def _save_profile_conn(
        self,
        conn: sqlite3.Connection,
        candidate: CandidateProfile,
        record: ProfileVersionRecord,
        report: CandidateValidationReport,
        snapshot_hash: str,
        actor: str,
        reason: str | None,
        allow_verified: bool,
        event_type: str,
        audit_metadata: dict[str, Any] | None,
        operation_id: str | None,
    ) -> None:
        if allow_verified:
            self.candidates._save_verified(candidate, conn=conn)
        else:
            self.candidates.save(candidate, conn=conn)
        self.repo.insert_profile_version(record, conn=conn)
        report_id = self._persist_report(report, candidate.id, conn=conn)
        self.audit.record(
            event_type,
            candidate_id=candidate.id,
            actor=actor.strip(),
            candidate_version=candidate.version,
            metadata={
                "reason": reason,
                "snapshot_hash": snapshot_hash,
                "report_id": report_id,
                "report_passed": report.passed,
                **(audit_metadata or {}),
            },
            operation_id=operation_id,
            conn=conn,
        )

    def _persist_report(
        self,
        report: CandidateValidationReport,
        candidate_id: str,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> str:
        record = ValidationReportRecord(
            id=new_id("cvalid"),
            candidate_id=candidate_id,
            candidate_version=report.profile_version,
            validator_version=report.validator_version,
            report_json=_canonical_json(_report_dict(report)),
            passed=report.passed,
            invalidated_at=None,
            created_at=utc_now(),
        )
        self.repo.insert_validation_report(record, conn=conn)
        return record.id

    def bump_version(
        self,
        candidate_id: str,
        *,
        actor: str,
        reason: str,
        downgrade_links: tuple[EvidenceLinkRecord, ...] = (),
        operation_id: str | None = None,
        preserve_verified: bool = False,
        conn: sqlite3.Connection | None = None,
    ) -> CandidateProfile:
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                return self.bump_version(
                    candidate_id, actor=actor, reason=reason,
                    downgrade_links=downgrade_links, operation_id=operation_id,
                    preserve_verified=preserve_verified, conn=own,
                )
        if operation_id:
            existing_version = self.repo.find_profile_version_by_operation(
                candidate_id, operation_id, conn=conn
            )
            if existing_version is not None:
                candidate = self.candidates.get(candidate_id)
                if candidate is None:
                    raise CandidateProvenanceError(f"Unknown candidate: {candidate_id}")
                return candidate
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            raise CandidateProvenanceError(f"Unknown candidate: {candidate_id}")
        if downgrade_links:
            candidate = _downgrade_linked_records(candidate, downgrade_links)
        updated = replace(candidate, version=candidate.version + 1, updated_at=utc_now())
        # Invalidation, revocation, profile version/report and document
        # invalidation commit in one transaction.
        self.audit.record(
            "candidate_validation_reports_invalidated",
            candidate_id=candidate_id,
            actor=actor,
            candidate_version=updated.version,
            metadata={"reason": reason, "operation_id": operation_id},
            operation_id=f"{operation_id}:reports-invalidated" if operation_id else None,
            conn=conn,
        )
        if downgrade_links:
            self.audit.record(
                "candidate_facts_revoked",
                candidate_id=candidate_id,
                actor=actor,
                candidate_version=updated.version,
                metadata={
                    "reason": reason,
                    "records": [
                        {"record_type": link.record_type, "record_id": link.record_id}
                        for link in downgrade_links
                    ],
                    "operation_id": operation_id,
                },
                operation_id=f"{operation_id}:facts-revoked" if operation_id else None,
                conn=conn,
            )
        self.repo.invalidate_reports(candidate_id, conn=conn)
        self._save_profile(
            updated, actor=actor, reason=reason,
            allow_verified=preserve_verified, event_type="candidate_profile_version",
            operation_id=operation_id, conn=conn,
        )
        DocumentRepository(self.db).invalidate_for_candidate_version(
            candidate_id, updated.version, conn=conn
        )
        return updated

    def import_json(self, path: str | Path, *, actor: str, reason: str) -> CandidateProfile:
        try:
            with Path(path).open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise CandidateProvenanceError("Imported candidate JSON must be an object.")
            candidate = candidate_from_dict(data)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise CandidateProvenanceError("Candidate import JSON is invalid.") from None
        candidate = _downgrade_imported_verification(candidate)
        self._save_profile(
            candidate, actor=actor, reason=reason,
            allow_verified=False, event_type="candidate_profile_imported",
        )
        return candidate

    def export_profile(self, candidate_id: str) -> dict[str, Any]:
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            raise CandidateProvenanceError(f"Unknown candidate: {candidate_id}")
        report = self.repo.latest_validation_report(candidate_id)
        evidence = self.repo.list_evidence(candidate_id)
        return {
            "schema_version": 1,
            "profile": candidate_to_dict(candidate),
            "validation_report": json.loads(report.report_json) if report else None,
            "evidence": [
                {
                    "id": item.id,
                    "evidence_type": item.evidence_type,
                    "source_label": item.source_label,
                    "relative_path": item.relative_path,
                    "content_hash": item.content_hash,
                    "mime_type": item.mime_type,
                    "size_bytes": item.size_bytes,
                    "reference_value": item.reference_value,
                    "captured_at": item.captured_at,
                    "deleted_at": item.deleted_at,
                }
                for item in evidence
            ],
        }


def _downgrade_imported_verification(candidate: CandidateProfile) -> CandidateProfile:
    """Imported assertions never enter as VERIFIED without a separate validation step."""
    def record(item):
        return replace(item, verification_status=VerificationStatus.UNVERIFIED)

    return replace(
        candidate,
        education=tuple(record(item) for item in candidate.education),
        employment=tuple(record(item) for item in candidate.employment),
        achievements=tuple(record(item) for item in candidate.achievements),
        skills=tuple(record(item) for item in candidate.skills),
        research=tuple(record(item) for item in candidate.research),
        immigration_profiles=tuple(record(item) for item in candidate.immigration_profiles),
        preferences=replace(
            candidate.preferences,
            salary_expectations=tuple(
                replace(item, verified=False) for item in candidate.preferences.salary_expectations
            ),
        ),
        verified_answers=tuple(
            replace(item, verified=False, review_required=True)
            for item in candidate.verified_answers
        ),
    )


class EvidenceService:
    def __init__(
        self,
        db: Database,
        evidence_root: str | Path,
        *,
        private_root: str | Path | None = None,
    ):
        if evidence_root is None:
            raise EvidenceValidationError("An approved evidence root is mandatory.")
        if private_root is not None:
            try:
                Path(evidence_root).expanduser().resolve().relative_to(
                    Path(private_root).expanduser().resolve()
                )
            except ValueError:
                raise EvidenceValidationError(
                    "Evidence root must be inside the private storage root."
                ) from None
        self.db = db
        self.storage = SensitiveStorage(evidence_root)
        self.repo = CandidateProvenanceRepository(db)
        self.candidates = CandidateRepository(db)
        self.provenance = CandidateProvenanceService(db)
        self.audit = CandidateAuditService(db)

    def ingest_file(
        self,
        candidate_id: str,
        source_path: str | Path,
        *,
        source_label: str | None = None,
    ) -> EvidenceRecord:
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            raise EvidenceValidationError("Unknown candidate for evidence ownership.")
        data, suffix, mime_type = _read_and_validate_evidence(source_path)
        content_hash = hashlib.sha256(data).hexdigest()
        existing = self.repo.find_evidence(candidate_id, content_hash, "stored_artifact")
        if existing is not None:
            if existing.deleted_at is not None:
                raise EvidenceValidationError(
                    "Identical evidence bytes were previously deleted. The current "
                    "schema cannot safely create a second usable evidence record for "
                    "the same candidate/content/type; use a distinct artifact or "
                    "perform a deliberate evidence-recovery procedure."
                )
            return existing
        relative_path = f"objects/{content_hash[:2]}/{content_hash}{suffix}"
        created = False
        try:
            created = self.storage.secure_write(relative_path, data, max_bytes=MAX_EVIDENCE_BYTES)
            record = EvidenceRecord(
                id=new_id("evidence"),
                candidate_id=candidate_id,
                evidence_type="stored_artifact",
                source_label=Path(source_label).name if source_label else Path(source_path).name,
                relative_path=relative_path,
                content_hash=content_hash,
                mime_type=mime_type,
                size_bytes=len(data),
                reference_value=None,
                captured_at=utc_now(),
                deleted_at=None,
                created_at=utc_now(),
            )
            try:
                self.repo.insert_evidence(record)
            except sqlite3.IntegrityError:
                existing = self.repo.find_evidence(candidate_id, content_hash, "stored_artifact")
                if existing is not None:
                    if existing.deleted_at is not None:
                        raise EvidenceValidationError(
                            "Identical evidence bytes were previously deleted and "
                            "cannot be safely re-ingested under the current schema."
                        ) from None
                    return existing
                raise
            self.audit.record(
                "evidence_ingested",
                candidate_id=candidate_id,
                actor="system",
                candidate_version=candidate.version,
                metadata={
                    "evidence_id": record.id,
                    "evidence_type": record.evidence_type,
                    "content_hash": record.content_hash,
                },
            )
            return record
        except Exception:
            if created:
                try:
                    self.storage.secure_delete(relative_path)
                except SensitiveStorageError:
                    pass
            raise

    def ingest_reference(
        self,
        candidate_id: str,
        evidence_type: str,
        reference_value: str,
        *,
        source_label: str | None = None,
    ) -> EvidenceRecord:
        if evidence_type not in {"external_url", "free_text_reference"}:
            raise EvidenceValidationError("Reference evidence must be external_url or free_text_reference.")
        if not reference_value or not reference_value.strip():
            raise EvidenceValidationError("Evidence reference must not be empty.")
        if len(reference_value) > MAX_REFERENCE_CHARS:
            raise EvidenceValidationError("Evidence reference exceeds the size limit.")
        if self.candidates.get(candidate_id) is None:
            raise EvidenceValidationError("Unknown candidate for evidence ownership.")
        content_hash = hashlib.sha256(reference_value.encode("utf-8")).hexdigest()
        existing = self.repo.find_evidence(candidate_id, content_hash, evidence_type)
        if existing is not None:
            return existing
        record = EvidenceRecord(
            id=new_id("evidence"),
            candidate_id=candidate_id,
            evidence_type=evidence_type,
            source_label=Path(source_label).name if source_label else "reference",
            relative_path=None,
            content_hash=content_hash,
            mime_type=None,
            size_bytes=None,
            reference_value=reference_value,
            captured_at=utc_now(),
            deleted_at=None,
            created_at=utc_now(),
        )
        try:
            self.repo.insert_evidence(record)
        except sqlite3.IntegrityError:
            existing = self.repo.find_evidence(candidate_id, content_hash, evidence_type)
            if existing is not None:
                return existing
            raise
        self.audit.record(
            "evidence_ingested",
            candidate_id=candidate_id,
            actor="system",
            candidate_version=(self.candidates.get(candidate_id) or CandidateProfile(id="", version=0)).version,
            metadata={
                "evidence_id": record.id,
                "evidence_type": record.evidence_type,
                "content_hash": record.content_hash,
            },
        )
        return record

    def read_evidence(self, candidate_id: str, evidence_id: str) -> bytes | str:
        record = self.repo.get_evidence(candidate_id, evidence_id)
        if record is None or record.deleted_at is not None:
            raise EvidenceValidationError("Evidence is unavailable or not owned by this candidate.")
        if record.evidence_type == "stored_artifact":
            if record.relative_path is None:
                raise EvidenceIntegrityError("Stored evidence has no safe relative path.")
            return self.storage.secure_read(record.relative_path, record.content_hash)
        if record.reference_value is None:
            raise EvidenceIntegrityError("Reference evidence has no value.")
        return record.reference_value

    def valid_field_evidence_ids(
        self,
        candidate_id: str,
        record_type: str,
        record_id: str,
        field_name: str,
    ) -> tuple[str, ...]:
        if record_type not in _FIELD_TYPES or field_name not in _FIELD_TYPES[record_type]:
            return ()
        ids: list[str] = []
        for link in self.repo.list_links_for_record(candidate_id, record_type, record_id):
            try:
                linked_field = _normalize_field_key(record_type, link.fact_key)
            except EvidenceValidationError:
                continue
            if linked_field != field_name or not link.reviewed_at or not link.reviewed_by:
                continue
            evidence = self.repo.get_evidence(candidate_id, link.evidence_id)
            if evidence is None or evidence.deleted_at is not None:
                continue
            if evidence.evidence_type != "stored_artifact":
                continue
            if self.verify_evidence(candidate_id, evidence.id):
                ids.append(evidence.id)
        return tuple(dict.fromkeys(ids))

    def verify_field(
        self,
        candidate_id: str,
        record_type: str,
        record_id: str,
        field_name: str,
        evidence_id: str,
        *,
        actor: str,
        reason: str,
    ) -> EvidenceLinkRecord:
        if record_type not in _FIELD_TYPES or field_name not in _FIELD_TYPES[record_type]:
            raise EvidenceValidationError("Unsupported field-level evidence target.")
        candidate = self.candidates.get(candidate_id)
        if candidate is None or not _candidate_has_record(candidate, record_type, record_id):
            raise EvidenceValidationError("Field target does not belong to the candidate.")
        link = None
        for item in self.repo.list_links_for_record(candidate_id, record_type, record_id):
            if item.evidence_id != evidence_id:
                continue
            try:
                if _normalize_field_key(record_type, item.fact_key) == field_name:
                    link = item
                    break
            except EvidenceValidationError:
                continue
        if link is None:
            raise EvidenceValidationError("Field evidence link does not exist.")
        if not self.verify_evidence(candidate_id, evidence_id):
            raise EvidenceIntegrityError("Field evidence failed its integrity check.")
        with self.db.transaction(immediate=True) as conn:
            self.repo.mark_link_reviewed(link.id, actor=actor, conn=conn)
            self.audit.record(
                "evidence_field_verified",
                candidate_id=candidate_id,
                actor=actor,
                candidate_version=candidate.version,
                metadata={
                    "evidence_id": evidence_id,
                    "record_type": record_type,
                    "record_id": record_id,
                    "field_name": field_name,
                    "reason": reason,
                },
                conn=conn,
            )
            self.invalidate_for_evidence_change(
                candidate_id,
                reason=f"Field evidence verified: {field_name}",
                actor=actor,
                conn=conn,
            )
        return link

    def verify_evidence(self, candidate_id: str, evidence_id: str) -> bool:
        record = self.repo.get_evidence(candidate_id, evidence_id)
        if record is None or record.deleted_at is not None or record.evidence_type != "stored_artifact":
            return False
        try:
            self.read_evidence(candidate_id, evidence_id)
            return True
        except (EvidenceIntegrityError, EvidenceValidationError, SensitiveStorageError):
            return False

    def has_structured_evidence(self, candidate_id: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM candidate_evidence WHERE candidate_id = ? LIMIT 1",
                (candidate_id,),
            ).fetchone()
        return row is not None

    def valid_evidence_ids(
        self,
        candidate_id: str,
        record_type: str,
        record_id: str,
    ) -> tuple[str, ...]:
        """Return valid, candidate-owned, integrity-checked evidence IDs."""
        if record_type not in _RECORD_TYPES:
            return ()
        ids: list[str] = []
        for link in self.repo.list_links_for_record(candidate_id, record_type, record_id):
            if link.candidate_id != candidate_id:
                continue
            evidence = self.repo.get_evidence(candidate_id, link.evidence_id)
            if evidence is None or evidence.deleted_at is not None:
                continue
            if evidence.evidence_type != "stored_artifact":
                continue
            if self.verify_evidence(candidate_id, evidence.id):
                ids.append(evidence.id)
        return tuple(dict.fromkeys(ids))

    def link_evidence(
        self,
        candidate_id: str,
        evidence_id: str,
        record_type: str,
        record_id: str,
        *,
        fact_key: str | None = None,
    ) -> EvidenceLinkRecord:
        if record_type not in _RECORD_TYPES:
            raise EvidenceValidationError("Unsupported evidence link record type.")
        if fact_key:
            fact_key = _normalize_field_key(record_type, fact_key)
        evidence = self.repo.get_evidence(candidate_id, evidence_id)
        if evidence is None or evidence.deleted_at is not None:
            raise EvidenceValidationError("Evidence is unavailable or not owned by this candidate.")
        if evidence.evidence_type != "stored_artifact" or not self.verify_evidence(candidate_id, evidence_id):
            raise EvidenceIntegrityError("Evidence failed its artifact integrity check.")
        candidate = self.candidates.get(candidate_id)
        if candidate is None or not _candidate_has_record(candidate, record_type, record_id):
            raise EvidenceValidationError("Evidence link does not belong to a candidate record.")
        link = EvidenceLinkRecord(
            id=new_id("evidence_link"),
            evidence_id=evidence_id,
            candidate_id=candidate_id,
            record_type=record_type,
            record_id=record_id,
            fact_key=fact_key,
            created_at=utc_now(),
        )
        existing = self.repo.list_links(candidate_id, evidence_id)
        for item in existing:
            if (item.record_type, item.record_id, item.fact_key or None) == (record_type, record_id, fact_key):
                return item
        candidate = self.candidates.get(candidate_id)
        with self.db.transaction(immediate=True) as conn:
            self.repo.insert_link(link, conn=conn)
            self.audit.record(
                "evidence_linked",
                candidate_id=candidate_id,
                actor="system",
                candidate_version=candidate.version if candidate else 0,
                metadata={
                    "evidence_id": evidence_id,
                    "record_type": record_type,
                    "record_id": record_id,
                    "fact_key": fact_key,
                },
                conn=conn,
            )
            self.invalidate_for_evidence_change(
                candidate_id, reason="Evidence link changed", conn=conn
            )
        return link

    def unlink_evidence(
        self,
        candidate_id: str,
        record_type: str,
        record_id: str,
        *,
        evidence_id: str | None = None,
        field_name: str | None = None,
        actor: str,
        reason: str,
    ) -> None:
        links = [
            link for link in self.repo.list_links_for_record(candidate_id, record_type, record_id)
            if (evidence_id is None or link.evidence_id == evidence_id)
            and (field_name is None or _normalize_field_key(record_type, link.fact_key) == field_name)
        ]
        if not links:
            raise EvidenceValidationError("Evidence link was not found.")
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            raise EvidenceValidationError("Unknown candidate for unlink.")
        with self.db.transaction(immediate=True) as conn:
            for link in links:
                self.repo.delete_link(link.id, conn=conn)
                self.audit.record(
                    "evidence_unlinked",
                    candidate_id=candidate_id,
                    actor=actor,
                    candidate_version=candidate.version,
                    metadata={
                        "evidence_id": link.evidence_id,
                        "record_type": record_type,
                        "record_id": record_id,
                        "fact_key": link.fact_key,
                        "reason": reason,
                    },
                    conn=conn,
                )
            self.invalidate_for_evidence_change(
                candidate_id, reason="Evidence unlinked", actor=actor, conn=conn
            )

    def verify_record(
        self,
        candidate_id: str,
        record_type: str,
        record_id: str,
        *,
        actor: str,
        reason: str,
    ) -> CandidateProfile:
        if record_type not in _RECORD_TYPES:
            raise EvidenceValidationError("Unsupported verification record type.")
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            raise EvidenceValidationError("Unknown candidate for verification.")
        if not _candidate_has_record(candidate, record_type, record_id):
            raise EvidenceValidationError("Verification target does not belong to the candidate.")
        links = [
            link for link in self.repo.list_links_for_record(candidate_id, record_type, record_id)
            if not link.fact_key
        ]
        stored_evidence = [
            self.repo.get_evidence(candidate_id, link.evidence_id)
            for link in links
        ]
        stored_evidence = [
            item for item in stored_evidence
            if item is not None and item.deleted_at is None and item.evidence_type == "stored_artifact"
        ]
        if not stored_evidence:
            raise EvidenceValidationError(
                "Verification requires at least one linked, stored evidence artifact."
            )
        for evidence in stored_evidence:
            if not self.verify_evidence(candidate_id, evidence.id):
                raise EvidenceIntegrityError("Verification evidence failed its integrity check.")
        updated = _set_record_verified(candidate, record_type, record_id)
        updated = replace(updated, version=candidate.version + 1, updated_at=utc_now())
        operation_id = new_id("verification")
        with self.db.transaction(immediate=True) as conn:
            self.provenance.audit.record(
                "candidate_validation_reports_invalidated",
                candidate_id=candidate_id,
                actor=actor,
                candidate_version=updated.version,
                metadata={"reason": reason, "operation_id": operation_id},
                operation_id=f"{operation_id}:reports-invalidated",
                conn=conn,
            )
            self.provenance.repo.invalidate_reports(candidate_id, conn=conn)
            self.provenance._save_verified_profile(
                updated,
                actor=actor,
                reason=reason,
                metadata={"record_type": record_type, "record_id": record_id},
                operation_id=operation_id,
                conn=conn,
            )
            DocumentRepository(self.db).invalidate_for_candidate_version(
                candidate_id, updated.version, conn=conn
            )
        return updated

    def delete_evidence(self, candidate_id: str, evidence_id: str, *, actor: str, reason: str) -> None:
        evidence = self.repo.get_evidence(candidate_id, evidence_id)
        if evidence is None:
            raise EvidenceValidationError("Evidence not found for this candidate.")
        with self.db.transaction(immediate=True) as conn:
            deletion = self.repo.request_deletion(
                EvidenceDeletionRecord(
                    id=new_id("evidence_deletion"),
                    candidate_id=candidate_id,
                    evidence_id=evidence_id,
                    relative_path=evidence.relative_path,
                    content_hash=evidence.content_hash,
                    status="requested",
                    reason=reason,
                    actor=actor,
                    requested_at=utc_now(),
                    invalidated_at=None,
                    artifact_deleted_at=None,
                    completed_at=None,
                    last_error=None,
                ),
                conn=conn,
            )
            self.repo.mark_evidence_deleted(candidate_id, evidence_id, conn=conn)
            self.audit.record(
                "evidence_deletion_requested",
                candidate_id=candidate_id,
                actor=actor,
                candidate_version=(self.candidates.get(candidate_id) or CandidateProfile(id="", version=0)).version,
                metadata={"evidence_id": evidence_id, "content_hash": evidence.content_hash},
                operation_id=f"{deletion.id}:requested",
                conn=conn,
            )
        self._advance_deletion(deletion)

    def reconcile_deletions(self) -> int:
        completed = 0
        for deletion in self.repo.list_pending_deletions():
            try:
                self._advance_deletion(deletion)
                current = self.repo.get_deletion(deletion.candidate_id, deletion.evidence_id)
                if current is not None and current.status == "completed":
                    completed += 1
            except Exception:
                # Leave the durable intent/state for the next reconciliation.
                continue
        return completed

    def _advance_deletion(self, deletion: EvidenceDeletionRecord) -> None:
        current = self.repo.get_deletion(deletion.candidate_id, deletion.evidence_id) or deletion
        if current.status in {"requested", "failed"}:
            self.repo.mark_evidence_deleted(current.candidate_id, current.evidence_id)
            existing_version = self.repo.find_profile_version_by_operation(
                current.candidate_id, current.id
            )
            if existing_version is None:
                try:
                    links = tuple(self.repo.list_links(current.candidate_id, current.evidence_id))
                    updated = self.invalidate_for_evidence_change(
                        current.candidate_id,
                        reason=current.reason or "evidence deletion",
                        actor=current.actor,
                        downgrade_links=links,
                        operation_id=current.id,
                    )
                    invalidation_version = updated.version
                except Exception as exc:
                    self.repo.update_deletion(current.id, status="failed", last_error=type(exc).__name__)
                    raise
            else:
                invalidation_version = existing_version.version
            self.repo.update_deletion(
                current.id,
                status="invalidated",
                invalidated_at=utc_now(),
                invalidation_version=invalidation_version,
            )
            current = self.repo.get_deletion(current.candidate_id, current.evidence_id) or current

        if current.status == "invalidated":
            if current.relative_path and self.repo.artifact_referenced(
                current.relative_path, excluding_evidence_id=current.evidence_id
            ):
                self.repo.update_deletion(
                    current.id, status="artifact_deleted", artifact_deleted_at=utc_now()
                )
            else:
                try:
                    if current.relative_path:
                        self.storage.secure_delete(current.relative_path)
                except Exception as exc:
                    self.repo.update_deletion(current.id, status="failed", last_error=type(exc).__name__)
                    raise
                self.repo.update_deletion(
                    current.id, status="artifact_deleted", artifact_deleted_at=utc_now()
                )
            current = self.repo.get_deletion(current.candidate_id, current.evidence_id) or current

        if current.status == "artifact_deleted":
            with self.db.transaction(immediate=True) as conn:
                self.repo.update_deletion(
                    current.id, status="completed", completed_at=utc_now(), conn=conn
                )
                self.audit.record(
                    "evidence_deleted",
                    candidate_id=current.candidate_id,
                    actor=current.actor,
                    candidate_version=(self.candidates.get(current.candidate_id) or CandidateProfile(id="", version=0)).version,
                    metadata={"evidence_id": current.evidence_id, "content_hash": current.content_hash},
                    operation_id=f"{current.id}:completed",
                    conn=conn,
                )

    def invalidate_for_evidence_change(
        self,
        candidate_id: str,
        *,
        reason: str,
        actor: str = "system",
        downgrade_links: tuple[EvidenceLinkRecord, ...] = (),
        operation_id: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> CandidateProfile:
        return self.provenance.bump_version(
            candidate_id, actor=actor, reason=reason,
            downgrade_links=downgrade_links, operation_id=operation_id,
            preserve_verified=True, conn=conn,
        )


def _set_record_verified(candidate: CandidateProfile, record_type: str, record_id: str) -> CandidateProfile:
    def verify(items):
        return tuple(
            replace(item, verification_status=VerificationStatus.VERIFIED)
            if item.id == record_id else item
            for item in items
        )

    answers = tuple(
        replace(item, verified=True, review_required=False)
        if record_type == "answer" and item.id == record_id else item
        for item in candidate.verified_answers
    )
    return replace(
        candidate,
        education=verify(candidate.education) if record_type == "education" else candidate.education,
        employment=verify(candidate.employment) if record_type == "employment" else candidate.employment,
        achievements=verify(candidate.achievements) if record_type == "achievement" else candidate.achievements,
        skills=verify(candidate.skills) if record_type == "skill" else candidate.skills,
        research=verify(candidate.research) if record_type == "research" else candidate.research,
        immigration_profiles=verify(candidate.immigration_profiles) if record_type == "immigration" else candidate.immigration_profiles,
        verified_answers=answers,
    )


def _downgrade_linked_records(
    candidate: CandidateProfile,
    links: tuple[EvidenceLinkRecord, ...],
) -> CandidateProfile:
    if not links:
        return candidate
    linked = {
        (link.record_type, link.record_id)
        for link in links
        if not link.fact_key
    }

    def downgrade(items, record_type: str):
        return tuple(
            replace(item, verification_status=VerificationStatus.UNVERIFIED)
            if (record_type, item.id) in linked
            else item
            for item in items
        )

    answers = tuple(
        replace(item, verified=False, review_required=True)
        if ("answer", item.id) in linked else item
        for item in candidate.verified_answers
    )
    return replace(
        candidate,
        education=downgrade(candidate.education, "education"),
        employment=downgrade(candidate.employment, "employment"),
        achievements=downgrade(candidate.achievements, "achievement"),
        skills=downgrade(candidate.skills, "skill"),
        research=downgrade(candidate.research, "research"),
        immigration_profiles=downgrade(candidate.immigration_profiles, "immigration"),
        verified_answers=answers,
    )


def _candidate_has_record(candidate: CandidateProfile, record_type: str, record_id: str) -> bool:
    collections = {
        "education": candidate.education,
        "employment": candidate.employment,
        "achievement": candidate.achievements,
        "skill": candidate.skills,
        "research": candidate.research,
        "immigration": candidate.immigration_profiles,
        "answer": candidate.verified_answers,
    }
    return any(item.id == record_id for item in collections[record_type])


def _read_and_validate_evidence(source_path: str | Path) -> tuple[bytes, str, str]:
    path = Path(source_path)
    suffix = path.suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise EvidenceValidationError("Evidence file type is not allowed.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise EvidenceValidationError("Evidence source is missing, unreadable, or a symlink.") from None
    try:
        info = os.fstat(fd)
        if not __import__("stat").S_ISREG(info.st_mode):
            raise EvidenceValidationError("Evidence source must be a regular file.")
        if info.st_size > MAX_EVIDENCE_BYTES:
            raise EvidenceValidationError("Evidence file exceeds the size limit.")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        os.close(fd)
    if len(data) > MAX_EVIDENCE_BYTES:
        raise EvidenceValidationError("Evidence file exceeds the size limit.")
    if suffix == ".pdf" and not data.startswith(b"%PDF-"):
        raise EvidenceValidationError("PDF evidence has an invalid signature.")
    if suffix == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise EvidenceValidationError("PNG evidence has an invalid signature.")
    if suffix in {".jpg", ".jpeg"} and not data.startswith(b"\xff\xd8\xff"):
        raise EvidenceValidationError("JPEG evidence has an invalid signature.")
    if suffix in {".txt", ".md"}:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise EvidenceValidationError("Text evidence must be UTF-8.") from None
    mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return data, suffix, mime_type
