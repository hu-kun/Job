from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from job_agent.security.permissions import (
    FilesystemSecurityError,
    ensure_private_directory,
    ensure_private_file,
    windows_acl_command,
)


class PermissionTests(unittest.TestCase):
    def test_posix_directory_and_file_permissions(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            secure_dir = Path(directory) / "private"
            ensure_private_directory(secure_dir)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(secure_dir.stat().st_mode), 0o700)
            file_path = secure_dir / "secret.txt"
            ensure_private_file(file_path, create=True)
            file_path.write_text("secret", encoding="utf-8")
            ensure_private_file(file_path)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(file_path.stat().st_mode), 0o600)

    def test_permission_failure_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private"
            with patch("job_agent.security.permissions.os.chmod", side_effect=OSError("denied")):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_directory(target)

    def test_path_outside_explicit_root_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            root = Path(directory) / "root"
            root.mkdir()
            outside = Path(directory) / "outside"
            with self.assertRaises(FilesystemSecurityError):
                ensure_private_directory(outside, root=root)
            with self.assertRaises(FilesystemSecurityError):
                ensure_private_file(outside / "file.txt", root=root, create=True)

    def test_symlink_to_file_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "target.txt"
            target.write_text("x", encoding="utf-8")
            link = Path(directory) / "link.txt"
            link.symlink_to(target)
            with self.assertRaises(FilesystemSecurityError):
                ensure_private_file(link)

    def test_symlink_to_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "target"
            target.mkdir()
            link = Path(directory) / "link"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaises(FilesystemSecurityError):
                ensure_private_directory(link)

    def test_symlink_escape_from_root_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            root = Path(directory) / "root"
            root.mkdir()
            outside = Path(directory) / "outside"
            outside.mkdir()
            link = root / "link"
            link.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(FilesystemSecurityError):
                ensure_private_directory(link, root=root)

    def test_unexpected_object_type_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            path = Path(directory) / "not-a-file"
            path.mkdir()
            with self.assertRaises(FilesystemSecurityError):
                ensure_private_file(path)

    def test_windows_acl_command_is_non_secret_and_scoped(self) -> None:
        command = windows_acl_command("C:/data", directory=True, user="qa-user")
        self.assertEqual(command[0], "icacls")
        self.assertIn("qa-user:(OI)(CI)F", command)
        self.assertNotIn("secret", " ".join(command).lower())

    def test_windows_acl_failure_fails_closed(self) -> None:
        completed = subprocess.CompletedProcess(["icacls"], 5, "", "denied")
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private"
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", return_value=completed):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_directory(target)

    def test_missing_file_without_create_fails(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            with self.assertRaises(FilesystemSecurityError):
                ensure_private_file(Path(directory) / "missing.txt")

    def test_create_file_oserror_fails(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private" / "secret.txt"
            with patch("job_agent.security.permissions.os.open", side_effect=OSError("denied")):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_file(target, create=True)

    def test_root_allows_path_inside_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            root = Path(directory) / "root"
            root.mkdir()
            secure = root / "private"
            ensure_private_directory(secure, root=root)
            self.assertTrue(secure.is_dir())

    def test_windows_cleanup_failure_for_file_is_explicit(self) -> None:
        completed = subprocess.CompletedProcess(["icacls"], 5, "", "denied")
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private.txt"
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", return_value=completed), \
                 patch("pathlib.Path.unlink", side_effect=OSError("cannot remove")):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_file(target, create=True)

    def test_existing_windows_objects_are_not_removed_on_acl_failure(self) -> None:
        completed = subprocess.CompletedProcess(["icacls"], 5, "", "denied")
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            existing_dir = Path(directory) / "existing"
            existing_dir.mkdir()
            existing_file = Path(directory) / "existing.txt"
            existing_file.write_text("x", encoding="utf-8")
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", return_value=completed):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_directory(existing_dir)
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_file(existing_file)
            self.assertTrue(existing_dir.exists())
            self.assertTrue(existing_file.exists())

    def test_windows_cleanup_failure_is_explicit(self) -> None:
        completed = subprocess.CompletedProcess(["icacls"], 5, "", "denied")
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private"
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", return_value=completed), \
                 patch("pathlib.Path.rmdir", side_effect=OSError("cannot remove")):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_directory(target)

    def test_windows_acl_failure_removes_created_directory(self) -> None:
        completed = subprocess.CompletedProcess(["icacls"], 5, "", "denied")
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private"
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", return_value=completed):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_directory(target)
            self.assertFalse(target.exists())

    def test_windows_acl_failure_removes_created_file(self) -> None:
        completed = subprocess.CompletedProcess(["icacls"], 5, "", "denied")
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private.txt"
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", return_value=completed):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_file(target, create=True)
            self.assertFalse(target.exists())

    def test_windows_acl_runner_oserror_fails(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private"
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", side_effect=OSError("missing")):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_directory(target)

    def test_windows_file_acl_branch(self) -> None:
        completed = subprocess.CompletedProcess(["icacls"], 0, "", "")
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "secret.txt"
            target.write_text("x", encoding="utf-8")
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", return_value=completed) as run:
                ensure_private_file(target)
            self.assertIn("secret.txt", " ".join(run.call_args.args[0]))

    def test_broad_permissions_are_rejected_if_not_repaired(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private"
            target.mkdir()
            target.chmod(0o755)
            with patch("job_agent.security.permissions.os.chmod", return_value=None):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_directory(target)

    def test_mkdir_oserror_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private"
            with patch("pathlib.Path.mkdir", side_effect=OSError("denied")):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_directory(target)

    def test_create_file_exists_race_is_handled(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private" / "secret.txt"
            with patch("job_agent.security.permissions.os.open", side_effect=FileExistsError):
                with self.assertRaises(FilesystemSecurityError):
                    ensure_private_file(target, create=True)

    def test_windows_acl_success_uses_icacls(self) -> None:
        completed = subprocess.CompletedProcess(["icacls"], 0, "", "")
        with tempfile.TemporaryDirectory(prefix="job-agent-perm-") as directory:
            target = Path(directory) / "private"
            with patch("job_agent.security.permissions._is_windows", return_value=True), \
                 patch("job_agent.security.permissions.subprocess.run", return_value=completed) as run:
                ensure_private_directory(target)
            args = run.call_args.args[0]
            self.assertEqual(args[0], "icacls")
            self.assertIn("/inheritance:r", args)


if __name__ == "__main__":
    unittest.main()
