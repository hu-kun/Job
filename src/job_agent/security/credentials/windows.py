"""Native Windows Credential Manager backend.

WSL2 is not supported by this backend. WSL2 must use an approved broker in a
later phase or fail closed.
"""

from __future__ import annotations

import sys

from .base import CredentialBackendUnavailable
from .keyring_store import KeyringCredentialStore


class WindowsCredentialManagerStore(KeyringCredentialStore):
    backend_name = "windows_credential_manager"

    def __init__(self, backend=None, *, platform_name: str | None = None):
        platform_name = platform_name or sys.platform
        if platform_name != "win32":
            raise CredentialBackendUnavailable(
                "Windows Credential Manager backend is only available on native Windows."
            )
        if backend is None:
            try:
                from keyring.backends.Windows import WinVaultKeyring
                backend = WinVaultKeyring()
            except Exception as exc:
                raise CredentialBackendUnavailable(
                    "Windows Credential Manager backend is unavailable on this Windows host."
                ) from exc
        super().__init__(backend, backend_name=self.backend_name)
