from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from job_agent.candidate import CandidateProvenanceService, EvidenceService
from job_agent.config import load_project_config
from job_agent.database import CandidateRepository, Database
from job_agent.fixtures import load_candidate
from job_agent.models import VerificationStatus
from tests.support import ROOT, seed_candidate

ONBOARDING_SCRIPTS = ROOT / "scripts" / "onboarding"
if str(ONBOARDING_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(ONBOARDING_SCRIPTS))
import import_candidate
import ingest_evidence
import inspect_candidate
import review_evidence
import validate_candidate


PDF = b"%PDF-1.4\nonboarding test\n%%EOF\n"
PRIVATE_NAME = "Private Test Name"
PRIVATE_EMAIL = "private-onboarding@example.test"
PRIVATE_PHONE = "+15550009999"


def json_profile(candidate) -> dict:
    from job_agent.fixtures import candidate_to_dict

    data = candidate_to_dict(candidate)
    data["career_preferences"] = data.pop("preferences")
    return data


class OnboardingScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-onboarding-")
        self.project = Path(self.tmp.name) / "project"
        (self.project / "config").mkdir(parents=True)
        for item in (ROOT / "config").glob("*"):
            shutil.copy2(item, self.project / "config" / item.name)
        self.env = patch.dict("os.environ", {"JOB_AGENT_PROJECT_ROOT": str(self.project)})
        self.env.start()
        self.config = load_project_config(self.project)
        self.db_path = self.config.settings.paths.database_path
        self.profile_path = Path(self.tmp.name) / "real_candidate.json"

        base = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        self.candidate = replace(
            base,
            id="cand_real_001",
            identity=replace(
                base.identity,
                full_name=PRIVATE_NAME,
                email=PRIVATE_EMAIL,
                phone=PRIVATE_PHONE,
            ),
        )
        self.profile_path.write_text(
            json.dumps(json_profile(self.candidate), ensure_ascii=False),
            encoding="utf-8",
        )
        self.database: Database | None = None

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def initialize(self) -> Database:
        self.database = Database(self.db_path)
        self.database.initialize()
        return self.database

    def run_script(self, module, argv: list[str]):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = module.main(argv)
        return code, out.getvalue(), err.getvalue()

    def import_args(self, *, dry_run: bool = False) -> list[str]:
        args = [
            "--profile", str(self.profile_path),
            "--actor", "qa-actor",
            "--reason", "onboarding test",
        ]
        if dry_run:
            args.append("--dry-run")
        return args

    def seed_other(self, candidate_id: str, email: str) -> None:
        other = replace(
            self.candidate,
            id=candidate_id,
            identity=replace(self.candidate.identity, email=email),
            education=(), employment=(), achievements=(), skills=(), research=(),
            immigration_profiles=(), resumes=(), cover_letter_templates=(), verified_answers=(),
        )
        seed_candidate(self.database, other)

    def test_validate_without_database_write(self) -> None:
        code, out, err = self.run_script(
            validate_candidate, ["--profile", str(self.profile_path), "--market", "SG"]
        )
        self.assertEqual(code, 0, err)
        self.assertFalse(self.db_path.exists())
        self.assertNotIn(PRIVATE_NAME, out + err)
        self.assertNotIn(PRIVATE_EMAIL, out + err)
        self.assertNotIn(PRIVATE_PHONE, out + err)

    def test_invalid_json_rejected(self) -> None:
        self.profile_path.write_text("{not valid json", encoding="utf-8")
        code, out, err = self.run_script(
            validate_candidate, ["--profile", str(self.profile_path)]
        )
        self.assertEqual(code, 1)
        self.assertIn("invalid", (out + err).lower())

    def test_validate_rejects_other_id_without_flag(self) -> None:
        data = json.loads(self.profile_path.read_text(encoding="utf-8"))
        data["id"] = "not-the-default-id"
        self.profile_path.write_text(json.dumps(data), encoding="utf-8")
        code, out, err = self.run_script(
            validate_candidate, ["--profile", str(self.profile_path)]
        )
        self.assertEqual(code, 1)
        self.assertIn("allow-other-id", err + out)

    def test_existing_candidate_refused(self) -> None:
        db = self.initialize()
        seed_candidate(db, self.candidate)
        code, out, err = self.run_script(import_candidate, self.import_args(dry_run=True))
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        self.assertIsNotNone(CandidateRepository(db).get(self.candidate.id))

    def test_existing_profile_version_and_candidate_refused(self) -> None:
        db = self.initialize()
        CandidateProvenanceService(db).import_json(
            self.profile_path, actor="qa", reason="seed version"
        )
        self.assertIsNotNone(
            CandidateProvenanceService(db).repo.latest_profile_version(self.candidate.id)
        )
        code, out, err = self.run_script(import_candidate, self.import_args(dry_run=True))
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

    def test_duplicate_email_refused(self) -> None:
        db = self.initialize()
        self.seed_other("cand_other_email", PRIVATE_EMAIL)
        code, out, err = self.run_script(import_candidate, self.import_args(dry_run=True))
        self.assertEqual(code, 1)
        self.assertIn("email conflicts", err)
        self.assertIsNone(CandidateRepository(db).get(self.candidate.id))

    def test_dry_run_does_not_import(self) -> None:
        db = self.initialize()
        code, out, err = self.run_script(import_candidate, self.import_args(dry_run=True))
        self.assertEqual(code, 0, err)
        self.assertIn("no database writes", out)
        self.assertIsNone(CandidateRepository(db).get(self.candidate.id))

    def test_import_succeeds_with_unverified_states(self) -> None:
        db = self.initialize()
        code, out, err = self.run_script(import_candidate, self.import_args())
        self.assertEqual(code, 0, err)
        imported = CandidateRepository(db).get(self.candidate.id)
        self.assertIsNotNone(imported)
        self.assertEqual(imported.version, self.candidate.version)
        for item in (
            list(imported.education) + list(imported.employment)
            + list(imported.achievements) + list(imported.skills)
            + list(imported.research) + list(imported.immigration_profiles)
        ):
            self.assertIs(item.verification_status, VerificationStatus.UNVERIFIED)
        self.assertTrue(all(not item.verified for item in imported.verified_answers))
        self.assertTrue(all(not item.verified for item in imported.preferences.salary_expectations))
        self.assertNotIn(PRIVATE_NAME, out + err)
        self.assertNotIn(PRIVATE_EMAIL, out + err)
        self.assertNotIn(PRIVATE_PHONE, out + err)

    def test_ingest_does_not_create_links_or_verification(self) -> None:
        db = self.initialize()
        CandidateProvenanceService(db).import_json(self.profile_path, actor="qa", reason="ingest")
        before = CandidateRepository(db).get(self.candidate.id)
        evidence_path = Path(self.tmp.name) / "artifact.pdf"
        evidence_path.write_bytes(PDF)
        code, out, err = self.run_script(
            ingest_evidence,
            ["--candidate-id", self.candidate.id, "--file", str(evidence_path)],
        )
        self.assertEqual(code, 0, err)
        service = EvidenceService(db, self.project / "data" / "private" / "evidence")
        records = service.repo.list_evidence(self.candidate.id)
        self.assertEqual(len(records), 1)
        links = service.repo.list_links_for_record(
            self.candidate.id, "employment", self.candidate.employment[0].id
        )
        self.assertEqual(links, [])
        after = CandidateRepository(db).get(self.candidate.id)
        self.assertEqual(after.version, before.version)

    def _import_and_evidence(self):
        db = self.initialize()
        CandidateProvenanceService(db).import_json(self.profile_path, actor="qa", reason="review")
        evidence_path = Path(self.tmp.name) / "review.pdf"
        evidence_path.write_bytes(PDF)
        service = EvidenceService(db, self.project / "data" / "private" / "evidence")
        record = service.ingest_file(self.candidate.id, evidence_path)
        return db, service, record

    def test_review_requires_confirmation(self) -> None:
        db, service, evidence = self._import_and_evidence()
        code, out, err = self.run_script(
            review_evidence,
            [
                "--candidate-id", self.candidate.id,
                "--record-type", "employment",
                "--record-id", self.candidate.employment[0].id,
                "--field", "employer",
                "--evidence-id", evidence.id,
                "--actor", "qa-actor",
                "--reason", "review test",
            ],
        )
        self.assertEqual(code, 1)
        self.assertIn("confirmation", err.lower())
        self.assertEqual(
            service.repo.list_links_for_record(
                self.candidate.id, "employment", self.candidate.employment[0].id
            ),
            [],
        )

    def test_review_one_field_does_not_verify_another(self) -> None:
        db, service, evidence = self._import_and_evidence()
        record_id = self.candidate.employment[0].id
        code, out, err = self.run_script(
            review_evidence,
            [
                "--candidate-id", self.candidate.id,
                "--record-type", "employment", "--record-id", record_id,
                "--field", "employer", "--evidence-id", evidence.id,
                "--actor", "qa-actor", "--reason", "review test",
                "--confirm-review",
            ],
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(service.valid_field_evidence_ids(
            self.candidate.id, "employment", record_id, "employer"
        ))
        self.assertEqual(service.valid_field_evidence_ids(
            self.candidate.id, "employment", record_id, "title"
        ), ())

    def test_foreign_or_invalid_evidence_rejected(self) -> None:
        db, service, evidence = self._import_and_evidence()
        other = replace(
            self.candidate, id="cand_foreign",
            identity=replace(self.candidate.identity, email="foreign-onboarding@example.test"),
            education=(), employment=(), achievements=(), skills=(), research=(),
            immigration_profiles=(), resumes=(), cover_letter_templates=(), verified_answers=(),
        )
        seed_candidate(db, other)
        foreign_path = Path(self.tmp.name) / "foreign.pdf"
        foreign_path.write_bytes(PDF + b"foreign")
        foreign = service.ingest_file(other.id, foreign_path)
        code, out, err = self.run_script(
            review_evidence,
            [
                "--candidate-id", self.candidate.id,
                "--record-type", "employment", "--record-id", self.candidate.employment[0].id,
                "--field", "employer", "--evidence-id", foreign.id,
                "--actor", "qa-actor", "--reason", "foreign test",
                "--confirm-review",
            ],
        )
        self.assertEqual(code, 1)
        self.assertIn("does not belong", err)


    def test_evidence_review_rejects_corrupted_and_deleted_evidence(self) -> None:
        db, service, evidence = self._import_and_evidence()
        record_id = self.candidate.employment[0].id
        args = [
            "--candidate-id", self.candidate.id,
            "--record-type", "employment", "--record-id", record_id,
            "--field", "employer", "--evidence-id", evidence.id,
            "--actor", "qa-actor", "--reason", "corrupt test", "--confirm-review",
        ]
        (service.storage.root / evidence.relative_path).write_bytes(b"corrupt")
        code, out, err = self.run_script(review_evidence, args)
        self.assertEqual(code, 1)
        self.assertEqual(
            service.repo.list_links_for_record(self.candidate.id, "employment", record_id), []
        )

        deleted_path = Path(self.tmp.name) / "deleted.pdf"
        deleted_path.write_bytes(PDF + b"deleted")
        deleted = service.ingest_file(self.candidate.id, deleted_path)
        service.delete_evidence(self.candidate.id, deleted.id, actor="qa", reason="test")
        args[args.index("--evidence-id") + 1] = deleted.id
        code, out, err = self.run_script(review_evidence, args)
        self.assertEqual(code, 1)
        self.assertIn("deleted", err.lower())

    def test_write_scripts_fail_closed_without_migration_012(self) -> None:
        from job_agent.database import apply_migrations
        migrations = Path(self.tmp.name) / "migrations-missing-012"
        migrations.mkdir()
        for item in sorted((ROOT / "src/job_agent/database/migrations").glob("0*.sql")):
            if not item.name.startswith("012_"):
                shutil.copy2(item, migrations / item.name)
        db = Database(self.db_path)
        with db.connect() as conn:
            apply_migrations(conn, migrations)
        source = Path(self.tmp.name) / "migration.pdf"
        source.write_bytes(PDF)
        for module, argv in (
            (ingest_evidence, ["--candidate-id", self.candidate.id, "--file", str(source)]),
            (review_evidence, [
                "--candidate-id", self.candidate.id,
                "--record-type", "employment", "--record-id", self.candidate.employment[0].id,
                "--field", "employer", "--evidence-id", "missing",
                "--actor", "qa", "--reason", "test", "--confirm-review",
            ]),
        ):
            code, out, err = self.run_script(module, argv)
            self.assertEqual(code, 1)
            self.assertIn("migration 012", err.lower())

    def test_inspection_does_not_modify_candidate(self) -> None:
        db, service, evidence = self._import_and_evidence()
        before = CandidateRepository(db).get(self.candidate.id)
        code, out, err = self.run_script(
            inspect_candidate, ["--candidate-id", self.candidate.id, "--json"]
        )
        self.assertEqual(code, 0, err)
        after = CandidateRepository(db).get(self.candidate.id)
        self.assertEqual(before.version, after.version)
        self.assertEqual(len(service.repo.list_evidence(self.candidate.id)), 1)
        self.assertNotIn(PRIVATE_NAME, out + err)
        self.assertNotIn(PRIVATE_EMAIL, out + err)

    def test_missing_migration_fails_closed(self) -> None:
        from job_agent.database import apply_migrations
        migrations = Path(self.tmp.name) / "migrations"
        migrations.mkdir()
        for item in sorted((ROOT / "src/job_agent/database/migrations").glob("0*.sql")):
            if item.name.startswith("012_"):
                continue
            shutil.copy2(item, migrations / item.name)
        db = Database(self.db_path)
        with db.connect() as conn:
            applied = apply_migrations(conn, migrations)
        self.assertEqual(applied, 14)
        code, out, err = self.run_script(
            import_candidate, self.import_args(dry_run=True)
        )
        self.assertEqual(code, 1)
        self.assertIn("migration 012", err.lower())
        self.assertTrue(self.db_path.exists())


if __name__ == "__main__":
    unittest.main()
