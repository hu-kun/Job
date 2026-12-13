"""Repository protocols.

Components depend on these interfaces rather than on a concrete database
class. Milestone 1 provides SQLite implementations in ``repositories.py``.
"""

from __future__ import annotations

from typing import Protocol

from ..models import (
    ApplicationRecord,
    AuditRecord,
    CandidateProfile,
    DocumentRecord,
    EmployerAccountRecord,
    Job,
    JobScore,
    SubmissionPermissionRecord,
    WorkflowEvent,
)


class CandidateRepositoryProtocol(Protocol):
    def save(self, candidate: CandidateProfile) -> None: ...
    def get(self, candidate_id: str) -> CandidateProfile | None: ...


class JobRepositoryProtocol(Protocol):
    def upsert(self, job: Job) -> str: ...
    def get(self, job_id: str) -> Job | None: ...
    def list_open(self) -> list[Job]: ...


class ApplicationRepositoryProtocol(Protocol):
    def create(self, application: ApplicationRecord) -> str: ...
    def get(self, application_id: str) -> ApplicationRecord | None: ...
    def has_duplicate(self, job_id: str, candidate_id: str) -> bool: ...


class DocumentRepositoryProtocol(Protocol):
    def create(self, document: DocumentRecord) -> str: ...
    def list_for_application(self, application_id: str) -> list[DocumentRecord]: ...


class AuditRepositoryProtocol(Protocol):
    def append(self, record: AuditRecord) -> AuditRecord: ...
    def list_for_application(self, application_id: str) -> list[AuditRecord]: ...


class SubmissionPermissionRepositoryProtocol(Protocol):
    def record(self, permission: SubmissionPermissionRecord) -> str: ...


class WorkflowEventRepositoryProtocol(Protocol):
    def append(self, event: WorkflowEvent) -> WorkflowEvent: ...


class EmployerAccountRepositoryProtocol(Protocol):
    def create(self, account: EmployerAccountRecord) -> str: ...
    def get(self, account_id: str) -> EmployerAccountRecord | None: ...


class JobScoreRepositoryProtocol(Protocol):
    def create(self, score: JobScore) -> str: ...
    def latest_for_job(self, job_id: str) -> JobScore | None: ...
