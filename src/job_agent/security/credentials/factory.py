"""Platform-aware credential backend factory.

The factory never falls back to environment variables, plaintext files, or a
weaker backend. Unsupported environments fail closed.
"""

from __future__ import annotations

import platform as platform_module
import sys

from .base import CredentialBackendUnavailable
from .macos import MacOSKeychainStore
from .memory import InMemoryCredentialStore
from .windows import WindowsCredentialManagerStore


SUPPORTED_BACKENDS = (
    "auto",
    "macos_keychain",
    "windows_credential_manager",
    "memory",
)


def is_wsl(platform_name: str | None = None, release: str | None = None, proc_version: str | None = None) -> bool:
    platform_name = platform_name or sys.platform
    if platform_name != "linux":
        return False
    release = release if release is not None else platform_module.release()
    if "microsoft" in release.lower() or "wsl" in release.lower():
        return True
    if proc_version is None:
        try:
            with open("/proc/version", "r", encoding="utf-8", errors="replace") as handle:
                proc_version = handle.read()
        except OSError:
            proc_version = ""
    return "microsoft" in proc_version.lower() or "wsl" in proc_version.lower()


def resolve_backend_name(
    backend: str,
    *,
    platform_name: str | None = None,
    wsl: bool | None = None,
) -> str:
    platform_name = platform_name or sys.platform
    if backend not in SUPPORTED_BACKENDS:
        raise CredentialBackendUnavailable(f"Unsupported credential backend: {backend}.")
    if backend != "auto":
        return backend
    if wsl is None:
        wsl = is_wsl(platform_name=platform_name)
    if wsl:
        raise CredentialBackendUnavailable(
            "WSL2 credential access is not supported in Phase 6.0. "
            "Use native Windows or an approved WSL2 broker in a later phase."
        )
    if platform_name == "darwin":
        return "macos_keychain"
    if platform_name == "win32":
        return "windows_credential_manager"
    raise CredentialBackendUnavailable(
        f"No supported OS credential backend for platform {platform_name!r}."
    )


def create_credential_store(
    backend: str = "auto",
    *,
    allow_memory: bool = False,
    test_environment: bool = False,
    platform_name: str | None = None,
    wsl: bool | None = None,
):
    name = resolve_backend_name(backend, platform_name=platform_name, wsl=wsl)
    if name == "memory":
        if not allow_memory or not test_environment:
            raise CredentialBackendUnavailable(
                "The in-memory credential backend is test-only and requires both "
                "allow_memory=True and test_environment=True."
            )
        return InMemoryCredentialStore()
    if name == "macos_keychain":
        return MacOSKeychainStore(platform_name=platform_name)
    if name == "windows_credential_manager":
        return WindowsCredentialManagerStore(platform_name=platform_name)
    raise CredentialBackendUnavailable(f"Unsupported credential backend: {name}.")
