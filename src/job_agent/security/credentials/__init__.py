"""Credential store interface and platform backends."""

from .base import (
    CredentialBackendUnavailable,
    CredentialError,
    CredentialNotFoundError,
    CredentialReference,
    CredentialStore,
    CredentialStoreHealth,
    CredentialValidationError,
)
from .factory import create_credential_store, is_wsl, resolve_backend_name
from .macos import MacOSKeychainStore
from .memory import InMemoryCredentialStore
from .windows import WindowsCredentialManagerStore

__all__ = [
    "CredentialBackendUnavailable",
    "CredentialError",
    "CredentialNotFoundError",
    "CredentialReference",
    "CredentialStore",
    "CredentialStoreHealth",
    "CredentialValidationError",
    "InMemoryCredentialStore",
    "MacOSKeychainStore",
    "WindowsCredentialManagerStore",
    "create_credential_store",
    "is_wsl",
    "resolve_backend_name",
]
