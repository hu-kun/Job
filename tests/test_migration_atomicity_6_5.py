from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from job_agent.database import Database, apply_migrations
from job_agent.database import migrations as migration_module


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "src/job_agent/database/migrations"


def snapshot(path: Path) -> dict:
    c = sqlite3.connect(path)
    out = {
        "migrations": [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")],
        "schema": {
            r[0]: r[1] for r in c.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        },
        "indexes": {
            r[0]: (r[1], r[2]) for r in c.execute(
                "SELECT name, tbl_name, sql FROM sqlite_master "
                "WHERE type='index' AND name NOT LIKE 'sqlite_autoindex_%' ORDER BY name"
            )
        },
        "triggers": {
            r[0]: (r[1], r[2]) for r in c.execute(
                "SELECT name, tbl_name, sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
            )
        },
        "counts": {},
        "hashes": {},
        "fk_check": [tuple(r) for r in c.execute("PRAGMA foreign_key_check")],
        "foreign_keys": c.execute("PRAGMA foreign_keys").fetchone()[0],
        "legacy_alter_table": c.execute("PRAGMA legacy_alter_table").fetchone()[0],
    }
    for table in out["schema"]:
        rows = c.execute(f'SELECT * FROM "{table}"').fetchall()
        out["counts"][table] = len(rows)
        out["hashes"][table] = hashlib.sha256(
            json.dumps([tuple(row) for row in rows], default=str, sort_keys=True).encode()
        ).hexdigest()
    c.close()
    return out


class MigrationAtomicityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-atomic-migrations-")
        self.base_migrations = Path(self.tmp.name) / "base-migrations"
        self.base_migrations.mkdir()
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name.startswith(("012_", "013_", "014_", "015_")):
                continue
            shutil.copy2(path, self.base_migrations / path.name)
        self.db_path = Path(self.tmp.name) / "db.sqlite3"
        self.db = Database(self.db_path)
        with self.db.connect() as connection:
            self.assertEqual(apply_migrations(connection, self.base_migrations), 11)
        self.before = snapshot(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def apply_all(self) -> int:
        with self.db.connect() as connection:
            return apply_migrations(connection)

    def test_successful_sequential_application_preserves_data_and_hk_works(self) -> None:
        self.assertEqual(self.apply_all(), 4)
        after = snapshot(self.db_path)
        self.assertEqual(after["migrations"], list(range(1, 16)))
        self.assertEqual(
            {k: v for k, v in after["counts"].items() if k not in {"schema_migrations", "job_requirement_extractions"}},
            {k: v for k, v in self.before["counts"].items() if k != "schema_migrations"},
        )
        for table in self.before["hashes"]:
            if table not in {"schema_migrations"}:
                self.assertEqual(after["hashes"][table], self.before["hashes"][table], table)
        self.assertEqual(after["indexes"], {
            **self.before["indexes"],
            "ix_candidate_evidence_links_field": (
                "candidate_evidence_links",
                "CREATE INDEX ix_candidate_evidence_links_field\n    ON candidate_evidence_links(candidate_id, record_type, record_id, fact_key)",
            ),
            "ix_job_requirement_extractions_job": (
                "job_requirement_extractions",
                "CREATE INDEX ix_job_requirement_extractions_job\n    ON job_requirement_extractions(job_id, policy_version)",
            ),
            "ix_jobs_reconciliation_scope": (
                "jobs",
                "CREATE INDEX ix_jobs_reconciliation_scope\n    ON jobs(source, source_board, country_code, is_open)",
            ),
        })
        self.assertEqual(after["triggers"], self.before["triggers"])
        self.assertEqual(after["fk_check"], [])
        self.assertEqual(
            after["foreign_keys"], self.before["foreign_keys"]
        )
        self.assertEqual(
            after["legacy_alter_table"], self.before["legacy_alter_table"]
        )

        c = sqlite3.connect(self.db_path)
        with c:
            c.execute(
                "INSERT INTO candidate_profile (id, version, full_name, email) "
                "VALUES ('hk-atomic', 1, 'Synthetic HK', 'hk-atomic@example.test')"
            )
            c.execute(
                "INSERT INTO immigration_profiles "
                "(id, candidate_id, country_code, work_authorization_status, work_permit_eligibility, verification_status) "
                "VALUES ('imm-hk-atomic', 'hk-atomic', 'HK', 'unknown', 'unknown', 'unverified')"
            )
            c.execute(
                "INSERT INTO jobs (id, source, source_job_id, employer, title, description, "
                "location_text, country_code, apply_url, ats_platform, discovered_at, last_seen_at, dedupe_key) "
                "VALUES ('job-hk-atomic', 'test', 'hk-atomic', 'Employer', 'TPM', 'Description', "
                "'Hong Kong', 'HK', 'https://hk-atomic.example.test/job', 'greenhouse', "
                "'2026-12-13T00:00:00Z', '2026-12-13T00:00:00Z', 'test:hk-atomic')"
            )
        self.assertEqual(
            c.execute("SELECT country_code FROM immigration_profiles WHERE id='imm-hk-atomic'").fetchone()[0],
            "HK",
        )
        self.assertEqual(
            c.execute("SELECT country_code FROM jobs WHERE id='job-hk-atomic'").fetchone()[0],
            "HK",
        )
        self.assertEqual(c.execute("PRAGMA foreign_key_check").fetchall(), [])
        c.close()

        self.assertEqual(self.apply_all(), 0)

    def _fail_at(self, failure_index: int, migration_version: int):
        original = migration_module._execute_statement
        calls = {"count": 0}

        def injected(connection, statement):
            calls["count"] += 1
            if calls["count"] == failure_index and migration_version == 12:
                raise RuntimeError("injected 012 failure")
            if calls["count"] == failure_index and migration_version == 13:
                raise RuntimeError("injected 013 failure")
            if calls["count"] == failure_index and migration_version == 14:
                raise RuntimeError("injected 014 failure")
            if calls["count"] == failure_index and migration_version == 15:
                raise RuntimeError("injected 015 failure")
            return original(connection, statement)

        with patch.object(migration_module, "_execute_statement", side_effect=injected):
            with self.assertRaises(RuntimeError):
                self.apply_all()

    def test_012_failure_rolls_back_and_retry_succeeds(self) -> None:
        self._fail_at(1, 12)
        after_failure = snapshot(self.db_path)
        self.assertEqual(after_failure["migrations"], self.before["migrations"])
        self.assertEqual(after_failure["schema"], self.before["schema"])
        self.assertEqual(after_failure["indexes"], self.before["indexes"])
        self.assertEqual(after_failure["triggers"], self.before["triggers"])
        self.assertEqual(after_failure["counts"], self.before["counts"])
        self.assertEqual(after_failure["hashes"], self.before["hashes"])
        self.assertEqual(after_failure["fk_check"], [])
        self.assertEqual(self.apply_all(), 4)
        self.assertIn(12, snapshot(self.db_path)["migrations"])

    def test_013_failure_after_drop_rolls_back_and_retry_succeeds(self) -> None:
        # Apply 012 first, then inject a failure inside 013 after the staging
        # tables have been populated and the original immigration table dropped.
        with self.db.connect() as connection:
            self.assertEqual(
                apply_migrations(
                    connection,
                    self.base_migrations,
                ),
                0,
            )
        # Apply 012 alone with the standard runner.
        only_012 = Path(self.tmp.name) / "only012"
        only_012.mkdir()
        for name in ("012_field_evidence_review.sql",):
            shutil.copy2(MIGRATIONS / name, only_012 / name)
        with self.db.connect() as connection:
            self.assertEqual(apply_migrations(connection, only_012), 1)
        self._fail_at(4, 13)
        after_failure = snapshot(self.db_path)
        # 012 remains applied; 013 did not.
        self.assertIn(12, after_failure["migrations"])
        self.assertNotIn(13, after_failure["migrations"])
        self.assertNotIn("immigration_profiles_new", after_failure["schema"])
        self.assertIn("immigration_profiles", after_failure["schema"])
        self.assertIn("jobs", after_failure["schema"])
        self.assertEqual(after_failure["counts"]["immigration_profiles"], self.before["counts"]["immigration_profiles"])
        self.assertEqual(after_failure["counts"]["jobs"], self.before["counts"]["jobs"])
        for table in self.before["hashes"]:
            if table != "schema_migrations":
                self.assertEqual(after_failure["hashes"][table], self.before["hashes"][table], table)
        self.assertEqual(after_failure["fk_check"], [])
        self.assertEqual(self.apply_all(), 3)
        self.assertIn(13, snapshot(self.db_path)["migrations"])


    def test_012_failure_at_multiple_statements_rolls_back_each_time(self) -> None:
        for failure_index in (1, 2, 3):
            self._fail_at(failure_index, 12)
            after = snapshot(self.db_path)
            self.assertEqual(after["migrations"], self.before["migrations"])
            self.assertEqual(after["schema"], self.before["schema"])
            self.assertEqual(after["indexes"], self.before["indexes"])
            self.assertEqual(after["hashes"], self.before["hashes"])
        self.assertEqual(self.apply_all(), 4)

    def test_013_failure_at_multiple_statements_rolls_back_each_time(self) -> None:
        only_012 = Path(self.tmp.name) / "only012-multi"
        only_012.mkdir()
        shutil.copy2(MIGRATIONS / "012_field_evidence_review.sql", only_012 / "012_field_evidence_review.sql")
        with self.db.connect() as connection:
            self.assertEqual(apply_migrations(connection, only_012), 1)
        for failure_index in (2, 4, 7, 9):
            self._fail_at(failure_index, 13)
            after = snapshot(self.db_path)
            self.assertIn(12, after["migrations"])
            self.assertNotIn(13, after["migrations"])
            self.assertNotIn("immigration_profiles_new", after["schema"])
            self.assertNotIn("jobs_new", after["schema"])
            self.assertIn("immigration_profiles", after["schema"])
            self.assertIn("jobs", after["schema"])
            self.assertEqual(after["counts"]["immigration_profiles"], self.before["counts"]["immigration_profiles"])
            self.assertEqual(after["counts"]["jobs"], self.before["counts"]["jobs"])
            for table in self.before["hashes"]:
                if table != "schema_migrations":
                    self.assertEqual(after["hashes"][table], self.before["hashes"][table], table)
            self.assertEqual(after["fk_check"], [])
        self.assertEqual(self.apply_all(), 3)
        self.assertIn(13, snapshot(self.db_path)["migrations"])

    def test_014_failure_at_each_statement_rolls_back_and_retry_succeeds(self) -> None:
        prior = Path(self.tmp.name) / "prior-migrations"
        prior.mkdir()
        for name in ("012_field_evidence_review.sql", "013_support_hong_kong_market.sql"):
            shutil.copy2(MIGRATIONS / name, prior / name)
        with self.db.connect() as connection:
            self.assertEqual(apply_migrations(connection, prior), 2)
        baseline = snapshot(self.db_path)
        for failure_index in (1, 2, 3):
            self._fail_at(failure_index, 14)
            after = snapshot(self.db_path)
            self.assertEqual(after["migrations"], baseline["migrations"])
            self.assertEqual(after["schema"], baseline["schema"])
            self.assertEqual(after["indexes"], baseline["indexes"])
            self.assertEqual(after["counts"], baseline["counts"])
            self.assertEqual(after["hashes"], baseline["hashes"])
            self.assertEqual(after["fk_check"], [])
        self.assertEqual(self.apply_all(), 2)
        self.assertIn(14, snapshot(self.db_path)["migrations"])

    def test_015_failure_at_each_statement_rolls_back_and_retry_succeeds(self) -> None:
        prior = Path(self.tmp.name) / "prior-reconciliation-migrations"
        prior.mkdir()
        for name in (
            "012_field_evidence_review.sql",
            "013_support_hong_kong_market.sql",
            "014_structured_job_requirements.sql",
        ):
            shutil.copy2(MIGRATIONS / name, prior / name)
        with self.db.connect() as connection:
            self.assertEqual(apply_migrations(connection, prior), 3)
        baseline = snapshot(self.db_path)
        for failure_index in (1, 2, 3):
            self._fail_at(failure_index, 15)
            after = snapshot(self.db_path)
            self.assertEqual(after["migrations"], baseline["migrations"])
            self.assertEqual(after["schema"], baseline["schema"])
            self.assertEqual(after["indexes"], baseline["indexes"])
            self.assertEqual(after["counts"], baseline["counts"])
            self.assertEqual(after["hashes"], baseline["hashes"])
            self.assertEqual(after["fk_check"], [])
        self.assertEqual(self.apply_all(), 1)
        self.assertIn(15, snapshot(self.db_path)["migrations"])

    def test_partial_state_fails_clearly_without_repair(self) -> None:
        with self.db.connect() as connection:
            connection.execute("ALTER TABLE candidate_evidence_links ADD COLUMN reviewed_at TEXT")
            connection.commit()
        with self.assertRaises(migration_module.MigrationError) as raised:
            self.apply_all()
        self.assertIn("partial migration 012", str(raised.exception))
        after = snapshot(self.db_path)
        self.assertNotIn(12, after["migrations"])
        self.assertNotIn("reviewed_by", {row[1] for row in sqlite3.connect(self.db_path).execute("PRAGMA table_info(candidate_evidence_links)")})

    def test_temporary_staging_table_fails_clearly_without_repair(self) -> None:
        with self.db.connect() as connection:
            connection.execute("CREATE TABLE immigration_profiles_new (id TEXT PRIMARY KEY)")
            connection.commit()
        with self.assertRaises(migration_module.MigrationError) as raised:
            self.apply_all()
        self.assertIn("partial migration 013", str(raised.exception))
        after = snapshot(self.db_path)
        self.assertNotIn(13, after["migrations"])
        self.assertIn("immigration_profiles_new", after["schema"])


if __name__ == "__main__":
    unittest.main()
