"""In-memory credential store for tests and explicit local test injection."""

from __future__ import annotations

from .base import (
    CredentialBackendUnavailable,
    CredentialNotFoundError,
    CredentialReference,
    CredentialStoreHealth,
    CredentialValidationError,
)


class InMemoryCredentialStore:
    def __init__(self) -> None:
        self._values: dict[tuple[str, str], str] = {}

    def get_secret(self, reference: CredentialReference) -> str:
        try:
            return self._values[(reference.service, reference.account)]
        except KeyError as exc:
            raise CredentialNotFoundError(
                f"No credential is stored for {reference}."
            ) from exc

    def set_secret(self, reference: CredentialReference, secret: str) -> None:
        if not isinstance(secret, str) or not secret.strip():
            raise CredentialValidationError("A non-empty secret is required.")
        self._values[(reference.service, reference.account)] = secret

    def delete_secret(self, reference: CredentialReference) -> None:
        self._values.pop((reference.service, reference.account), None)

    def health(self) -> CredentialStoreHealth:
        return CredentialStoreHealth(True, "in-memory", "Test-only in-memory backend.", operational=True)
