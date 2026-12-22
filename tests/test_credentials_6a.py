from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
import io
from unittest.mock import patch

from job_agent.main import main as cli_main
from job_agent.security.credentials import (
    CredentialBackendUnavailable,
    CredentialError,
    CredentialNotFoundError,
    CredentialReference,
    CredentialValidationError,
    InMemoryCredentialStore,
    MacOSKeychainStore,
    WindowsCredentialManagerStore,
    create_credential_store,
    is_wsl,
    resolve_backend_name,
)
from job_agent.security.credentials.keyring_store import KeyringCredentialStore


class FakeKeyringBackend:
    def __init__(self):
        self.values = {}

    def get_password(self, service, account):
        return self.values.get((service, account))

    def set_password(self, service, account, secret):
        self.values[(service, account)] = secret

    def delete_password(self, service, account):
        self.values.pop((service, account), None)


class FailingKeyringBackend(FakeKeyringBackend):
    def __init__(self, exc):
        super().__init__()
        self.exc = exc

    def get_password(self, service, account):
        raise self.exc


class CredentialStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reference = CredentialReference("job-agent-deepseek", "api_key")
        self.secret = "fake-secret-value-not-real"

    def test_reference_rejects_secret_like_values(self) -> None:
        for value in ("sk-1234567890abcdef", "ghp_abcdefghijklmnop", "Bearer abcdefghijk", "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"):
            with self.assertRaises(CredentialValidationError):
                CredentialReference(value, "api_key")

    def test_reference_rejects_empty_and_invalid_parts(self) -> None:
        for service, account in (("", "api_key"), ("service", ""), ("bad service", "account"), ("service", "bad/account")):
            with self.assertRaises(CredentialValidationError):
                CredentialReference(service, account)

    def test_inmemory_set_get_delete_and_missing(self) -> None:
        store = InMemoryCredentialStore()
        with self.assertRaises(CredentialNotFoundError):
            store.get_secret(self.reference)
        store.set_secret(self.reference, self.secret)
        self.assertEqual(store.get_secret(self.reference), self.secret)
        store.delete_secret(self.reference)
        store.delete_secret(self.reference)
        with self.assertRaises(CredentialNotFoundError):
            store.get_secret(self.reference)

    def test_inmemory_rejects_empty_secret(self) -> None:
        store = InMemoryCredentialStore()
        with self.assertRaises(CredentialValidationError):
            store.set_secret(self.reference, " ")
        self.assertTrue(store.health().available)

    def test_inmemory_does_not_persist_to_sqlite_or_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-cred-") as directory:
            db_path = Path(directory) / "credentials.sqlite3"
            import sqlite3
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE credentials (value TEXT)")
            conn.commit()
            conn.close()
            store = InMemoryCredentialStore()
            store.set_secret(self.reference, self.secret)
            self.assertNotIn(self.secret.encode(), db_path.read_bytes())
            self.assertEqual([path.name for path in Path(directory).iterdir()], ["credentials.sqlite3"])

    def test_keyring_wrapper_set_get_delete(self) -> None:
        backend = FakeKeyringBackend()
        store = KeyringCredentialStore(backend, backend_name="fake")
        store.set_secret(self.reference, self.secret)
        self.assertEqual(store.get_secret(self.reference), self.secret)
        store.delete_secret(self.reference)
        with self.assertRaises(CredentialNotFoundError):
            store.get_secret(self.reference)

    def test_keyring_rejects_none_backend_and_empty_secret(self) -> None:
        with self.assertRaises(CredentialBackendUnavailable):
            KeyringCredentialStore(None)
        store = KeyringCredentialStore(FakeKeyringBackend(), backend_name="fake")
        with self.assertRaises(CredentialValidationError):
            store.set_secret(self.reference, "")

    def test_keyring_write_and_delete_backend_failures_are_explicit(self) -> None:
        class WriteFail(FakeKeyringBackend):
            def set_password(self, service, account, secret):
                raise RuntimeError(f"write failed {secret}")

        with self.assertRaises(CredentialError) as captured:
            KeyringCredentialStore(WriteFail()).set_secret(self.reference, self.secret)
        self.assertNotIn(self.secret, str(captured.exception))

        from keyring.errors import PasswordDeleteError

        class DeleteMissing(FakeKeyringBackend):
            def delete_password(self, service, account):
                raise PasswordDeleteError("missing")

        KeyringCredentialStore(DeleteMissing()).delete_secret(self.reference)

        class DeleteFail(FakeKeyringBackend):
            def delete_password(self, service, account):
                raise RuntimeError(f"delete failed {self.secret}")

        with self.assertRaises(CredentialError) as captured:
            KeyringCredentialStore(DeleteFail()).delete_secret(self.reference)
        self.assertNotIn(self.secret, str(captured.exception))

    def test_keyring_whitespace_value_is_missing(self) -> None:
        backend = FakeKeyringBackend()
        backend.values[("job-agent-deepseek", "api_key")] = "   "
        with self.assertRaises(CredentialNotFoundError):
            KeyringCredentialStore(backend).get_secret(self.reference)

    def test_keyring_health_reports_no_secret_probe(self) -> None:
        health = KeyringCredentialStore(FakeKeyringBackend(), backend_name="fake").health()
        self.assertTrue(health.available)
        self.assertEqual(health.backend, "fake")
        self.assertIn("not probed", health.detail)
        self.assertFalse(health.operational)

    def test_keyring_errors_do_not_chain_backend_exception(self) -> None:
        backend = FailingKeyringBackend(RuntimeError(f"backend failed for {self.secret}"))
        store = KeyringCredentialStore(backend, backend_name="fake")
        try:
            store.get_secret(self.reference)
        except CredentialError as exc:
            self.assertIsNone(exc.__cause__)
            self.assertIsNone(exc.__context__)
            self.assertNotIn(self.secret, str(exc))
        else:
            self.fail("expected CredentialError")

    def test_keyring_error_does_not_echo_secret_or_exception_body(self) -> None:
        backend = FailingKeyringBackend(RuntimeError(f"backend failed for {self.secret}"))
        store = KeyringCredentialStore(backend, backend_name="fake")
        with self.assertRaises(CredentialError) as captured:
            store.get_secret(self.reference)
        self.assertNotIn(self.secret, str(captured.exception))

    def test_macos_backend_requires_darwin(self) -> None:
        with self.assertRaises(CredentialBackendUnavailable):
            MacOSKeychainStore(backend=FakeKeyringBackend(), platform_name="linux")
        store = MacOSKeychainStore(backend=FakeKeyringBackend(), platform_name="darwin")
        store.set_secret(self.reference, self.secret)
        self.assertEqual(store.get_secret(self.reference), self.secret)

    def test_windows_backend_requires_native_windows(self) -> None:
        with self.assertRaises(CredentialBackendUnavailable):
            WindowsCredentialManagerStore(backend=FakeKeyringBackend(), platform_name="darwin")
        store = WindowsCredentialManagerStore(backend=FakeKeyringBackend(), platform_name="win32")
        store.set_secret(self.reference, self.secret)
        self.assertEqual(store.get_secret(self.reference), self.secret)

    def test_factory_selection_and_fail_closed(self) -> None:
        self.assertEqual(resolve_backend_name("auto", platform_name="darwin", wsl=False), "macos_keychain")
        self.assertEqual(resolve_backend_name("auto", platform_name="win32", wsl=False), "windows_credential_manager")
        with self.assertRaises(CredentialBackendUnavailable):
            resolve_backend_name("auto", platform_name="linux", wsl=True)
        with self.assertRaises(CredentialBackendUnavailable):
            resolve_backend_name("auto", platform_name="linux", wsl=False)
        self.assertEqual(resolve_backend_name("memory", platform_name="darwin", wsl=False), "memory")
        with self.assertRaises(CredentialBackendUnavailable):
            create_credential_store("memory", platform_name="darwin", wsl=False)
        with self.assertRaises(CredentialBackendUnavailable):
            create_credential_store("memory", allow_memory=True, platform_name="darwin", wsl=False)
        self.assertIsInstance(
            create_credential_store(
                "memory", allow_memory=True, test_environment=True,
                platform_name="darwin", wsl=False,
            ),
            InMemoryCredentialStore,
        )

    def test_cli_credential_set_does_not_echo_secret(self) -> None:
        store = InMemoryCredentialStore()
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("job_agent.main.getpass.getpass", side_effect=[self.secret, self.secret]), \
             patch("job_agent.main._credential_store", return_value=store), \
             redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli_main(["credential-set"])
        self.assertEqual(code, 0)
        self.assertEqual(store.get_secret(self.reference), self.secret)
        self.assertNotIn(self.secret, stdout.getvalue())
        self.assertNotIn(self.secret, stderr.getvalue())

    def test_cli_credential_set_mismatch_does_not_echo_secret(self) -> None:
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("job_agent.main.getpass.getpass", side_effect=[self.secret, "different"]), \
             patch("job_agent.main._credential_store", return_value=InMemoryCredentialStore()), \
             redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli_main(["credential-set"])
        self.assertEqual(code, 2)
        self.assertNotIn(self.secret, stdout.getvalue())
        self.assertNotIn(self.secret, stderr.getvalue())

    def test_backend_import_failures_fail_closed(self) -> None:
        real_import = __import__

        def fail_import(name, *args, **kwargs):
            if name in {"keyring.backends.macOS", "keyring.backends.Windows"}:
                raise ImportError("simulated backend import failure")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=fail_import):
            with self.assertRaises(CredentialBackendUnavailable):
                MacOSKeychainStore(platform_name="darwin")
            with self.assertRaises(CredentialBackendUnavailable):
                WindowsCredentialManagerStore(platform_name="win32")

    def test_factory_rejects_unknown_backend(self) -> None:
        with self.assertRaises(CredentialBackendUnavailable):
            resolve_backend_name("not-a-backend", platform_name="darwin", wsl=False)

    def test_wsl_proc_version_inspection_and_oserror(self) -> None:
        self.assertTrue(is_wsl(platform_name="linux", release="generic", proc_version="Linux version microsoft"))
        with patch("job_agent.security.credentials.factory.open", side_effect=OSError("missing")):
            self.assertFalse(is_wsl(platform_name="linux", release="generic", proc_version=None))

        class FakeProc:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return "Linux version generic"

        with patch("job_agent.security.credentials.factory.open", return_value=FakeProc()):
            self.assertFalse(is_wsl(platform_name="linux", release="generic", proc_version=None))

    def test_factory_unreachable_backend_guard(self) -> None:
        with patch("job_agent.security.credentials.factory.resolve_backend_name", return_value="mystery"):
            with self.assertRaises(CredentialBackendUnavailable):
                create_credential_store("auto", platform_name="darwin", wsl=False)

    def test_windows_backend_default_constructor(self) -> None:
        class FakeWindowsKeyring(FakeKeyringBackend):
            pass

        import sys
        import types
        module = types.ModuleType("keyring.backends.Windows")
        module.WinVaultKeyring = FakeWindowsKeyring
        with patch.dict(sys.modules, {"keyring.backends.Windows": module}):
            store = WindowsCredentialManagerStore(platform_name="win32")
        store.set_secret(self.reference, self.secret)
        self.assertEqual(store.get_secret(self.reference), self.secret)

    def test_factory_windows_branch(self) -> None:
        sentinel = object()
        with patch("job_agent.security.credentials.factory.WindowsCredentialManagerStore", return_value=sentinel):
            self.assertIs(
                create_credential_store("windows_credential_manager", platform_name="win32", wsl=False),
                sentinel,
            )

    def test_wsl_detection(self) -> None:
        self.assertTrue(is_wsl(platform_name="linux", release="5.15.0-microsoft-standard-WSL2", proc_version=""))
        self.assertFalse(is_wsl(platform_name="linux", release="6.1.0-generic", proc_version="Linux version"))

    def test_no_environment_fallback_in_store(self) -> None:
        store = InMemoryCredentialStore()
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": self.secret}, clear=False):
            with self.assertRaises(CredentialNotFoundError):
                store.get_secret(self.reference)


if __name__ == "__main__":
    unittest.main()
