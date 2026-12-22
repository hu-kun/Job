"""Secure local filesystem permission helpers.

POSIX permissions are enforced directly. Windows uses an ACL command when
available; unsupported Windows ACL operations fail closed rather than silently
leaving broad permissions. Symlinks and unexpected object types are rejected.
"""

from __future__ import annotations

from pathlib import Path
import getpass
import os
import stat
import subprocess


class FilesystemSecurityError(RuntimeError):
    pass


def _is_windows() -> bool:
    return os.name == "nt"


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _reject_symlink_or_wrong_type(path: Path, *, directory: bool) -> os.stat_result | None:
    info = _lstat(path)
    if info is None:
        return None
    if stat.S_ISLNK(info.st_mode):
        raise FilesystemSecurityError(f"Refusing to operate on symlink: {path}.")
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode):
        kind = "directory" if directory else "regular file"
        raise FilesystemSecurityError(f"Expected {kind} at {path}.")
    return info


def _assert_within_root(path: Path, root: str | Path) -> None:
    resolved = path.resolve(strict=False)
    root_resolved = Path(root).resolve(strict=False)
    if not resolved.is_relative_to(root_resolved):
        raise FilesystemSecurityError(f"Path escapes the allowed root: {path}.")


def _posix_private_mode(path: Path, expected: int) -> None:
    info = _reject_symlink_or_wrong_type(path, directory=False if path.is_file() else True)
    if info is None:
        raise FilesystemSecurityError(f"Path does not exist: {path}.")
    try:
        os.chmod(path, expected)
        actual = stat.S_IMODE(path.lstat().st_mode)
    except OSError as exc:
        raise FilesystemSecurityError(f"Unable to secure permissions on {path}.") from None
    if actual & 0o077:
        raise FilesystemSecurityError(
            f"Permissions on {path} are broader than {expected:o}; refusing to continue."
        )


def _windows_acl(path: Path, *, directory: bool) -> None:
    user = getpass.getuser()
    grant = f"{user}:(OI)(CI)F" if directory else f"{user}:F"
    command = ["icacls", str(path), "/inheritance:r", "/grant:r", grant]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise FilesystemSecurityError(f"Unable to apply Windows ACL to {path}.") from None
    if completed.returncode != 0:
        raise FilesystemSecurityError(f"Windows ACL command failed for {path}.")


def _cleanup_created_directory(path: Path) -> None:
    try:
        path.rmdir()
    except OSError as exc:
        raise FilesystemSecurityError(
            f"Windows ACL failed and the created directory could not be removed: {path}."
        ) from None


def _cleanup_created_file(path: Path) -> None:
    try:
        path.unlink()
    except OSError as exc:
        raise FilesystemSecurityError(
            f"Windows ACL failed and the created file could not be removed: {path}."
        ) from None


def ensure_private_directory(path: str | Path, *, root: str | Path | None = None) -> Path:
    directory = Path(path)
    if root is not None:
        _assert_within_root(directory, root)
    info = _reject_symlink_or_wrong_type(directory, directory=True)
    created = info is None
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise FilesystemSecurityError(f"Unable to create directory {directory}.") from None
    _reject_symlink_or_wrong_type(directory, directory=True)
    if _is_windows():
        try:
            _windows_acl(directory, directory=True)
        except FilesystemSecurityError:
            if created:
                _cleanup_created_directory(directory)
            raise
    else:
        _posix_private_mode(directory, 0o700)
    return directory


def ensure_private_file(
    path: str | Path,
    *,
    create: bool = False,
    root: str | Path | None = None,
) -> Path:
    file_path = Path(path)
    if root is not None:
        _assert_within_root(file_path, root)
    info = _reject_symlink_or_wrong_type(file_path, directory=False)
    created = False
    if info is None:
        if not create:
            raise FilesystemSecurityError(f"File does not exist: {file_path}.")
        try:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(file_path, flags, 0o600)
            os.close(fd)
            created = True
        except FileExistsError:
            pass
        except OSError:
            raise FilesystemSecurityError(f"Unable to create secure file {file_path}.") from None
    _reject_symlink_or_wrong_type(file_path, directory=False)
    if _is_windows():
        try:
            _windows_acl(file_path, directory=False)
        except FilesystemSecurityError:
            if created:
                _cleanup_created_file(file_path)
            raise
    else:
        _posix_private_mode(file_path, 0o600)
    return file_path


def windows_acl_command(path: str | Path, *, directory: bool, user: str | None = None) -> list[str]:
    """Expose the exact non-secret ACL command for tests and documentation."""
    user = user or getpass.getuser()
    grant = f"{user}:(OI)(CI)F" if directory else f"{user}:F"
    return ["icacls", str(path), "/inheritance:r", "/grant:r", grant]
