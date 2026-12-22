"""Shared helpers for local candidate onboarding scripts.

These scripts are deliberately not part of the application CLI. They use the
same configuration, database and evidence APIs as the application, and do not
apply migrations or import synthetic fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat
from typing import Any

from job_agent.candidate import (
    CandidateProvenanceRepository,
    CandidateValidationReport,
    EvidenceService,
)
from job_agent.config import ConfigError, ProjectConfig, load_project_config
from job_agent.database import Database
from job_agent.fixtures import load_candidate
from job_agent.models import CandidateProfile


DEFAULT_CANDIDATE_ID = "cand_real_001"
DEFAULT_PROFILE_PATH = (
    Path.home() / "Library" / "Application Support"
    / "job-application-agent" / "candidate" / "real_candidate.json"
)


class OnboardingError(RuntimeError):
    """A safe, user-facing onboarding failure."""


@dataclass(frozen=True)
class OnboardingContext:
    project_root: Path
    config: ProjectConfig
    db: Database
    evidence_root: Path
    evidence: EvidenceService | None = None


def project_root() -> Path:
    """Resolve the project root; tests may isolate this with an env override."""
    override = os.environ.get("JOB_AGENT_PROJECT_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def load_context(*, require_database: bool = True) -> OnboardingContext:
    root = project_root()
    config = load_project_config(root)
    db_path = config.settings.paths.database_path
    if require_database and not db_path.exists():
        raise OnboardingError(
            f"Database file does not exist: {db_path}. "
            "Do not create it implicitly; initialize the configured database "
            "through the normal project setup first."
        )
    db = Database(db_path)
    evidence_root = config.settings.paths.evidence_dir
    return OnboardingContext(
        project_root=root,
        config=config,
        db=db,
        evidence_root=evidence_root,
    )


def open_evidence(context: OnboardingContext) -> EvidenceService:
    """Create the evidence service only after migration checks pass."""
    return EvidenceService(
        context.db,
        context.evidence_root,
        private_root=context.config.settings.paths.private_dir,
    )


def require_migration_012(db: Database) -> None:
    """Fail closed unless the field-level evidence columns exist.

    This is a schema check only. It never runs migrations or init-db.
    """
    with db.connect() as conn:
        rows = conn.execute("PRAGMA table_info(candidate_evidence_links)").fetchall()
    columns = {row["name"] for row in rows}
    missing = {"reviewed_at", "reviewed_by"} - columns
    if missing:
        raise OnboardingError(
            "Phase 6.4 migration 012 is missing "
            "(candidate_evidence_links.reviewed_at/reviewed_by). "
            "Back up the database, stop writers, and apply migration 012 "
            "manually through the project's normal `init-db` process. "
            "This script will not run init-db or alter migrations."
        )


def ensure_private_parent(path: Path) -> None:
    """Create the parent directory for a profile with restrictive permissions."""
    parent = path.expanduser().resolve().parent
    if parent.exists():
        if parent == DEFAULT_PROFILE_PATH.parent and os.name == "posix":
            try:
                os.chmod(parent, stat.S_IRWXU)
            except OSError:
                pass
        return
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        try:
            os.chmod(parent, stat.S_IRWXU)
        except OSError:
            # Permission tightening is best-effort on unsupported filesystems.
            pass


def load_profile(path: str | Path) -> CandidateProfile:
    try:
        return load_candidate(path)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise OnboardingError("Candidate JSON is invalid or unreadable.") from None


def redact_text(text: str, profile: CandidateProfile | None) -> str:
    if profile is None:
        return text
    values = [
        profile.identity.full_name,
        profile.identity.email,
        profile.identity.phone,
        profile.identity.preferred_name,
    ]
    redacted = text
    for value in sorted({value for value in values if value}, key=len, reverse=True):
        redacted = redacted.replace(value, "[redacted]")
    return redacted


def issue_text(report: CandidateValidationReport, profile: CandidateProfile) -> list[str]:
    return [
        f"{issue.code}: {redact_text(issue.message, profile)}"
        for issue in report.issues
    ]


def candidate_counts(profile: CandidateProfile) -> dict[str, int]:
    return {
        "education": len(profile.education),
        "employment": len(profile.employment),
        "achievements": len(profile.achievements),
        "skills": len(profile.skills),
        "research": len(profile.research),
    }


def find_email_conflict(db: Database, email: str, *, exclude_id: str) -> str | None:
    """Return another candidate ID using this email, if any."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id FROM candidate_profile WHERE lower(email) = lower(?) AND id <> ? LIMIT 1",
            (email, exclude_id),
        ).fetchone()
    return row["id"] if row else None


def records_for(candidate: CandidateProfile, record_type: str):
    mapping = {
        "education": candidate.education,
        "employment": candidate.employment,
        "achievement": candidate.achievements,
        "skill": candidate.skills,
        "research": candidate.research,
        "immigration": candidate.immigration_profiles,
        "answer": candidate.verified_answers,
    }
    return mapping.get(record_type, ())


def find_record(candidate: CandidateProfile, record_type: str, record_id: str):
    for item in records_for(candidate, record_type):
        if item.id == record_id:
            return item
    return None


def safe_metadata(evidence) -> dict[str, Any]:
    """Return evidence metadata without content or absolute paths."""
    return {
        "id": evidence.id,
        "evidence_type": evidence.evidence_type,
        "source_label": evidence.source_label,
        "mime_type": evidence.mime_type,
        "size_bytes": evidence.size_bytes,
        "content_hash": evidence.content_hash,
        "captured_at": evidence.captured_at,
        "deleted_at": evidence.deleted_at,
    }
