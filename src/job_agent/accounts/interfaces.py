"""Employer account manager interface.

Credentials are references to macOS Keychain entries, never plaintext
passwords in SQLite or JSON. Real registrations arrive in a later milestone.
"""

from __future__ import annotations

from typing import Protocol

from ..models import EmployerAccountRecord, Job


class EmployerAccountManager(Protocol):
    def find_account(self, employer_domain: str, ats_platform: str) -> EmployerAccountRecord | None:
        ...

    def register(self, job: Job) -> EmployerAccountRecord:
        """Prepare a registration workflow; must stop for human handoff on
        CAPTCHA, phone verification, SSO, or unusual requirements."""
        ...

    def credential_reference(self, account_id: str) -> str | None:
        """Return a Keychain reference, never a password."""
        ...
