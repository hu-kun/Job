"""Production resume and cover-letter generation.

Generation is deterministic and evidence-first. The LLM/plugin interface is
kept for wording suggestions, but every factual claim emitted here is a
structured DocumentClaim tied to a verified candidate record. Unsupported
claims are rejected, never silently dropped.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
from ..candidate.validation import CandidateKnowledgeBaseValidator, FactVerificationState
from ..database.repositories import DocumentRepository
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
from .render import render_docx, render_pdf
from .validation import (
    DocumentClaim,
    DocumentValidationReport,
    DocumentValidationService,
)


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
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value)[:80] or "document"


class DocumentGenerationService:
    def __init__(
        self,
        output_dir: str | Path,
        document_repository: DocumentRepository | None = None,
        validator: DocumentValidationService | None = None,
        candidate_validator: CandidateKnowledgeBaseValidator | None = None,
    ):
        self.output_dir = Path(output_dir)
        self.document_repository = document_repository
        self.validator = validator or DocumentValidationService()
        self.candidate_validator = candidate_validator or CandidateKnowledgeBaseValidator()

    def generate_resume(
        self,
        candidate: CandidateProfile,
        job: Job,
        *,
        application_id: str | None = None,
        version: int | None = None,
    ) -> GeneratedDocument:
        report = self._validate_candidate(candidate)
        selected_employment = self._select_employment(candidate, job)
        selected_achievements = self._select_achievements(candidate, job)
        selected_skills = self._select_skills(candidate, job)
        selected_education = tuple(
            item for item in candidate.education
            if item.verification_status is VerificationStatus.VERIFIED and item.evidence
        )[:2]
        selected_research = tuple(
            item for item in candidate.research
            if item.verification_status is VerificationStatus.VERIFIED and item.evidence
        )[:2]
        if not any([selected_employment, selected_achievements, selected_skills, selected_education, selected_research]):
            raise InsufficientEvidenceError("No verified candidate evidence is available for a resume.")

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
                lines.append(f"{item.employer} | {item.title} | {dates}".rstrip(" |"))
                claims.append(DocumentClaim(f"{item.id}-employer", "employer", item.employer, item.id))
                claims.append(DocumentClaim(f"{item.id}-title", "title", item.title, item.id))
                if dates:
                    claims.append(DocumentClaim(f"{item.id}-dates", "date_range", dates, item.id))
                if item.summary:
                    lines.append(f"Summary: {item.summary}")
                    claims.append(DocumentClaim(f"{item.id}-summary", "employment_summary", item.summary, item.id))

        if selected_achievements:
            lines.extend(["", "Selected verified achievements"])
            for item in selected_achievements:
                lines.append(f"- {item.description}")
                claims.append(DocumentClaim(f"{item.id}-achievement", "achievement", item.description, item.id))

        if selected_skills:
            lines.extend(["", "Skills"])
            lines.append(", ".join(item.name for item in selected_skills))
            for item in selected_skills:
                claims.append(DocumentClaim(f"{item.id}-skill", "skill", item.name, item.id))

        if selected_education:
            lines.extend(["", "Education"])
            for item in selected_education:
                degree = f" | {item.degree}" if item.degree else ""
                lines.append(f"{item.institution}{degree}")
                claims.append(DocumentClaim(f"{item.id}-education", "education", item.institution, item.id))
                if item.degree:
                    claims.append(DocumentClaim(f"{item.id}-degree", "degree", item.degree, item.id))

        if selected_research:
            lines.extend(["", "Research"])
            for item in selected_research:
                lines.append(f"{item.institution} | {item.role}")
                claims.append(DocumentClaim(f"{item.id}-research", "research", item.institution, item.id))
                if item.role:
                    claims.append(DocumentClaim(f"{item.id}-research-role", "research_role", item.role, item.id))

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
        self._validate_candidate(candidate)
        achievements = self._select_achievements(candidate, job, limit=2)
        skills = self._select_skills(candidate, job, limit=2)
        claims: list[DocumentClaim] = []
        body: list[str] = []
        if achievements:
            for item in achievements:
                body.append(item.description)
                claims.append(DocumentClaim(f"{item.id}-achievement", "achievement", item.description, item.id))
        elif skills:
            for item in skills:
                sentence = f"My verified background includes {item.name}."
                body.append(sentence)
                claims.append(DocumentClaim(f"{item.id}-skill", "skill", item.name, item.id))
        else:
            raise InsufficientEvidenceError("No verified achievement or skill is available for a cover letter.")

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
        employment, _, _ = self._verified_records(candidate)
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
        _, achievements, _ = self._verified_records(candidate)
        job_tokens = _tokens(f"{job.title} {job.description}")
        ranked = sorted(
            achievements,
            key=lambda item: len(_tokens(item.description) & job_tokens),
            reverse=True,
        )
        return tuple(ranked[:limit])

    def _select_skills(self, candidate: CandidateProfile, job: Job, limit: int = 15) -> tuple:
        _, _, skills = self._verified_records(candidate)
        job_tokens = _tokens(f"{job.title} {job.description}")
        ranked = sorted(skills, key=lambda item: len(_tokens(item.name) & job_tokens), reverse=True)
        return tuple(ranked[:limit])

    def _dates(self, start: str | None, end: str | None) -> str:
        if start and end:
            return f"{start} to {end}"
        if start:
            return f"{start} to Present"
        return end or ""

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
        base = self.output_dir / _sanitize(job.id)
        pdf_path = base / f"{document_type.value}-v{version}.pdf"
        docx_path = base / f"{document_type.value}-v{version}.docx"
        pages = render_pdf(text, pdf_path)
        render_docx(text, docx_path)
        pdf_hash = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        docx_hash = hashlib.sha256(docx_path.read_bytes()).hexdigest()
        report_dict = report.as_dict()
        report_dict.update({
            "pdf_path": str(pdf_path),
            "pdf_hash": pdf_hash,
            "pdf_pages": pages,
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
