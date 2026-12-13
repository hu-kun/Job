"""Application workflow state."""

from .outcomes import (
    SubmissionOutcome,
    SubmissionProtectionError,
    is_confirmed_submission,
    status_for_submission_outcome,
)
from .state_machine import InvalidTransition, TRANSITIONS, can_transition, require_transition

__all__ = [
    "InvalidTransition",
    "TRANSITIONS",
    "can_transition",
    "require_transition",
    "SubmissionOutcome",
    "SubmissionProtectionError",
    "is_confirmed_submission",
    "status_for_submission_outcome",
]
