"""macOS Keychain backend."""

from __future__ import annotations

import sys

from .base import CredentialBackendUnavailable
from .keyring_store import KeyringCredentialStore


class MacOSKeychainStore(KeyringCredentialStore):
    backend_name = "macos_keychain"

    def __init__(self, backend=None, *, platform_name: str | None = None):
        platform_name = platform_name or sys.platform
        if platform_name != "darwin":
            raise CredentialBackendUnavailable(
                "macOS Keychain backend is only available on macOS."
            )
        if backend is None:
            try:
                from keyring.backends.macOS import Keyring
                backend = Keyring()
            except Exception as exc:
                raise CredentialBackendUnavailable(
                    "macOS Keychain backend is unavailable; install the pinned keyring dependency."
                ) from exc
        super().__init__(backend, backend_name=self.backend_name)
