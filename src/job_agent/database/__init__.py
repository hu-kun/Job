"""Database connection, migrations, protocols, and SQLite repositories."""

from .connection import Database
from .migrations import MigrationError, apply_migrations, discover_migrations
from .repositories import (
    ApplicationAnswerRepository,
    ApplicationRepository,
    AuditRepository,
    CandidateRepository,
    DocumentRepository,
    EmailRepository,
    EmployerAccountRepository,
    JobRepository,
    JobRequirementExtractionRepository,
    JobScoreRepository,
    SubmissionPermissionRepository,
    WorkflowEventRepository,
)

__all__ = [
    "Database",
    "MigrationError",
    "apply_migrations",
    "discover_migrations",
    "CandidateRepository",
    "JobRepository",
    "JobRequirementExtractionRepository",
    "JobScoreRepository",
    "ApplicationRepository",
    "DocumentRepository",
    "ApplicationAnswerRepository",
    "AuditRepository",
    "SubmissionPermissionRepository",
    "WorkflowEventRepository",
    "EmployerAccountRepository",
    "EmailRepository",
]
