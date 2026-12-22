"""Keyring-backed credential store wrapper.

The keyring backend is injected. This module deliberately does not call
keyring.set_keyring(), avoiding global credential state in tests and services.
"""

from __future__ import annotations

from typing import Any

try:
    from keyring.errors import PasswordDeleteError
except Exception:  # pragma: no cover - dependency is pinned but fail safely
    PasswordDeleteError = ()  # type: ignore[assignment]

from .base import (
    CredentialBackendUnavailable,
    CredentialError,
    CredentialNotFoundError,
    CredentialReference,
    CredentialStoreHealth,
    CredentialValidationError,
)


class KeyringCredentialStore:
    backend_name = "keyring"

    def __init__(self, backend: Any, *, backend_name: str | None = None):
        if backend is None:
            raise CredentialBackendUnavailable("A keyring backend is required.")
        self._backend = backend
        if backend_name:
            self.backend_name = backend_name

    def get_secret(self, reference: CredentialReference) -> str:
        failed = False
        value = None
        try:
            value = self._backend.get_password(reference.service, reference.account)
        except Exception:
            failed = True
        if failed:
            # Raise outside the except block so neither __cause__ nor
            # __context__ retains backend exception text.
            raise CredentialError(f"Credential store could not read {reference}.")
        if value is None or not str(value).strip():
            raise CredentialNotFoundError(f"No credential is stored for {reference}.")
        return str(value)

    def set_secret(self, reference: CredentialReference, secret: str) -> None:
        if not isinstance(secret, str) or not secret.strip():
            raise CredentialValidationError("A non-empty secret is required.")
        failed = False
        try:
            self._backend.set_password(reference.service, reference.account, secret)
        except Exception:
            failed = True
        if failed:
            raise CredentialError(f"Credential store could not write {reference}.")

    def delete_secret(self, reference: CredentialReference) -> None:
        failed = False
        try:
            self._backend.delete_password(reference.service, reference.account)
        except Exception as exc:
            if PasswordDeleteError and isinstance(exc, PasswordDeleteError):
                return
            failed = True
        if failed:
            raise CredentialError(f"Credential store could not delete {reference}.")

    def health(self) -> CredentialStoreHealth:
        return CredentialStoreHealth(
            True,
            self.backend_name,
            "Backend instantiated; secret access is not probed by health().",
            operational=False,
        )
