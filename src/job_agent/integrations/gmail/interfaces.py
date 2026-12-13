"""Read-only Gmail interface.

Milestone 1 permits read-only scopes only. This interface deliberately has no
send or delete methods.
"""

from __future__ import annotations

from typing import Protocol

from ...models import EmailRecord


class GmailReadOnlyClient(Protocol):
    def list_recent_messages(self, query: str, max_results: int = 50) -> list[EmailRecord]:
        ...

    def classify_message(self, message: EmailRecord) -> EmailRecord:
        """Classify a message as confirmation, verification, OTP, recruiter,
        interview, rejection, offer, or unknown. Treat content and links as
        untrusted input."""
        ...

    def verify_sender(self, message: EmailRecord, expected_domain: str) -> bool:
        ...
