"""Persistent workflow state transitions for applications."""

from __future__ import annotations

from ..models import ApplicationStatus


class InvalidTransition(ValueError):
    pass


TRANSITIONS: dict[ApplicationStatus, frozenset[ApplicationStatus]] = {
    ApplicationStatus.DISCOVERED: frozenset({
        ApplicationStatus.SCREENED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.FAILED,
    }),
    ApplicationStatus.SCREENED: frozenset({
        ApplicationStatus.QUALIFIED,
        ApplicationStatus.REVIEW_REQUIRED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.FAILED,
    }),
    ApplicationStatus.QUALIFIED: frozenset({
        ApplicationStatus.TAILORED,
        ApplicationStatus.REVIEW_REQUIRED,
        ApplicationStatus.FAILED,
    }),
    ApplicationStatus.TAILORED: frozenset({
        ApplicationStatus.READY,
        ApplicationStatus.REVIEW_REQUIRED,
        ApplicationStatus.FAILED,
    }),
    ApplicationStatus.READY: frozenset({
        ApplicationStatus.APPLYING,
        ApplicationStatus.REVIEW_REQUIRED,
        ApplicationStatus.FAILED,
    }),
    ApplicationStatus.REVIEW_REQUIRED: frozenset({
        ApplicationStatus.QUALIFIED,
        ApplicationStatus.READY,
        ApplicationStatus.APPLYING,
        ApplicationStatus.FAILED,
        ApplicationStatus.WITHDRAWN,
    }),
    ApplicationStatus.APPLYING: frozenset({
        ApplicationStatus.SUBMITTED,
        ApplicationStatus.REVIEW_REQUIRED,
        ApplicationStatus.FAILED,
    }),
    ApplicationStatus.SUBMITTED: frozenset({
        ApplicationStatus.ACKNOWLEDGED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.WITHDRAWN,
        ApplicationStatus.CLOSED,
    }),
    ApplicationStatus.ACKNOWLEDGED: frozenset({
        ApplicationStatus.INTERVIEWING,
        ApplicationStatus.REJECTED,
        ApplicationStatus.WITHDRAWN,
        ApplicationStatus.CLOSED,
    }),
    ApplicationStatus.INTERVIEWING: frozenset({
        ApplicationStatus.OFFERED,
        ApplicationStatus.REJECTED,
        ApplicationStatus.WITHDRAWN,
        ApplicationStatus.CLOSED,
    }),
    ApplicationStatus.OFFERED: frozenset({
        ApplicationStatus.CLOSED,
        ApplicationStatus.REJECTED,
    }),
    ApplicationStatus.REJECTED: frozenset({ApplicationStatus.CLOSED}),
    ApplicationStatus.FAILED: frozenset({
        ApplicationStatus.REVIEW_REQUIRED,
        ApplicationStatus.QUALIFIED,
        ApplicationStatus.CLOSED,
    }),
    ApplicationStatus.WITHDRAWN: frozenset({ApplicationStatus.CLOSED}),
    ApplicationStatus.CLOSED: frozenset(),
}


def can_transition(current: ApplicationStatus, target: ApplicationStatus) -> bool:
    return target in TRANSITIONS[current]


def require_transition(current: ApplicationStatus, target: ApplicationStatus) -> None:
    if not can_transition(current, target):
        raise InvalidTransition(f"Cannot move application from {current.value} to {target.value}")
