"""SQLite connection management."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import stat
from typing import Iterator

from ..security.permissions import ensure_private_directory, ensure_private_file
from .migrations import apply_migrations


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(self.path) != ":memory:":
            # The database parent is the application's storage directory. Do
            # not follow symlinks or broaden permissions on any ancestor.
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            parent_resolved = self.path.parent.resolve()
            parent_mode = self.path.parent.stat().st_mode
            shared_sticky = bool(
                parent_mode & stat.S_ISVTX and parent_mode & stat.S_IWOTH
            )
            is_broad_user_root = (
                parent_resolved == Path(parent_resolved.anchor)
                or parent_resolved == Path.home().resolve()
            )
            if not shared_sticky and not is_broad_user_root:
                ensure_private_directory(self.path.parent)
            ensure_private_file(self.path, create=True, root=self.path.parent)

    def _secure_sqlite_files(self) -> None:
        if str(self.path) == ":memory:":
            return
        self._secure_file_if_needed(self.path, create=True)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(self.path) + suffix)
            if sidecar.exists():
                self._secure_file_if_needed(sidecar)

    def _secure_file_if_needed(self, path: Path, *, create: bool = False) -> None:
        try:
            info = path.lstat()
        except FileNotFoundError:
            if create:
                ensure_private_file(path, create=True, root=self.path.parent)
            return
        if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            ensure_private_file(path, create=create, root=self.path.parent)

    def connect(self) -> sqlite3.Connection:
        self._secure_sqlite_files()
        connection = sqlite3.connect(str(self.path), timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA busy_timeout = 5000")
        self._secure_sqlite_files()
        return connection

    def initialize(self) -> int:
        with self.connect() as connection:
            return apply_migrations(connection)

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def table_names(self) -> set[str]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        return {row["name"] for row in rows}
