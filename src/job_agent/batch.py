"""Prepare a ranked list of vacancies and tailored resumes for manual submission."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import hashlib
from pathlib import Path
from urllib.parse import urlsplit

from .candidate.knowledge_base import CandidateKnowledgeBase
from .candidate.provenance import EvidenceService
from .config import ProjectConfig
from .database import ApplicationRepository, CandidateRepository, Database, DocumentRepository, JobRepository
from .discovery.search import is_synthetic_job, target_title_match
from .documents import DocumentGenerationError, DocumentGenerationService, document_is_current
from .evaluation.assessment import JobAssessmentService
from .evaluation.ranking import rank_scores
from .models import ALREADY_APPLIED_STATUSES, JobScore, Market, new_id
from .security.permissions import FilesystemSecurityError, ensure_private_directory, ensure_private_file


CSV_FIELDS = (
    "rank", "job_id", "company", "title", "location", "market", "apply_url", "source_url",
    "score", "technical_fit", "career_fit", "readiness", "immigration_status",
    "missing_required_qualifications", "review_notes", "resume_pdf_path", "resume_docx_path",
)


@dataclass(frozen=True)
class BatchResult:
    csv_path: Path
    prepared: int
    eligible: int
    errors: tuple[str, ...]


class JobBatchService:
    def __init__(self, db: Database, config: ProjectConfig):
        self.db = db
        self.config = config
        self.candidates = CandidateRepository(db)
        self.jobs = JobRepository(db)
        self.documents = DocumentRepository(db)
        paths = config.settings.paths
        self.evidence = EvidenceService(db, paths.evidence_dir, private_root=paths.private_dir)

    def prepare(self, candidate_id: str, number_of_jobs: int, markets: tuple[Market, ...], *,
                observed: set[tuple[str, str]] | None = None,
                min_score: float | None = None) -> BatchResult:
        if number_of_jobs < 1:
            raise ValueError("number_of_jobs must be greater than zero")
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            raise ValueError(f"unknown candidate: {candidate_id}")
        if not candidate.preferences.target_titles:
            raise ValueError("candidate has no target titles")
        threshold = self.config.settings.assessment.consider_threshold if min_score is None else min_score
        if not 0 <= threshold <= 100:
            raise ValueError("min-score must be between 0 and 100")
        excluded = {" ".join(name.casefold().split()) for name in candidate.preferences.excluded_employers}
        applied = {
            app.job_id for app in ApplicationRepository(self.db).list_for_candidate(candidate_id)
            if app.status in ALREADY_APPLIED_STATUSES or app.status.value == "applying"
        }
        jobs = {}
        seen_urls: set[str] = set()
        for job in self.jobs.list_open():
            if (job.country_code not in markets or is_synthetic_job(job) or job.id in applied
                    or not target_title_match(job.title, candidate.preferences.target_titles, include_families=False)
                    or " ".join(job.employer.casefold().split()) in excluded):
                continue
            if observed is not None and (job.source, job.source_job_id) not in observed and (
                "url", job.apply_url
            ) not in observed:
                continue
            try:
                url = urlsplit(job.apply_url)
                valid_link = url.scheme in {"http", "https"} and bool(url.hostname)
            except ValueError:
                valid_link = False
            if not valid_link:
                continue
            if job.apply_url in seen_urls:
                continue
            seen_urls.add(job.apply_url)
            jobs[job.id] = job

        assessor = JobAssessmentService(self.db, self.config, evaluator=None)
        assessments = {}
        scores = []
        for job in jobs.values():
            assessment = assessor.assess(candidate_id, job.id)
            if assessment.overall_score < threshold or assessment.immigration_status == "UNLIKELY":
                continue
            assessments[job.id] = assessment
            scores.append(JobScore(
                job_id=job.id, stage_b_score=assessment.overall_score,
                subscores={"technical_fit": assessment.technical_score,
                           "career_fit": assessment.career_score, "readiness": assessment.readiness_score},
                explanation=assessment.technical_explanation,
                scoring_model=assessment.model_name, prompt_version=assessment.prompt_version,
                scored_at=assessment.created_at, job_description_snapshot="",
            ))

        rows = []
        errors = []
        generator = None
        validation = CandidateKnowledgeBase(candidate).validate_facts()
        for score in rank_scores(scores):
            if len(rows) >= number_of_jobs:
                break
            job = jobs[score.job_id]
            assessment = assessments[job.id]
            try:
                existing = self.documents.list_standalone_resumes(candidate_id, job.id)
                latest = existing[-1] if existing else None
                pdf = None
                report = {}
                if latest and document_is_current(latest, candidate, job, self.evidence):
                    path = Path(latest.file_path)
                    root = self.config.settings.paths.generated_dir.resolve()
                    if (path.resolve().is_relative_to(root) and path.is_file()
                            and hashlib.sha256(path.read_bytes()).hexdigest() == latest.content_hash):
                        pdf = path
                        report = latest.validation_report or {}
                if pdf is None:
                    if generator is None:
                        generator = DocumentGenerationService(
                            self.config.settings.paths.generated_dir, self.documents,
                            evidence_service=self.evidence,
                        )
                    generated = generator.generate_resume(
                        candidate, job, version=(latest.version + 1 if latest else 1),
                    )
                    pdf = Path(generated.pdf_path)
                    report = generated.document_record.validation_report or {}
            except (DocumentGenerationError, FilesystemSecurityError, OSError) as exc:
                errors.append(f"{job.id}: {exc}")
                continue
            matches = assessment.requirement_analysis.get("matches", [])
            missing = [item.get("text", "") for item in matches if item.get("importance") == "required"
                       and item.get("match_status") in {"UNSUPPORTED", "UNKNOWN", "PARTIALLY_SUPPORTED"}]
            notes = list(assessment.missing_information)
            if assessment.immigration_status != "FEASIBLE":
                notes.append("Confirm work authorization and sponsorship requirements.")
            if validation.unverified_fact_ids or validation.unknown_fact_ids:
                notes.append("Review unverified or unknown candidate facts.")
            if missing:
                notes.append("Review unsupported or partially supported required qualifications.")
            if report.get("pdf_non_ascii_replaced"):
                notes.append("PDF replaces non-ASCII characters; check the Unicode-preserving DOCX before submitting.")
            docx_path = report.get("docx_path", "")
            if docx_path:
                path = Path(docx_path)
                if not (path.resolve().is_relative_to(self.config.settings.paths.generated_dir.resolve())
                        and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == report.get("docx_hash")):
                    docx_path = ""
            rows.append({
                "rank": len(rows) + 1, "job_id": job.id, "company": job.employer, "title": job.title,
                "location": job.location_text, "market": job.country_code.value,
                "apply_url": job.apply_url, "source_url": job.posting_url or job.apply_url,
                "score": assessment.overall_score, "technical_fit": assessment.technical_score,
                "career_fit": assessment.career_score, "readiness": assessment.readiness_score,
                "immigration_status": assessment.immigration_status,
                "missing_required_qualifications": " | ".join(missing),
                "review_notes": " | ".join(dict.fromkeys(notes)), "resume_pdf_path": str(pdf.resolve()),
                "resume_docx_path": str(Path(docx_path).resolve()) if docx_path else "",
            })

        folder = ensure_private_directory(self.config.settings.paths.generated_dir / "job-batches")
        csv_path = ensure_private_file(folder / f"{new_id('batch')}.csv", create=True, root=folder)
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        return BatchResult(csv_path.resolve(), len(rows), len(scores), tuple(errors))
