"""Strict filesystem API for future sensitive application storage.

This module does not implement candidate evidence storage. It defines the
containment contract that future storage code must use: an approved root is
mandatory, relative paths only, symlinks and unexpected object types rejected,
and every operation fails closed.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import secrets
import stat

from .permissions import (
    FilesystemSecurityError,
    ensure_private_directory,
    ensure_private_file,
)


class SensitiveStorageError(FilesystemSecurityError):
    pass


class SensitiveStorage:
    """A path-confined storage handle with a mandatory approved root."""

    def __init__(self, root: str | Path):
        if root is None or str(root).strip() == "":
            raise SensitiveStorageError("An approved storage root is mandatory.")
        self.root = ensure_private_directory(Path(root))
        self._resolved_root = self.root.resolve(strict=True)
        self._root_fd: int | None = self._open_root_fd()

    def _open_root_fd(self) -> int | None:
        if os.name != "posix" or os.open not in os.supports_dir_fd:
            return None
        try:
            fd = os.open(
                self._resolved_root,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
            )
        except OSError as exc:
            raise SensitiveStorageError("Unable to open the approved storage root safely.") from None
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode):
            os.close(fd)
            raise SensitiveStorageError("Approved storage root is not a directory.")
        return fd

    def close(self) -> None:
        if self._root_fd is not None:
            os.close(self._root_fd)
            self._root_fd = None

    def __enter__(self) -> "SensitiveStorage":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _parts(self, relative: str | Path) -> tuple[str, ...]:
        if relative is None or str(relative).strip() in {"", "."}:
            raise SensitiveStorageError("A non-empty relative path is required.")
        path = Path(relative)
        if path.is_absolute():
            raise SensitiveStorageError("Absolute paths are not accepted.")
        if any(part in {"..", ""} for part in path.parts):
            raise SensitiveStorageError("Parent traversal is not accepted.")
        return path.parts

    def _require_root_fd(self) -> int:
        if self._root_fd is None:
            raise SensitiveStorageError(
                "Race-resistant sensitive storage requires POSIX dir_fd support; "
                "this platform must fail closed until a native implementation exists."
            )
        return self._root_fd

    def _open_directory_chain(self, parts: tuple[str, ...], *, create: bool) -> int:
        fd = os.dup(self._require_root_fd())
        try:
            for part in parts:
                try:
                    child = os.open(
                        part,
                        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=fd,
                    )
                except FileNotFoundError:
                    if not create:
                        raise SensitiveStorageError("Sensitive storage path does not exist.") from None
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                    child = os.open(
                        part,
                        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=fd,
                    )
                except OSError:
                    raise SensitiveStorageError("Unsafe or non-directory path component.") from None
                os.close(fd)
                fd = child
            return fd
        except Exception:
            os.close(fd)
            raise

    def _read_file_at(self, parent_fd: int, name: str, expected_hash: str) -> bytes:
        try:
            fd = os.open(
                name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=parent_fd,
            )
        except OSError:
            raise SensitiveStorageError("Evidence file is missing or unsafe.") from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise SensitiveStorageError("Evidence path is not a regular file.")
            chunks: list[bytes] = []
            while True:
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
            data = b"".join(chunks)
        finally:
            os.close(fd)
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected_hash:
            raise SensitiveStorageError("Evidence file hash does not match its reference.")
        return data

    def secure_write(self, relative: str | Path, data: bytes, *, max_bytes: int | None = None) -> bool:
        """Atomically write an immutable content-addressed file.

        Returns True only when this call created the destination. If the path
        already exists, its content is verified and the existing file is
        retained (never overwritten).
        """
        if not isinstance(data, bytes):
            raise SensitiveStorageError("Evidence data must be bytes.")
        if max_bytes is not None and len(data) > max_bytes:
            raise SensitiveStorageError("Evidence exceeds the configured size limit.")
        parts = self._parts(relative)
        parent_fd = self._open_directory_chain(parts[:-1], create=True)
        name = parts[-1]
        temp_name = f".{name}.tmp-{secrets.token_hex(8)}"
        created = False
        try:
            try:
                fd = os.open(
                    temp_name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                    0o600,
                    dir_fd=parent_fd,
                )
            except OSError:
                raise SensitiveStorageError("Unable to create a secure evidence temporary file.") from None
            try:
                view = memoryview(data)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                os.fsync(fd)
            finally:
                os.close(fd)
            expected_hash = hashlib.sha256(data).hexdigest()
            try:
                os.link(temp_name, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                created = True
            except FileExistsError:
                self._read_file_at(parent_fd, name, expected_hash)
            finally:
                try:
                    os.unlink(temp_name, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
            os.fsync(parent_fd)
            return created
        finally:
            os.close(parent_fd)

    def secure_read(self, relative: str | Path, expected_hash: str) -> bytes:
        parts = self._parts(relative)
        parent_fd = self._open_directory_chain(parts[:-1], create=False)
        try:
            return self._read_file_at(parent_fd, parts[-1], expected_hash)
        finally:
            os.close(parent_fd)

    def secure_delete(self, relative: str | Path) -> None:
        parts = self._parts(relative)
        parent_fd = self._open_directory_chain(parts[:-1], create=False)
        try:
            try:
                os.unlink(parts[-1], dir_fd=parent_fd)
            except FileNotFoundError:
                pass
        finally:
            os.close(parent_fd)

    def directory(self, relative: str | Path) -> Path:
        """Convenience path helper; not race-resistant for sensitive evidence.

        Evidence persistence must use secure_write/secure_read/secure_delete,
        which use descriptor-relative, no-follow operations.
        """
        target = self._resolve(relative)
        return ensure_private_directory(target, root=self._resolved_root)

    def file(self, relative: str | Path, *, create: bool = False) -> Path:
        """Convenience path helper; not race-resistant for sensitive evidence.

        Evidence persistence must use secure_write/secure_read/secure_delete.
        """
        target = self._resolve(relative)
        return ensure_private_file(target, create=create, root=self._resolved_root)

    def _resolve(self, relative: str | Path) -> Path:
        if relative is None or str(relative).strip() in {"", "."}:
            raise SensitiveStorageError("A non-empty relative path is required.")
        path = Path(relative)
        if path.is_absolute():
            raise SensitiveStorageError("Absolute paths are not accepted.")
        if any(part in {"..", ""} for part in path.parts):
            raise SensitiveStorageError("Parent traversal is not accepted.")
        current = self._resolved_root
        for part in path.parts:
            current = current / part
            if current.is_symlink():
                raise SensitiveStorageError(f"Symlink path component rejected: {part}.")
        target = (self._resolved_root / path).resolve(strict=False)
        if not target.is_relative_to(self._resolved_root):
            raise SensitiveStorageError("Path escapes the approved storage root.")
        return target
