from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import hashlib
import os
import stat
import tempfile
import unittest

from job_agent.database import Database
from job_agent.documents import DocumentGenerationService
from job_agent.documents.generation import _document_scope
from job_agent.documents.render import render_docx, render_pdf
from job_agent.fixtures import load_candidate, load_jobs
from job_agent.security.permissions import FilesystemSecurityError
from tests.support import ROOT


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class FilesystemSecurity6BTests(unittest.TestCase):
    def test_database_and_application_directory_are_private(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-db-permissions-") as tmp:
            directory = Path(tmp) / "private-db"
            db = Database(directory / "test.sqlite3")
            self.assertEqual(mode(directory), 0o700)
            self.assertEqual(mode(db.path), 0o600)
            db.initialize()
            self.assertEqual(mode(db.path), 0o600)

    def test_existing_database_is_secured_on_open(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-db-existing-") as tmp:
            directory = Path(tmp) / "private-db"
            directory.mkdir(mode=0o755)
            path = directory / "test.sqlite3"
            path.touch(mode=0o644)
            os.chmod(path, 0o644)
            os.chmod(directory, 0o755)
            db = Database(path)
            with db.connect():
                pass
            self.assertEqual(mode(directory), 0o700)
            self.assertEqual(mode(path), 0o600)

    def test_wal_and_shm_are_private_when_created(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-db-sidecars-") as tmp:
            db = Database(Path(tmp) / "test.sqlite3")
            first = db.connect()
            first.execute("CREATE TABLE private_data (value TEXT)")
            first.execute("INSERT INTO private_data VALUES ('x')")
            second = db.connect()
            self.assertTrue(Path(str(db.path) + "-wal").exists())
            self.assertTrue(Path(str(db.path) + "-shm").exists())
            for suffix in ("-wal", "-shm"):
                path = Path(str(db.path) + suffix)
                if path.exists():
                    self.assertEqual(mode(path), 0o600)
            second.close()
            first.close()

    def test_renderers_secure_directory_pdf_and_docx(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-render-permissions-") as tmp:
            output = Path(tmp) / "generated"
            pdf = output / "resume.pdf"
            docx = output / "resume.docx"
            render_pdf("private text", pdf)
            render_docx("private text", docx)
            self.assertEqual(mode(output), 0o700)
            self.assertEqual(mode(pdf), 0o600)
            self.assertEqual(mode(docx), 0o600)

    def test_existing_generated_files_are_secured_without_touching_sibling_dirs(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-existing-docs-") as tmp:
            base = Path(tmp)
            output = base / "generated"
            scope = output / "old-job-folder"
            scope.mkdir(parents=True)
            old_doc = scope / "resume.pdf"
            old_doc.write_bytes(b"existing app document")
            os.chmod(output, 0o755)
            os.chmod(scope, 0o755)
            os.chmod(old_doc, 0o644)
            sibling = base / "user-files"
            sibling.mkdir(mode=0o755)
            os.chmod(sibling, 0o755)

            DocumentGenerationService(output)

            self.assertEqual(mode(output), 0o700)
            self.assertEqual(mode(scope), 0o700)
            self.assertEqual(mode(old_doc), 0o600)
            self.assertEqual(mode(sibling), 0o755)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-doc-paths-")
        self.output = Path(self.tmp.name) / "generated"
        self.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        self.job = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")[0]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def generate(self, candidate=None, job=None):
        return DocumentGenerationService(self.output).generate_resume(
            candidate or self.candidate,
            job or self.job,
        )

    def test_untrusted_job_ids_cannot_escape_generated_root(self) -> None:
        for job_id in ("..", "/tmp/outside", "nested/job", "nested\\job", "%2e%2e%2foutside"):
            with self.subTest(job_id=job_id):
                generated = self.generate(job=replace(self.job, id=job_id))
                for name in (generated.pdf_path, generated.docx_path):
                    self.assertTrue(Path(name).resolve().is_relative_to(self.output.resolve()))

    def test_candidate_outputs_are_isolated_and_repeatable(self) -> None:
        first = self.generate()
        first_bytes = Path(first.docx_path).read_bytes()
        second = self.generate()
        self.assertEqual(first.docx_path, second.docx_path)
        self.assertEqual(first_bytes, Path(first.docx_path).read_bytes())

        other = replace(
            self.candidate,
            id="cand_other_test",
            identity=replace(self.candidate.identity, full_name="Other Test Candidate"),
        )
        other_doc = self.generate(candidate=other)
        self.assertNotEqual(first.docx_path, other_doc.docx_path)
        self.assertEqual(first_bytes, Path(first.docx_path).read_bytes())

    def test_symlinked_scope_outside_root_fails_closed(self) -> None:
        scope = _document_scope(self.candidate.id, self.job.id, None)
        self.output.mkdir(mode=0o700)
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir(mode=0o700)
        (self.output / scope).symlink_to(outside, target_is_directory=True)
        with self.assertRaises(FilesystemSecurityError):
            self.generate()


if __name__ == "__main__":
    unittest.main()
