"""Production resume and cover-letter generation.

Generation is deterministic and evidence-first. The LLM/plugin interface is
kept for wording suggestions, but every factual claim emitted here is a
structured DocumentClaim tied to a candidate record. Unsupported
claims are rejected, never silently dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import os
from pathlib import Path
import re
from ..candidate.facts import is_usable_cv_record
from ..candidate.provenance import EvidenceService
from ..candidate.validation import CandidateKnowledgeBaseValidator, FactVerificationState
from ..database.repositories import DocumentRepository
from ..evaluation.assessment import job_content_hash
from ..models import (
    CandidateProfile,
    DocumentFormat,
    DocumentRecord,
    DocumentType,
    DocumentValidationStatus,
    Job,
    VerificationStatus,
    new_id,
)
from ..security.permissions import (
    FilesystemSecurityError,
    ensure_private_directory,
    ensure_private_file,
)
from .render import render_docx, render_pdf
from .validation import (
    DocumentClaim,
    DocumentValidationReport,
    DocumentValidationService,
)


GENERATION_POLICY_VERSION = "document-generation-v3-private-paths"


class DocumentGenerationError(ValueError):
    pass


class InsufficientEvidenceError(DocumentGenerationError):
    pass


@dataclass(frozen=True)
class GeneratedDocument:
    document_type: DocumentType
    version: int
    text: str
    claims: tuple[DocumentClaim, ...]
    validation_report: DocumentValidationReport
    pdf_path: str
    docx_path: str
    document_record: DocumentRecord | None = None


def _tokens(text: str) -> set[str]:
    stop = {
        "and", "the", "for", "with", "from", "that", "this", "your", "our", "you",
        "are", "will", "have", "has", "job", "role", "team", "work", "working",
    }
    return {word for word in re.findall(r"[a-z0-9+#.]+", text.lower()) if len(word) > 2 and word not in stop}


def _sanitize(value: str) -> str:
    # Retained for display-safe names only. Filesystem paths use opaque hashes.
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value)[:80] or "document"


def _document_scope(candidate_id: str, job_id: str, application_id: str | None) -> str:
    identity = "\0".join((candidate_id, job_id, application_id or ""))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _assert_output_path(path: Path, root: Path) -> None:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=True))
    except (OSError, ValueError):
        raise FilesystemSecurityError("Generated document path escapes its private root.") from None


def _secure_existing_output_tree(root: Path) -> Path:
    root = ensure_private_directory(root)
    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in directories:
            ensure_private_directory(current_path / name, root=root)
        for name in files:
            ensure_private_file(current_path / name, root=root)
    return root


def document_is_current(document, candidate, job, evidence_service=None) -> bool:
    """Reuse only with compatible generation provenance and evidence integrity."""
    if document is None:
        return False
    if getattr(document.validation_status, "value", document.validation_status) != "passed":
        return False
    report = getattr(document, "validation_report", None)
    if not isinstance(report, dict) or report.get("validated") is not True:
        return False
    if not (
        report.get("candidate_version") == candidate.version
        and report.get("job_id") == job.id
        and report.get("job_content_hash") == job_content_hash(job)
        and report.get("generation_policy_version") == GENERATION_POLICY_VERSION
    ):
        return False
    if evidence_service is not None and evidence_service.has_structured_evidence(candidate.id):
        evidence_ids = report.get("generation_evidence_ids")
        if not isinstance(evidence_ids, list) or not evidence_ids:
            return False
        if not all(evidence_service.verify_evidence(candidate.id, evidence_id) for evidence_id in evidence_ids):
            return False
    return True


class DocumentGenerationService:
    def __init__(
        self,
        output_dir: str | Path,
        document_repository: DocumentRepository | None = None,
        validator: DocumentValidationService | None = None,
        candidate_validator: CandidateKnowledgeBaseValidator | None = None,
        evidence_service: EvidenceService | None = None,
    ):
        self.output_dir = Path(output_dir)
        configured_root = self.output_dir.resolve(strict=False)
        if configured_root == Path(configured_root.anchor) or configured_root == Path.home().resolve():
            raise FilesystemSecurityError("Generated-document root is not an application storage directory.")
        self.output_dir = _secure_existing_output_tree(configured_root)
        self.document_repository = document_repository
        self.validator = validator or DocumentValidationService(evidence_service=evidence_service)
        self.candidate_validator = candidate_validator or CandidateKnowledgeBaseValidator()
        self.evidence_service = evidence_service
        self._fact_report = None
        self._fact_report_key = None

    def generate_resume(
        self,
        candidate: CandidateProfile,
        job: Job,
        *,
        application_id: str | None = None,
        version: int | None = None,
    ) -> GeneratedDocument:
        candidate = self._resolve_structured_evidence(candidate)
        report = self._validate_candidate(candidate)
        self._fact_report = report
        self._fact_report_key = (candidate.id, candidate.version)
        selected_employment = self._select_employment(candidate, job)
        selected_achievements = self._select_achievements(candidate, job)
        selected_skills = self._select_skills(candidate, job)
        selected_education = tuple(
            item for item in candidate.education
            if self._field_verified(candidate, "education", item, "institution")
        )[:2]
        selected_research = tuple(
            item for item in candidate.research
            if self._field_verified(candidate, "research", item, "institution")
            and self._field_verified(candidate, "research", item, "role")
        )[:2]
        if not any([selected_employment, selected_achievements, selected_skills, selected_education, selected_research]):
            raise InsufficientEvidenceError("No usable candidate facts are available for a resume.")

        lines: list[str] = [candidate.identity.full_name]
        contact = [candidate.identity.email, candidate.identity.phone, ", ".join(part for part in (candidate.identity.current_city, candidate.identity.current_country) if part)]
        contact.extend([candidate.identity.linkedin_url or "", candidate.identity.github_url or "", candidate.identity.website_url or ""])
        lines.append(" | ".join(part for part in contact if part))
        lines.append("")
        lines.append(f"Target role: {job.title} at {job.employer}")
        claims: list[DocumentClaim] = []

        if selected_employment:
            lines.extend(["", "Experience"])
            for item in selected_employment:
                dates = self._dates(item.start_date, item.end_date)
                date_fields = tuple(
                    name for name in ("start_date", "end_date")
                    if (name == "start_date" and item.start_date) or (name == "end_date" and item.end_date)
                )
                date_verified = bool(dates) and all(
                    self._field_verified(candidate, "employment", item, name)
                    for name in date_fields
                )
                lines.append(f"{item.employer} | {item.title} | {dates if date_verified else ''}".rstrip(" |"))
                claims.append(DocumentClaim(f"{item.id}-employer", "employer", item.employer, item.id, ("employer",)))
                claims.append(DocumentClaim(f"{item.id}-title", "title", item.title, item.id, ("title",)))
                if date_verified:
                    claims.append(DocumentClaim(f"{item.id}-dates", "date_range", dates, item.id, date_fields))
                if item.summary and self._field_verified(candidate, "employment", item, "summary"):
                    lines.append(f"Summary: {item.summary}")
                    claims.append(DocumentClaim(f"{item.id}-summary", "employment_summary", item.summary, item.id, ("summary",)))

        if selected_achievements:
            lines.extend(["", "Selected achievements"])
            for item in selected_achievements:
                lines.append(f"- {item.description}")
                claims.append(DocumentClaim(f"{item.id}-achievement", "achievement", item.description, item.id, ("description",)))

        if selected_skills:
            lines.extend(["", "Skills"])
            lines.append(", ".join(item.name for item in selected_skills))
            for item in selected_skills:
                claims.append(DocumentClaim(f"{item.id}-skill", "skill", item.name, item.id, ("name",)))

        if selected_education:
            lines.extend(["", "Education"])
            for item in selected_education:
                degree_verified = bool(item.degree) and self._field_verified(
                    candidate, "education", item, "degree"
                )
                degree = f" | {item.degree}" if degree_verified else ""
                lines.append(f"{item.institution}{degree}")
                claims.append(DocumentClaim(f"{item.id}-education", "education", item.institution, item.id, ("institution",)))
                if degree_verified:
                    claims.append(DocumentClaim(f"{item.id}-degree", "degree", item.degree, item.id, ("degree",)))

        if selected_research:
            lines.extend(["", "Research"])
            for item in selected_research:
                lines.append(f"{item.institution} | {item.role}")
                claims.append(DocumentClaim(f"{item.id}-research", "research", item.institution, item.id, ("institution",)))
                if item.role:
                    claims.append(DocumentClaim(f"{item.id}-research-role", "research_role", item.role, item.id, ("role",)))

        text = "\n".join(lines).strip() + "\n"
        return self._validate_render_store(
            candidate,
            job,
            DocumentType.RESUME,
            text,
            claims,
            application_id=application_id,
            version=version,
        )

    def generate_cover_letter(
        self,
        candidate: CandidateProfile,
        job: Job,
        *,
        application_id: str | None = None,
        version: int | None = None,
    ) -> GeneratedDocument:
        candidate = self._resolve_structured_evidence(candidate)
        self._fact_report = self._validate_candidate(candidate)
        self._fact_report_key = (candidate.id, candidate.version)
        achievements = self._select_achievements(candidate, job, limit=2)
        skills = self._select_skills(candidate, job, limit=2)
        claims: list[DocumentClaim] = []
        body: list[str] = []
        if achievements:
            for item in achievements:
                body.append(item.description)
                claims.append(DocumentClaim(f"{item.id}-achievement", "achievement", item.description, item.id, ("description",)))
        elif skills:
            for item in skills:
                sentence = f"My verified background includes {item.name}."
                body.append(sentence)
                claims.append(DocumentClaim(f"{item.id}-skill", "skill", item.name, item.id, ("name",)))
        else:
            raise InsufficientEvidenceError("No usable achievement or skill is available for a cover letter.")

        # Deterministic opening: job facts only, no candidate assertions.
        opening = f"I am applying for the {job.title} role at {job.employer}."
        text = (
            "Dear Hiring Team,\n\n"
            f"{opening}\n\n"
            + "\n\n".join(body)
            + "\n\nSincerely,\n"
            + candidate.identity.full_name
            + "\n"
        )
        return self._validate_render_store(
            candidate,
            job,
            DocumentType.COVER_LETTER,
            text,
            claims,
            application_id=application_id,
            version=version,
        )

    def _resolve_structured_evidence(self, candidate: CandidateProfile) -> CandidateProfile:
        """Replace legacy evidence strings with valid structured links.

        When an EvidenceService is injected, structured links are the source of
        truth. A VERIFIED record without a valid linked artifact has its legacy
        evidence cleared so it cannot enter generation.
        """
        if self.evidence_service is None:
            return candidate
        # Legacy fixture profiles have no structured evidence records. Keep
        # their established behavior; once any structured evidence exists for
        # the candidate, links become the strict source of truth.
        if not self.evidence_service.has_structured_evidence(candidate.id):
            return candidate

        field_map = {
            "education": ("institution", "degree", "discipline", "start_date", "end_date", "location"),
            "employment": ("employer", "title", "start_date", "end_date", "location", "summary"),
            "achievement": ("title", "description"),
            "skill": ("name",),
            "research": ("institution", "role", "topic", "description"),
        }

        def resolve(items, record_type: str):
            resolved = []
            for item in items:
                evidence_ids: list[str] = []
                for field_name in field_map[record_type]:
                    evidence_ids.extend(
                        self.evidence_service.valid_field_evidence_ids(
                            candidate.id, record_type, item.id, field_name
                        )
                    )
                evidence = ";".join(dict.fromkeys(evidence_ids)) if evidence_ids else None
                # In strict structured mode record-level VERIFIED is not
                # authoritative; only reviewed field links are.
                resolved.append(replace(
                    item,
                    evidence=evidence,
                    verification_status=VerificationStatus.UNVERIFIED,
                ))
            return tuple(resolved)

        return replace(
            candidate,
            education=resolve(candidate.education, "education"),
            employment=resolve(candidate.employment, "employment"),
            achievements=resolve(candidate.achievements, "achievement"),
            skills=resolve(candidate.skills, "skill"),
            research=resolve(candidate.research, "research"),
        )

    def _field_verified(self, candidate: CandidateProfile, record_type: str, item, field_name: str) -> bool:
        if not getattr(item, field_name, None):
            return False
        key = (candidate.id, candidate.version)
        report = self._fact_report if self._fact_report_key == key else None
        return is_usable_cv_record(
            candidate, record_type, item, validation_report=report
        )

    def _validate_candidate(self, candidate: CandidateProfile):
        report = self.candidate_validator.validate(candidate)
        if not report.passed:
            errors = [issue.message for issue in report.issues if issue.severity == "error"]
            raise DocumentGenerationError("Candidate validation failed: " + "; ".join(errors))
        return report

    def _verified_records(self, candidate: CandidateProfile):
        return (
            tuple(
                item for item in candidate.employment
                if item.verification_status is VerificationStatus.VERIFIED and item.evidence
            ),
            tuple(
                item for item in candidate.achievements
                if item.verification_status is VerificationStatus.VERIFIED and item.evidence
            ),
            tuple(
                item for item in candidate.skills
                if item.verification_status is VerificationStatus.VERIFIED and item.evidence
            ),
        )

    def _select_employment(self, candidate: CandidateProfile, job: Job) -> tuple:
        employment = tuple(
            item for item in candidate.employment
            if self._field_verified(candidate, "employment", item, "employer")
            and self._field_verified(candidate, "employment", item, "title")
        )
        job_tokens = _tokens(f"{job.title} {job.description}")
        ranked = sorted(
            employment,
            key=lambda item: (
                len(_tokens(f"{item.title} {item.summary or ''}") & job_tokens),
                item.start_date or "",
            ),
            reverse=True,
        )
        return tuple(ranked[:4])

    def _select_achievements(self, candidate: CandidateProfile, job: Job, limit: int = 8) -> tuple:
        achievements = tuple(
            item for item in candidate.achievements
            if self._field_verified(candidate, "achievement", item, "description")
        )
        job_tokens = _tokens(f"{job.title} {job.description}")
        ranked = sorted(
            achievements,
            key=lambda item: len(_tokens(item.description) & job_tokens),
            reverse=True,
        )
        return tuple(ranked[:limit])

    def _select_skills(self, candidate: CandidateProfile, job: Job, limit: int = 15) -> tuple:
        skills = tuple(
            item for item in candidate.skills
            if self._field_verified(candidate, "skill", item, "name")
        )
        job_tokens = _tokens(f"{job.title} {job.description}")
        ranked = sorted(skills, key=lambda item: len(_tokens(item.name) & job_tokens), reverse=True)
        return tuple(ranked[:limit])

    def _dates(self, start: str | None, end: str | None) -> str:
        if start and end:
            return f"{start} to {end}"
        if start:
            return f"{start} to Present"
        return end or ""

    def _generation_evidence_ids(self, candidate: CandidateProfile, claims: list[DocumentClaim]) -> list[str]:
        if self.evidence_service is None:
            return []
        record_types = {
            "employer": "employment", "title": "employment",
            "date_range": "employment", "employment_summary": "employment",
            "achievement": "achievement", "skill": "skill",
            "education": "education", "degree": "education",
            "research": "research", "research_role": "research",
        }
        found: set[str] = set()
        for claim in claims:
            record_type = record_types.get(claim.claim_type)
            if not record_type:
                continue
            for field_name in claim.field_names:
                found.update(self.evidence_service.valid_field_evidence_ids(
                    candidate.id, record_type, claim.evidence_id, field_name
                ))
        return sorted(found)

    def _validate_render_store(
        self,
        candidate: CandidateProfile,
        job: Job,
        document_type: DocumentType,
        text: str,
        claims: list[DocumentClaim],
        *,
        application_id: str | None,
        version: int | None,
    ) -> GeneratedDocument:
        report = self.validator.validate(
            text,
            claims,
            candidate,
            candidate_version=candidate.version,
            job_id=job.id,
        )
        if not report.passed:
            raise DocumentGenerationError(
                "Generated document failed factual validation: "
                + "; ".join(finding.reason for finding in report.findings if not finding.passed)
            )

        if version is None:
            version = (
                self.document_repository.next_version(application_id, document_type)
                if self.document_repository is not None and application_id
                else 1
            )
        root = self.output_dir
        base = root / _document_scope(candidate.id, job.id, application_id)
        # Resolve and validate before any renderer creates files. This also
        # rejects symlinked scope directories that point outside the root.
        ensure_private_directory(base, root=root)
        pdf_path = base / f"{document_type.value}-v{version}.pdf"
        docx_path = base / f"{document_type.value}-v{version}.docx"
        _assert_output_path(pdf_path, root)
        _assert_output_path(docx_path, root)
        pages = render_pdf(text, pdf_path)
        render_docx(text, docx_path)
        pdf_hash = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        docx_hash = hashlib.sha256(docx_path.read_bytes()).hexdigest()
        report_dict = report.as_dict()
        report_dict.update({
            "generation_policy_version": GENERATION_POLICY_VERSION,
            "job_content_hash": job_content_hash(job),
            "candidate_version": candidate.version,
            "generation_evidence_ids": self._generation_evidence_ids(candidate, claims),
            "pdf_path": str(pdf_path),
            "pdf_hash": pdf_hash,
            "pdf_pages": pages,
            "pdf_non_ascii_replaced": any(ord(character) > 127 for character in text),
            "docx_path": str(docx_path),
            "docx_hash": docx_hash,
        })
        record = None
        if self.document_repository is not None:
            record = DocumentRecord(
                id=new_id(f"doc_{document_type.value}"),
                application_id=application_id,
                job_id=job.id,
                candidate_id=candidate.id,
                document_type=document_type,
                version=version,
                file_path=str(pdf_path),
                file_format=DocumentFormat.PDF,
                content_hash=pdf_hash,
                validation_status=DocumentValidationStatus.PASSED,
                validation_report=report_dict,
            )
            self.document_repository.create(record)
        return GeneratedDocument(
            document_type=document_type,
            version=version,
            text=text,
            claims=tuple(claims),
            validation_report=report,
            pdf_path=str(pdf_path),
            docx_path=str(docx_path),
            document_record=record,
        )
