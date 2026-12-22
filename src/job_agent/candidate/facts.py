"""CV-primary candidate fact selection.

Imported CV facts are stored as USER_PROVIDED_UNVERIFIED. They are usable for
matching and application preparation without independent evidence. VERIFIED
facts remain usable; VERIFIED facts missing their required evidence are not.
Conflicted facts are excluded. AI suggestions are not candidate facts and are
never read here.
"""

from __future__ import annotations

from ..models import CandidateProfile, VerificationStatus
from .validation import CandidateKnowledgeBaseValidator

_RECORD_TYPES = {"education", "employment", "achievement", "skill", "research"}


def is_usable_cv_record(
    candidate: CandidateProfile,
    record_type: str,
    record,
    *,
    validation_report=None,
) -> bool:
    if record_type not in _RECORD_TYPES:
        return False
    status = getattr(record, "verification_status", None)
    if status not in {VerificationStatus.UNVERIFIED, VerificationStatus.VERIFIED}:
        return False
    if status is VerificationStatus.VERIFIED and not getattr(record, "evidence", None):
        return False
    report = validation_report or CandidateKnowledgeBaseValidator().validate(candidate)
    prefix = f"{record_type}:{record.id}:"
    if any(fact_id.startswith(prefix) for fact_id in report.conflicted_fact_ids):
        return False
    return True


def usable_cv_records(candidate: CandidateProfile, record_type: str, records):
    report = CandidateKnowledgeBaseValidator().validate(candidate)
    return tuple(
        item for item in records
        if is_usable_cv_record(
            candidate, record_type, item, validation_report=report
        )
    )
