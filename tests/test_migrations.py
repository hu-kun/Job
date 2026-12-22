from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
import unittest

from job_agent.database import Database


REQUIRED_TABLES = {
    "candidate_profile",
    "achievements",
    "education",
    "employment_history",
    "immigration_profiles",
    "career_preferences",
    "resumes",
    "jobs",
    "job_scores",
    "employer_accounts",
    "documents",
    "applications",
    "application_answers",
    "emails",
    "workflow_events",
    "submission_permissions",
    "audit_logs",
    "candidate_profile_versions",
    "candidate_evidence",
    "candidate_evidence_links",
    "candidate_validation_reports",
    "evidence_deletions",
    "preparation_tasks",
    "job_assessments",
    "application_packages",
    "job_requirement_extractions",
}


class MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-migrations-")
        self.db = Database(Path(self.tmp.name) / "test.sqlite3")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_required_tables_exist(self) -> None:
        self.db.initialize()
        tables = self.db.table_names()
        self.assertTrue(REQUIRED_TABLES.issubset(tables), sorted(REQUIRED_TABLES - tables))
        self.assertIn("schema_migrations", tables)

    def test_migrations_are_idempotent(self) -> None:
        self.assertEqual(self.db.initialize(), 15)
        self.assertEqual(self.db.initialize(), 0)
        with self.db.connect() as conn:
            rows = conn.execute("SELECT version, name FROM schema_migrations ORDER BY version").fetchall()
        self.assertEqual([row["version"] for row in rows], list(range(1, 16)))
        self.assertEqual(rows[-1]["name"], "stale_job_reconciliation")
        with self.db.connect() as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(job_assessments)")}
        self.assertIn("requirement_analysis_json", columns)
        with self.db.connect() as conn:
            job_columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
        self.assertTrue({"source_board", "stale_at"}.issubset(job_columns))

    def test_foreign_keys_are_enforced(self) -> None:
        self.db.initialize()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO applications (
                        id, job_id, candidate_id, status, application_url, ats_platform
                    ) VALUES ('app', 'missing-job', 'missing-candidate', 'discovered', 'https://x.test', 'greenhouse')
                    """
                )

    def test_audit_log_is_append_only(self) -> None:
        self.db.initialize()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO candidate_profile (id, version, full_name, email) VALUES ('c1', 1, 'Synthetic', 's@example.test')"
            )
            conn.execute(
                """
                INSERT INTO jobs (
                    id, source, source_job_id, employer, title, description,
                    location_text, employment_type, work_arrangement, apply_url,
                    ats_platform, discovered_at, last_seen_at, dedupe_key
                ) VALUES (
                    'j1', 'test', '1', 'Synthetic', 'Engineer', 'Synthetic',
                    'Singapore', 'full_time', 'remote', 'https://apply.test/1',
                    'greenhouse', '2026-12-13T00:00:00Z', '2026-12-13T00:00:00Z', 'synthetic|engineer|singapore'
                )
                """
            )
            conn.execute(
                """
                INSERT INTO applications (
                    id, job_id, candidate_id, status, application_url, ats_platform
                ) VALUES ('a1', 'j1', 'c1', 'submitted', 'https://apply.test/1', 'greenhouse')
                """
            )
            conn.execute(
                """
                INSERT INTO audit_logs (
                    id, application_id, job_id, event_type, actor,
                    candidate_profile_version, policy_decision_json, timestamp, record_hash
                ) VALUES ('aud1', 'a1', 'j1', 'submitted', 'system', 1, '{}', '2026-12-13T00:00:00Z', 'hash1')
                """
            )

        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute("UPDATE audit_logs SET actor = 'tampered' WHERE id = 'aud1'")

        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM audit_logs WHERE id = 'aud1'")

    def test_unique_job_constraints(self) -> None:
        self.db.initialize()
        insert = """
            INSERT INTO jobs (
                id, source, source_job_id, employer, title, description,
                location_text, employment_type, work_arrangement, apply_url,
                ats_platform, discovered_at, last_seen_at, dedupe_key
            ) VALUES (?, ?, ?, 'Synthetic', 'Engineer', 'Synthetic',
                'Singapore', 'full_time', 'remote', ?, 'greenhouse',
                '2026-12-13T00:00:00Z', '2026-12-13T00:00:00Z', ?)
        """
        with self.db.transaction() as conn:
            conn.execute(insert, ("j1", "test", "1", "https://apply.test/1", "synthetic|engineer|singapore"))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute(insert, ("j2", "test2", "2", "https://apply.test/2", "synthetic|engineer|singapore"))


if __name__ == "__main__":
    unittest.main()
