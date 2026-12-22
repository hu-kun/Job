from __future__ import annotations

from tests.support import seed_candidate

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from job_agent.candidate import (
    CandidateProvenanceError,
    CandidateProvenanceService,
    EvidenceService,
    EvidenceValidationError,
    ProfileVersionConflict,
)
from job_agent.candidate.provenance import MAX_EVIDENCE_BYTES
from job_agent.database import ApplicationRepository, CandidateRepository, DocumentRepository, JobRepository
from job_agent.fixtures import candidate_to_dict, load_candidate, load_jobs
from job_agent.models import ApplicationStatus, DocumentValidationStatus, VerificationStatus
from tests.support import ROOT, make_application, make_document, temporary_database


PDF = b"%PDF-1.4\nsynthetic evidence\n%%EOF\n"


class CandidateProvenance61Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.candidate = load_candidate(ROOT / "data/candidate/synthetic_candidate.json")
        seed_candidate(self.db, self.candidate)
        self.tmp = tempfile.TemporaryDirectory(prefix="job-agent-evidence-")
        self.evidence_root = Path(self.tmp.name) / "evidence"
        self.provenance = CandidateProvenanceService(self.db)
        self.evidence = EvidenceService(self.db, self.evidence_root)

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)
        self.tmp.cleanup()

    def source(self, name: str, data: bytes) -> Path:
        path = Path(self.tmp.name) / name
        path.write_bytes(data)
        return path

    def test_profile_version_and_validation_report_are_persisted(self) -> None:
        report = self.provenance.save_profile(self.candidate, actor="qa-human", reason="initial import")
        self.assertTrue(report.passed)
        latest = self.provenance.repo.latest_profile_version(self.candidate.id)
        self.assertIsNotNone(latest)
        self.assertEqual(latest.version, 1)
        self.assertEqual(len(latest.snapshot_hash), 64)
        persisted = self.provenance.repo.latest_validation_report(self.candidate.id)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.candidate_version, 1)
        self.assertTrue(persisted.passed)

    def test_candidate_audit_chain_and_rollback(self) -> None:
        self.provenance.save_profile(self.candidate, actor="qa-human", reason="audit profile")
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        self.evidence.link_evidence(self.candidate.id, record.id, "achievement", self.candidate.achievements[0].id)
        self.evidence.delete_evidence(self.candidate.id, record.id, actor="qa-human", reason="audit delete")
        events = self.provenance.audit.audit.list_for_candidate(self.candidate.id)
        self.assertTrue(any(item.event_type == "candidate_profile_version" for item in events))
        self.assertTrue(any(item.event_type == "evidence_ingested" for item in events))
        self.assertTrue(any(item.event_type == "evidence_linked" for item in events))
        self.assertTrue(any(item.event_type == "evidence_deleted" for item in events))
        self.assertTrue(self.provenance.audit.audit.verify_chain())

        before = CandidateRepository(self.db).get(self.candidate.id).version
        updated = replace(self.candidate, version=before + 1, updated_at="2026-12-13T13:00:00Z")
        with patch.object(self.provenance, "_persist_report", side_effect=RuntimeError("rollback")):
            with self.assertRaises(RuntimeError):
                self.provenance.save_profile(updated, actor="qa-human")
        self.assertEqual(CandidateRepository(self.db).get(self.candidate.id).version, before)
        self.assertTrue(self.provenance.audit.audit.verify_chain())

    def test_candidate_audit_candidate_id_is_hash_protected(self) -> None:
        self.provenance.save_profile(self.candidate, actor="qa-human", reason="tamper test")
        self.assertTrue(self.provenance.audit.audit.verify_chain())
        with self.db.transaction() as conn:
            conn.execute("DROP TRIGGER audit_logs_no_update")
            conn.execute("UPDATE audit_logs SET candidate_id = 'tampered' WHERE candidate_id = ?", (self.candidate.id,))
        self.assertFalse(self.provenance.audit.audit.verify_chain())

    def test_verification_and_invalidation_audits_rollback_with_profile(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        self.evidence.link_evidence(
            self.candidate.id, record.id, "achievement", self.candidate.achievements[0].id
        )
        before = CandidateRepository(self.db).get(self.candidate.id).version
        before_events = list(self.provenance.audit.audit.list_for_candidate(self.candidate.id))
        with patch.object(self.evidence.provenance, "_save_profile_conn", side_effect=RuntimeError("profile failure")):
            with self.assertRaises(RuntimeError):
                self.evidence.verify_record(
                    self.candidate.id, "achievement", self.candidate.achievements[0].id,
                    actor="qa-human", reason="rollback verification",
                )
        self.assertEqual(CandidateRepository(self.db).get(self.candidate.id).version, before)
        events = self.provenance.audit.audit.list_for_candidate(self.candidate.id)
        self.assertEqual(len(events), len(before_events))
        self.assertFalse(any(event.event_type == "candidate_fact_verified" for event in events))
        self.assertTrue(self.provenance.audit.audit.verify_chain())

    def test_revocation_audit_rolls_back_with_profile(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        self.evidence.link_evidence(
            self.candidate.id, record.id, "achievement", self.candidate.achievements[0].id
        )
        before = CandidateRepository(self.db).get(self.candidate.id).version
        with patch.object(self.evidence.provenance, "_save_profile_conn", side_effect=RuntimeError("profile failure")):
            with self.assertRaises(RuntimeError):
                self.evidence.delete_evidence(
                    self.candidate.id, record.id, actor="qa-human", reason="rollback revocation"
                )
        self.assertEqual(CandidateRepository(self.db).get(self.candidate.id).version, before)
        events = self.provenance.audit.audit.list_for_candidate(self.candidate.id)
        self.assertFalse(any(event.event_type == "candidate_facts_revoked" for event in events))
        self.assertTrue(self.provenance.audit.audit.verify_chain())

    def test_successful_profile_and_audit_commit_together(self) -> None:
        report = self.provenance.save_profile(self.candidate, actor="qa-human", reason="atomic success")
        self.assertTrue(report.passed)
        version = self.provenance.repo.latest_profile_version(self.candidate.id)
        self.assertIsNotNone(version)
        events = self.provenance.audit.audit.list_for_candidate(self.candidate.id)
        self.assertTrue(any(event.event_type == "candidate_profile_version" for event in events))
        self.assertTrue(self.provenance.audit.audit.verify_chain())

    def test_concurrent_candidate_audit_writes_preserve_chain(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        from job_agent.candidate.provenance import CandidateAuditService
        from job_agent.models import new_id

        audit = CandidateAuditService(self.db)

        def write(index: int):
            return audit.record(
                "candidate_test_event",
                candidate_id=self.candidate.id,
                actor="qa",
                candidate_version=1,
                metadata={"index": index},
                operation_id=new_id("concurrent-audit"),
            )

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(write, range(8)))
        self.assertTrue(audit.audit.verify_chain())

    def test_ordinary_repository_save_never_writes_verified(self) -> None:
        CandidateRepository(self.db).save(self.candidate)
        loaded = CandidateRepository(self.db).get(self.candidate.id)
        self.assertTrue(all(item.verification_status is VerificationStatus.UNVERIFIED for item in loaded.education))
        self.assertTrue(all(item.verification_status is VerificationStatus.UNVERIFIED for item in loaded.employment))
        self.assertTrue(all(not item.verified for item in loaded.verified_answers))

    def test_verification_requires_linked_stored_evidence(self) -> None:
        with self.assertRaises(EvidenceValidationError):
            self.evidence.verify_record(
                self.candidate.id, "achievement", self.candidate.achievements[0].id,
                actor="qa-human", reason="no evidence",
            )
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        self.evidence.link_evidence(
            self.candidate.id, record.id, "achievement", self.candidate.achievements[0].id
        )
        updated = self.evidence.verify_record(
            self.candidate.id, "achievement", self.candidate.achievements[0].id,
            actor="qa-human", reason="verified with evidence",
        )
        self.assertEqual(updated.achievements[0].verification_status, VerificationStatus.VERIFIED)
        persisted = CandidateRepository(self.db).get(self.candidate.id)
        self.assertEqual(persisted.achievements[0].verification_status, VerificationStatus.VERIFIED)
        report = self.provenance.repo.latest_validation_report(self.candidate.id)
        self.assertIsNotNone(report)
        self.assertEqual(report.candidate_version, updated.version)
        events = {event.event_type for event in self.provenance.audit.audit.list_for_candidate(self.candidate.id)}
        self.assertIn("candidate_fact_verified", events)

    def test_profile_version_lookup_and_idempotent_save(self) -> None:
        self.provenance.save_profile(self.candidate, actor="qa-human")
        version = self.provenance.repo.get_profile_version(self.candidate.id, 1)
        self.assertIsNotNone(version)
        self.assertEqual(version.snapshot_hash, self.provenance.repo.latest_profile_version(self.candidate.id).snapshot_hash)
        self.provenance.save_profile(self.candidate, actor="qa-human")
        self.assertEqual(len(self.provenance.repo.latest_profile_version(self.candidate.id).snapshot_hash), 64)

    def test_profile_save_and_bump_require_valid_actor_and_candidate(self) -> None:
        with self.assertRaises(CandidateProvenanceError):
            self.provenance.save_profile(self.candidate, actor=" ")
        with self.assertRaises(CandidateProvenanceError):
            self.provenance.bump_version("missing-candidate", actor="qa-human", reason="x")
        with self.assertRaises(CandidateProvenanceError):
            self.provenance.export_profile("missing-candidate")

    def test_profile_save_rolls_back_on_persistence_failure(self) -> None:
        updated = replace(self.candidate, version=2, updated_at="2026-12-13T12:00:00Z")
        with patch.object(self.provenance, "_persist_report", side_effect=RuntimeError("report failure")):
            with self.assertRaises(RuntimeError):
                self.provenance.save_profile(updated, actor="qa-human")
        self.assertEqual(CandidateRepository(self.db).get(self.candidate.id).version, 1)

    def test_invalid_import_json_is_rejected(self) -> None:
        bad = Path(self.tmp.name) / "bad.json"
        bad.write_text("[]", encoding="utf-8")
        with self.assertRaises(CandidateProvenanceError):
            self.provenance.import_json(bad, actor="qa-human", reason="bad")
        with self.assertRaises(CandidateProvenanceError):
            self.provenance.import_json(Path(self.tmp.name) / "missing.json", actor="qa-human", reason="bad")

    def test_profile_version_conflict_is_rejected(self) -> None:
        self.provenance.save_profile(self.candidate, actor="qa-human")
        changed = replace(self.candidate, identity=replace(self.candidate.identity, preferred_name="Changed"))
        with self.assertRaises(ProfileVersionConflict):
            self.provenance.save_profile(changed, actor="qa-human")

    def test_import_downgrades_verified_assertions(self) -> None:
        imported_path = Path(self.tmp.name) / "candidate.json"
        imported_path.write_text(json.dumps(candidate_to_dict(self.candidate), default=str), encoding="utf-8")
        imported = self.provenance.import_json(imported_path, actor="qa-human", reason="local import")
        self.assertTrue(all(item.verification_status is VerificationStatus.UNVERIFIED for item in imported.education))
        self.assertTrue(all(item.verification_status is VerificationStatus.UNVERIFIED for item in imported.employment))
        self.assertTrue(all(not item.verified for item in imported.verified_answers))
        self.assertTrue(all(not item.verified for item in imported.preferences.salary_expectations))
        report = self.provenance.repo.latest_validation_report(imported.id)
        self.assertIsNotNone(report)
        events = {event.event_type for event in self.provenance.audit.audit.list_for_candidate(imported.id)}
        self.assertIn("candidate_profile_imported", events)

    def test_evidence_ingest_read_and_duplicate(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source, source_label="reference.pdf")
        self.assertEqual(record.content_hash, hashlib.sha256(PDF).hexdigest())
        self.assertFalse(Path(record.relative_path or "").is_absolute())
        self.assertEqual(self.evidence.read_evidence(self.candidate.id, record.id), PDF)
        self.assertTrue(self.evidence.verify_evidence(self.candidate.id, record.id))
        duplicate = self.evidence.ingest_file(self.candidate.id, source)
        self.assertEqual(duplicate.id, record.id)
        self.assertEqual(len(self.evidence.repo.list_evidence(self.candidate.id)), 1)

    def test_evidence_reference_and_validation_paths(self) -> None:
        external = self.evidence.ingest_reference(
            self.candidate.id, "external_url", "https://example.test/evidence"
        )
        self.assertEqual(self.evidence.read_evidence(self.candidate.id, external.id), "https://example.test/evidence")
        self.assertFalse(self.evidence.verify_evidence(self.candidate.id, external.id))
        duplicate = self.evidence.ingest_reference(
            self.candidate.id, "external_url", "https://example.test/evidence"
        )
        self.assertEqual(duplicate.id, external.id)
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_reference(self.candidate.id, "stored_artifact", "x")
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_reference(self.candidate.id, "external_url", " ")
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_reference("missing", "external_url", "https://example.test")
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file("missing", self.source("missing.pdf", PDF))
        with self.assertRaises(EvidenceValidationError):
            self.evidence.delete_evidence(self.candidate.id, "missing", actor="qa-human", reason="x")

    def test_evidence_type_and_text_validation(self) -> None:
        text = self.evidence.ingest_file(self.candidate.id, self.source("reference.txt", "hello".encode()))
        self.assertEqual(self.evidence.read_evidence(self.candidate.id, text.id), b"hello")
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, self.source("bad.txt", b"\xff"))
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, self.source("bad.png", b"not png"))
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, self.source("bad.jpg", b"not jpeg"))
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, Path(self.tmp.name))

    def test_evidence_link_validation_and_duplicate(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        with self.assertRaises(EvidenceValidationError):
            self.evidence.link_evidence(self.candidate.id, record.id, "not-a-type", "x")
        with self.assertRaises(EvidenceValidationError):
            self.evidence.link_evidence(self.candidate.id, record.id, "skill", "missing-skill")
        first = self.evidence.link_evidence(self.candidate.id, record.id, "skill", self.candidate.skills[0].id)
        second = self.evidence.link_evidence(self.candidate.id, record.id, "skill", self.candidate.skills[0].id)
        self.assertEqual(first.id, second.id)
        self.assertEqual(len(self.evidence.repo.list_links(self.candidate.id, record.id)), 1)

    def test_concurrent_duplicate_evidence_ingestion_is_one_record(self) -> None:
        source = self.source("reference.pdf", PDF)

        def ingest():
            return self.evidence.ingest_file(self.candidate.id, source)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = [future.result(timeout=20) for future in [executor.submit(ingest), executor.submit(ingest)]]
        self.assertEqual(first.id, second.id)
        self.assertEqual(len(self.evidence.repo.list_evidence(self.candidate.id)), 1)

    def test_concurrent_profile_version_creation_is_consistent(self) -> None:
        def save(name: str):
            candidate = replace(
                self.candidate,
                version=2,
                identity=replace(self.candidate.identity, preferred_name=name),
            )
            try:
                self.provenance.save_profile(candidate, actor="qa-human", reason=name)
                return "saved"
            except Exception as exc:
                return type(exc).__name__

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = [future.result(timeout=20) for future in [executor.submit(save, "A"), executor.submit(save, "B")]]
        self.assertIn("saved", results)
        latest = self.provenance.repo.latest_profile_version(self.candidate.id)
        self.assertIsNotNone(latest)
        self.assertEqual(latest.version, 2)
        self.assertTrue(self.provenance.audit.audit.verify_chain())

    def test_export_deleted_evidence_keeps_metadata_only(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        self.evidence.delete_evidence(self.candidate.id, record.id, actor="qa-human", reason="export after delete")
        exported = self.provenance.export_profile(self.candidate.id)
        evidence = exported["evidence"][0]
        self.assertEqual(evidence["content_hash"], record.content_hash)
        self.assertIsNotNone(evidence["deleted_at"])
        self.assertNotIn("content", evidence)

    def test_evidence_ownership_rejects_other_candidate(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        other = replace(
            self.candidate,
            id="candidate-other",
            identity=replace(self.candidate.identity, email="other@example.test"),
            education=(),
            employment=(),
            achievements=(),
            skills=(),
            research=(),
            immigration_profiles=(),
            resumes=(),
            cover_letter_templates=(),
            verified_answers=(),
        )
        CandidateRepository(self.db).save(other)
        with self.assertRaises(EvidenceValidationError):
            self.evidence.read_evidence(other.id, record.id)
        with self.assertRaises(EvidenceValidationError):
            self.evidence.link_evidence(other.id, record.id, "achievement", self.candidate.achievements[0].id)

    def test_evidence_type_size_and_symlink_validation(self) -> None:
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, self.source("bad.exe", b"MZ"))
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, self.source("bad.pdf", b"not pdf"))
        oversize = self.source("large.txt", b"x" * (MAX_EVIDENCE_BYTES + 1))
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, oversize)
        target = self.source("target.pdf", PDF)
        link = Path(self.tmp.name) / "link.pdf"
        link.symlink_to(target)
        with self.assertRaises(EvidenceValidationError):
            self.evidence.ingest_file(self.candidate.id, link)

    def test_evidence_link_and_invalidation(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        link = self.evidence.link_evidence(
            self.candidate.id,
            record.id,
            "achievement",
            self.candidate.achievements[0].id,
            fact_key="achievement:ach_synthetic_001:description",
        )
        self.assertEqual(link.evidence_id, record.id)
        updated = CandidateRepository(self.db).get(self.candidate.id)
        self.assertGreater(updated.version, self.candidate.version)
        reports = self.provenance.repo.latest_validation_report(self.candidate.id)
        self.assertIsNotNone(reports)
        self.assertEqual(reports.candidate_version, updated.version)

    def test_repeated_reconciliation_after_invalidation_is_idempotent(self) -> None:
        from job_agent.candidate.provenance import EvidenceDeletionRecord
        from job_agent.models import new_id, utc_now

        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        deletion = self.evidence.repo.request_deletion(
            EvidenceDeletionRecord(
                id=new_id("evidence_deletion"),
                candidate_id=self.candidate.id,
                evidence_id=record.id,
                relative_path=record.relative_path,
                content_hash=record.content_hash,
                status="requested",
                reason="simulated crash after invalidation",
                actor="qa-human",
                requested_at=utc_now(),
                invalidated_at=None,
                artifact_deleted_at=None,
                completed_at=None,
                last_error=None,
            )
        )
        self.evidence.repo.mark_evidence_deleted(self.candidate.id, record.id)
        links = tuple(self.evidence.repo.list_links(self.candidate.id, record.id))
        updated = self.evidence.invalidate_for_evidence_change(
            self.candidate.id,
            reason="simulated crash after invalidation",
            actor="qa-human",
            downgrade_links=links,
            operation_id=deletion.id,
        )
        version = updated.version
        self.assertEqual(self.evidence.reconcile_deletions(), 1)
        self.assertEqual(self.evidence.reconcile_deletions(), 0)
        self.assertEqual(CandidateRepository(self.db).get(self.candidate.id).version, version)
        profile_events = [
            event for event in self.provenance.audit.audit.list_for_candidate(self.candidate.id)
            if event.event_type == "candidate_profile_version"
        ]
        self.assertEqual(len(profile_events), 1)

    def test_evidence_deletion_reconciles_after_invalidation_failure(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        file_path = self.evidence_root / (record.relative_path or "")
        with patch.object(self.evidence, "invalidate_for_evidence_change", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.evidence.delete_evidence(self.candidate.id, record.id, actor="qa-human", reason="crash")
        self.assertTrue(file_path.exists())
        self.assertEqual(self.evidence.reconcile_deletions(), 1)
        self.assertFalse(file_path.exists())
        deletion = self.evidence.repo.get_deletion(self.candidate.id, record.id)
        self.assertEqual(deletion.status, "completed")

    def test_evidence_deletion_reconciles_after_artifact_failure(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        file_path = self.evidence_root / (record.relative_path or "")
        with patch.object(self.evidence.storage, "secure_delete", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.evidence.delete_evidence(self.candidate.id, record.id, actor="qa-human", reason="crash")
        self.assertTrue(file_path.exists())
        self.assertEqual(self.evidence.reconcile_deletions(), 1)
        self.assertFalse(file_path.exists())

    def test_interrupted_after_artifact_deletion_completes_on_reconcile(self) -> None:
        from job_agent.candidate.provenance import EvidenceDeletionRecord
        from job_agent.models import new_id, utc_now

        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        deletion = self.evidence.repo.request_deletion(
            EvidenceDeletionRecord(
                id=new_id("evidence_deletion"),
                candidate_id=self.candidate.id,
                evidence_id=record.id,
                relative_path=record.relative_path,
                content_hash=record.content_hash,
                status="artifact_deleted",
                reason="simulated crash",
                actor="qa-human",
                requested_at=utc_now(),
                invalidated_at=utc_now(),
                artifact_deleted_at=utc_now(),
                completed_at=None,
                last_error=None,
            )
        )
        self.evidence.storage.secure_delete(record.relative_path or "")
        self.evidence.repo.mark_evidence_deleted(self.candidate.id, record.id)
        self.assertEqual(self.evidence.reconcile_deletions(), 1)
        self.assertEqual(self.evidence.repo.get_deletion(self.candidate.id, record.id).status, "completed")

    def test_shared_content_addressed_artifact_is_not_deleted(self) -> None:
        source = self.source("reference.pdf", PDF)
        first = self.evidence.ingest_file(self.candidate.id, source)
        other = replace(
            self.candidate,
            id="candidate-shared",
            identity=replace(self.candidate.identity, email="shared@example.test"),
            education=(), employment=(), achievements=(), skills=(), research=(),
            immigration_profiles=(), resumes=(), cover_letter_templates=(), verified_answers=(),
        )
        CandidateRepository(self.db).save(other)
        second = self.evidence.ingest_file(other.id, source)
        self.assertEqual(first.relative_path, second.relative_path)
        file_path = self.evidence_root / (first.relative_path or "")
        self.evidence.delete_evidence(self.candidate.id, first.id, actor="qa-human", reason="one owner")
        self.assertTrue(file_path.exists())
        self.assertEqual(self.evidence.read_evidence(other.id, second.id), PDF)
        deletion = self.evidence.repo.get_deletion(self.candidate.id, first.id)
        self.assertEqual(deletion.status, "completed")

    def test_completed_deletion_is_idempotent(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        self.evidence.delete_evidence(self.candidate.id, record.id, actor="qa-human", reason="first")
        self.evidence.delete_evidence(self.candidate.id, record.id, actor="qa-human", reason="second")
        self.assertEqual(self.evidence.repo.get_deletion(self.candidate.id, record.id).status, "completed")

    def test_evidence_change_invalidates_documents(self) -> None:
        job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_cn_data_001")
        JobRepository(self.db).upsert(job)
        application = make_application(job=job, candidate_id=self.candidate.id)
        ApplicationRepository(self.db).create(application)
        document = make_document(
            candidate_id=self.candidate.id,
            application_id=application.id,
            job_id=job.id,
        )
        DocumentRepository(self.db).create(document)
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        self.evidence.link_evidence(self.candidate.id, record.id, "achievement", self.candidate.achievements[0].id)
        stored = DocumentRepository(self.db).list_for_application(application.id)
        self.assertEqual(stored[0].validation_status, DocumentValidationStatus.PENDING)

    def test_evidence_deletion_invalidates_and_removes_file(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source)
        file_path = self.evidence_root / (record.relative_path or "")
        self.assertTrue(file_path.exists())
        self.evidence.link_evidence(
            self.candidate.id, record.id, "achievement", self.candidate.achievements[0].id
        )
        self.evidence.delete_evidence(self.candidate.id, record.id, actor="qa-human", reason="delete test")
        self.assertFalse(file_path.exists())
        with self.assertRaises(EvidenceValidationError):
            self.evidence.read_evidence(self.candidate.id, record.id)
        updated = CandidateRepository(self.db).get(self.candidate.id)
        self.assertEqual(updated.achievements[0].verification_status, VerificationStatus.UNVERIFIED)
        events = {event.event_type for event in self.provenance.audit.audit.list_for_candidate(self.candidate.id)}
        self.assertIn("candidate_facts_revoked", events)

    def test_failed_evidence_insert_removes_new_file_and_can_retry(self) -> None:
        source = self.source("reference.pdf", PDF)
        with patch.object(self.evidence.repo, "insert_evidence", side_effect=RuntimeError("db down")):
            with self.assertRaises(RuntimeError):
                self.evidence.ingest_file(self.candidate.id, source)
        files = list((self.evidence_root / "objects").rglob("*.pdf")) if (self.evidence_root / "objects").exists() else []
        self.assertEqual(files, [])
        record = self.evidence.ingest_file(self.candidate.id, source)
        self.assertTrue(self.evidence.verify_evidence(self.candidate.id, record.id))

    def test_export_contains_relative_evidence_paths_only(self) -> None:
        source = self.source("reference.pdf", PDF)
        record = self.evidence.ingest_file(self.candidate.id, source, source_label="reference.pdf")
        self.provenance.save_profile(self.candidate, actor="qa-human")
        exported = self.provenance.export_profile(self.candidate.id)
        self.assertEqual(exported["schema_version"], 1)
        self.assertNotIn(str(self.evidence_root), json.dumps(exported))
        self.assertEqual(exported["profile"]["id"], self.candidate.id)
        self.assertEqual(exported["evidence"][0]["content_hash"], record.content_hash)


if __name__ == "__main__":
    unittest.main()
