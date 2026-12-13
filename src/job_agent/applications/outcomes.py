"""Deterministic mapping from browser/submission outcomes to application states.

Browser automation is not implemented yet. This module defines the safety
contract that the future browser layer must call: only a confirmed submission
may produce SUBMITTED. CAPTCHA, login, OTP, and verification failures require
human handoff or failure, never a false success.
"""

from __future__ import annotations

from enum import Enum

from ..models import ApplicationStatus


class SubmissionOutcome(str, Enum):
    SUBMITTED = "submitted"
    FAILED = "failed"
    CAPTCHA = "captcha"
    LOGIN_REQUIRED = "login_required"
    OTP_REQUIRED = "otp_required"
    VERIFICATION_FAILED = "verification_failed"
    TIMEOUT = "timeout"


class SubmissionProtectionError(RuntimeError):
    """Raised when code tries to bypass the verified submission path."""


def status_for_submission_outcome(outcome: SubmissionOutcome) -> ApplicationStatus:
    if outcome is SubmissionOutcome.SUBMITTED:
        return ApplicationStatus.SUBMITTED
    if outcome in {
        SubmissionOutcome.CAPTCHA,
        SubmissionOutcome.LOGIN_REQUIRED,
        SubmissionOutcome.OTP_REQUIRED,
    }:
        return ApplicationStatus.REVIEW_REQUIRED
    return ApplicationStatus.FAILED


def is_confirmed_submission(outcome: SubmissionOutcome) -> bool:
    return outcome is SubmissionOutcome.SUBMITTED
