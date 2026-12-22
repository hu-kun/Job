"""CredentialStore contract and safe reference types.

Secrets are never accepted in references or persisted by this module. The
interface is intentionally small so platform backends can remain isolated from
business logic.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Protocol


_REFERENCE_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SECRET_PREFIX = re.compile(
    r"(?i)^(?:sk-|ghp_|github_pat_|xox[baprs]-|AIza|AKIA|ASIA|Bearer\s|Basic\s|eyJ)"
)
_HIGH_ENTROPY = re.compile(r"^[A-Za-z0-9_-]{32,}$")


class CredentialError(RuntimeError):
    """Base credential error. Messages must never contain secret material."""


class CredentialNotFoundError(CredentialError):
    pass


class CredentialBackendUnavailable(CredentialError):
    pass


class CredentialValidationError(CredentialError):
    pass


@dataclass(frozen=True)
class CredentialReference:
    """A non-secret service/account address in an OS credential store."""

    service: str
    account: str

    def __post_init__(self) -> None:
        for label, value in (("service", self.service), ("account", self.account)):
            if not isinstance(value, str) or not _REFERENCE_PART.fullmatch(value):
                raise CredentialValidationError(
                    f"Invalid credential {label}; use only letters, digits, '.', '_' and '-'."
                )
            if _SECRET_PREFIX.search(value) or (
                _HIGH_ENTROPY.fullmatch(value)
                and any(ch.isdigit() for ch in value)
                and any(ch.isalpha() for ch in value)
            ):
                raise CredentialValidationError(
                    f"Credential {label} looks like a secret; use a non-secret service/account name."
                )

    def __str__(self) -> str:
        return f"{self.service}/{self.account}"


@dataclass(frozen=True)
class CredentialStoreHealth:
    available: bool
    backend: str
    detail: str = ""
    operational: bool = False


class CredentialStore(Protocol):
    def get_secret(self, reference: CredentialReference) -> str:
        """Return a secret, or raise CredentialNotFoundError/CredentialBackendUnavailable."""
        ...

    def set_secret(self, reference: CredentialReference, secret: str) -> None:
        """Store a secret. The caller must never pass it on a command line."""
        ...

    def delete_secret(self, reference: CredentialReference) -> None:
        """Delete a secret if present. Must not print or log the secret."""
        ...

    def health(self) -> CredentialStoreHealth:
        """Report availability without reading a secret."""
        ...
