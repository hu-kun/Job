"""SQLite migrations.

Migration files are SQL files in ``migrations/``. Each migration is executed in
one explicit transaction together with its ``schema_migrations`` record.

``executescript`` is intentionally not used: it cannot guarantee that the SQL
body and migration-history insert commit or roll back together. Statements are
split with ``sqlite3.complete_statement`` and executed one at a time.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3


MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
MIGRATION_PATTERN = re.compile(r"^(?P<version>\d+)_(?P<name>.+)\.sql$")
_PRAGMA_RE = re.compile(
    r"^PRAGMA\s+(foreign_keys|legacy_alter_table)\s*=\s*(ON|OFF|1|0)\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_COMMENT_RE = re.compile(r"--[^\n]*")


class MigrationError(RuntimeError):
    """A migration failed or the database is in an unexpected partial state."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = MIGRATION_PATTERN.match(path.name)
        if not match:
            raise ValueError(f"invalid migration filename: {path.name}")
        migrations.append(
            Migration(
                version=int(match.group("version")),
                name=match.group("name"),
                path=path,
            )
        )
    versions = [migration.version for migration in migrations]
    if len(versions) != len(set(versions)):
        raise ValueError("duplicate migration versions")
    return sorted(migrations, key=lambda migration: migration.version)


def applied_versions(connection: sqlite3.Connection) -> set[int]:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        )
        """
    )
    rows = connection.execute("SELECT version FROM schema_migrations").fetchall()
    return {int(row[0]) for row in rows}


def _split_statements(sql: str) -> list[str]:
    statements: list[str] = []
    buffer: list[str] = []
    for line in sql.splitlines(keepends=True):
        buffer.append(line)
        candidate = "".join(buffer)
        if sqlite3.complete_statement(candidate):
            statement = candidate.strip()
            if statement:
                statements.append(statement)
            buffer = []
    remainder = "".join(buffer).strip()
    if remainder:
        raise MigrationError("migration contains an incomplete SQL statement")
    return statements


def _pragma(statement: str) -> re.Match[str] | None:
    return _PRAGMA_RE.match(_COMMENT_RE.sub("", statement).strip())


def _table_columns(connection: sqlite3.Connection, table: str) -> set[str] | None:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if row is None:
        return None
    return {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}


def _preflight_not_partial(connection: sqlite3.Connection, migration: Migration) -> None:
    """Detect state left by an older/non-atomic run; never attempt repair."""
    if migration.version == 12:
        columns = _table_columns(connection, "candidate_evidence_links")
        if columns is None:
            raise MigrationError(
                "migration 012 cannot run: candidate_evidence_links is missing. "
                "Restore a pre-migration backup or repair the schema manually."
            )
        unexpected = {"reviewed_at", "reviewed_by"} & columns
        if unexpected:
            raise MigrationError(
                "unexpected partial migration 012 state: "
                f"{sorted(unexpected)} already exist but migration 012 is not recorded. "
                "Do not retry automatically; restore a pre-migration backup or repair "
                "the schema manually."
            )
    if migration.version == 13:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        leftovers = {name for name in tables if name in {"jobs_new", "immigration_profiles_new"}}
        if leftovers:
            raise MigrationError(
                "unexpected partial migration 013 state: "
                f"staging tables {sorted(leftovers)} exist. Do not retry automatically; "
                "restore a pre-migration backup or repair the schema manually."
            )
        missing = {"jobs", "immigration_profiles"} - tables
        if missing:
            raise MigrationError(
                "migration 013 cannot run: required tables are missing: "
                f"{sorted(missing)}. Restore a pre-migration backup."
            )
        for table in ("jobs", "immigration_profiles"):
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
            ).fetchone()
            sql = row[0] if row else ""
            if "'HK'" in sql:
                raise MigrationError(
                    f"unexpected state: {table} already supports HK but migration 013 "
                    "is not recorded. Do not retry automatically; restore a pre-migration "
                    "backup or repair the schema manually."
                )


def _execute_statement(connection: sqlite3.Connection, statement: str) -> None:
    """Execute one migration statement.

    Kept as a separate function so tests can inject a failure at a precise point.
    """
    connection.execute(statement)


def _apply_one(connection: sqlite3.Connection, migration: Migration) -> None:
    statements = _split_statements(migration.path.read_text(encoding="utf-8"))
    pragmas = [(match, statement) for statement in statements if (match := _pragma(statement))]
    foreign_keys_off = any(
        match.group(1).lower() == "foreign_keys"
        and match.group(2).upper() in {"OFF", "0"}
        for match, _ in pragmas
    )
    explicit_legacy = any(
        match.group(1).lower() == "legacy_alter_table"
        for match, _ in pragmas
    )
    rebuilds_tables = any("RENAME TO" in statement.upper() for statement in statements)
    use_legacy_alter = explicit_legacy or rebuilds_tables

    original_fk = int(connection.execute("PRAGMA foreign_keys").fetchone()[0])
    original_legacy = int(connection.execute("PRAGMA legacy_alter_table").fetchone()[0])

    if foreign_keys_off:
        connection.execute("PRAGMA foreign_keys = OFF")
    if use_legacy_alter:
        connection.execute("PRAGMA legacy_alter_table = ON")

    try:
        connection.execute("BEGIN IMMEDIATE")
        for statement in statements:
            if _pragma(statement):
                continue
            _execute_statement(connection, statement)
        connection.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
            (migration.version, migration.name),
        )
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise MigrationError(
                "migration would leave foreign-key violations: "
                + ", ".join(str(tuple(row)) for row in violations[:5])
            )
        connection.execute("COMMIT")
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        # PRAGMA changes are connection-local; restore the caller's settings.
        connection.execute(f"PRAGMA foreign_keys = {'ON' if original_fk else 'OFF'}")
        connection.execute(
            f"PRAGMA legacy_alter_table = {'ON' if original_legacy else 'OFF'}"
        )


def apply_migrations(connection: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> int:
    """Apply unapplied migrations atomically, in version order."""
    if connection.in_transaction:
        raise MigrationError("cannot apply migrations inside an existing transaction")
    original_isolation = connection.isolation_level
    connection.isolation_level = None
    try:
        applied = applied_versions(connection)
        count = 0
        for migration in discover_migrations(directory):
            if migration.version in applied:
                continue
            _preflight_not_partial(connection, migration)
            _apply_one(connection, migration)
            count += 1
        return count
    finally:
        connection.isolation_level = original_isolation
