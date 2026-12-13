"""Production-shaped local workflow orchestration.

The orchestrator wires existing production services together. It does not
duplicate scoring, eligibility, policy, document validation, or submission
logic, and it never authorizes or submits an application.

Dry-run mode still discovers, normalizes, deduplicates, validates candidate
facts, evaluates and scores jobs, and generates/validates documents in a local
output directory. It does not create application or document database records.
Normal mode persists jobs, scores, applications, documents and policy
evaluations in SQLite; human authorization remains a separate explicit step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from ..applications.submission_service import SubmissionService
from ..candidate.knowledge_base import CandidateKnowledgeBase
from ..candidate.validation import CandidateValidationReport
from ..config import ProjectConfig
from ..database.connection import Database
from ..database.repositories import (
    ApplicationRepository,
    CandidateRepository,
    DocumentRepository,
    JobRepository,
    JobScoreRepository,
)
from ..discovery.ingestion import DiscoveryIngestionService
from ..discovery.interfaces import JobDiscoverySource
from ..documents import DocumentGenerationService
from ..evaluation import JobEvaluationService, rank_scores
from ..evaluation.interfaces import JobEvaluator
from ..models import (
    ApplicationRecord,
    ApplicationStatus,
    DocumentRecord,
    DocumentType,
    DocumentValidationStatus,
    Job,
    JobScore,
    new_id,
)


class WorkflowError(RuntimeError):
    pass


@dataclass(frozen=True)
class WorkflowOptions:
    dry_run: bool = True
    max_jobs: int | None = None
    min_score: float = 70.0
    regenerate_documents: bool = False


@dataclass(frozen=True)
class DocumentOutcome:
    document_type: str
    version: int | None
    pdf_path: str | None
    docx_path: str | None
    validation_status: str | None
    claims_checked: int | None
    passed: bool
    error: str | None = None
    reused: bool = False


@dataclass(frozen=True)
class JobOutcome:
    job_id: str
    employer: str
    title: str
    market: str | None
    outcome: str
    reasons: tuple[str, ...] = ()
    eligibility_passed: bool | None = None
    eligibility_review_required: bool | None = None
    score: float | None = None
    score_band: str | None = None
    application_id: str | None = None
    application_status: str | None = None
    application_version: int | None = None
    documents: tuple[DocumentOutcome, ...] = ()
    submission_decision: str | None = None
    eligible_for_human_review: bool | None = None
    skipped_steps: tuple[str, ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class WorkflowResult:
    dry_run: bool
    discovered: int
    unique: int
    persisted: int
    candidate_id: str
    candidate_valid: bool
    candidate_issues: tuple[str, ...]
    job_outcomes: tuple[JobOutcome, ...]
    rankings: tuple[str, ...]
    errors: tuple[str, ...] = ()
    skipped_steps: tuple[str, ...] = ()

    @property
    def processed(self) -> int:
        return len(self.job_outcomes)

    @property
    def excluded(self) -> int:
        return sum(1 for item in self.job_outcomes if item.outcome == "excluded")

    @property
    def review_required(self) -> int:
        return sum(1 for item in self.job_outcomes if item.outcome in {"review_required", "candidate_review"})

    @property
    def eligible_for_human_review(self) -> int:
        return sum(1 for item in self.job_outcomes if item.eligible_for_human_review)

    @property
    def documents_generated(self) -> int:
        return sum(1 for item in self.job_outcomes for document in item.documents if not document.reused)

    @property
    def documents_passed(self) -> int:
        return sum(1 for item in self.job_outcomes for document in item.documents if document.passed)

    @property
    def documents_failed(self) -> int:
        return sum(1 for item in self.job_outcomes for document in item.documents if not document.passed)

    def as_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "discovered": self.discovered,
            "unique": self.unique,
            "persisted": self.persisted,
            "processed": self.processed,
            "excluded": self.excluded,
            "review_required": self.review_required,
            "eligible_for_human_review": self.eligible_for_human_review,
            "documents_generated": self.documents_generated,
            "documents_passed": self.documents_passed,
            "documents_failed": self.documents_failed,
            "candidate_id": self.candidate_id,
            "candidate_valid": self.candidate_valid,
            "candidate_issues": list(self.candidate_issues),
            "errors": list(self.errors),
            "skipped_steps": list(self.skipped_steps),
            "rankings": list(self.rankings),
            "jobs": [
                {
                    "job_id": item.job_id,
                    "employer": item.employer,
                    "title": item.title,
                    "market": item.market,
                    "outcome": item.outcome,
                    "reasons": list(item.reasons),
                    "eligibility_passed": item.eligibility_passed,
                    "eligibility_review_required": item.eligibility_review_required,
                    "score": item.score,
                    "score_band": item.score_band,
                    "application_id": item.application_id,
                    "application_status": item.application_status,
                    "application_version": item.application_version,
                    "submission_decision": item.submission_decision,
                    "eligible_for_human_review": item.eligible_for_human_review,
                    "skipped_steps": list(item.skipped_steps),
                    "error": item.error,
                    "documents": [
                        {
                            "document_type": document.document_type,
                            "version": document.version,
                            "pdf_path": document.pdf_path,
                            "docx_path": document.docx_path,
                            "validation_status": document.validation_status,
                            "claims_checked": document.claims_checked,
                            "passed": document.passed,
                            "error": document.error,
                            "reused": document.reused,
                        }
                        for document in item.documents
                    ],
                }
                for item in self.job_outcomes
            ],
        }


class WorkflowOrchestrator:
    def __init__(
        self,
        db: Database,
        config: ProjectConfig,
        *,
        output_dir: str | Path,
        evaluator: JobEvaluator,
        discovery_sources: Iterable[JobDiscoverySource] = (),
    ):
        self.db = db
        self.config = config
        self.output_dir = Path(output_dir)
        self.evaluator = evaluator
        self.discovery_sources = tuple(discovery_sources)
        self.jobs = JobRepository(db)
        self.candidates = CandidateRepository(db)
        self.scores = JobScoreRepository(db)
        self.applications = ApplicationRepository(db)
        self.documents = DocumentRepository(db)
        self.ingestion = DiscoveryIngestionService(db)
        self.submission = SubmissionService(db, config)
        self.evaluation = JobEvaluationService(
            self.submission.eligibility,
            evaluator,
            self.scores,
        )

    def run(
        self,
        candidate_id: str,
        *,
        jobs: Iterable[Job] | None = None,
        options: WorkflowOptions | None = None,
    ) -> WorkflowResult:
        options = options or WorkflowOptions()
        candidate = self.candidates.get(candidate_id)
        if candidate is None:
            raise WorkflowError(f"Unknown candidate: {candidate_id}")

        discovered_jobs, discovery_errors = self._discover(jobs)
        ingestion = self.ingestion.ingest(discovered_jobs)
        unique_jobs = list(ingestion.duplicates.jobs)
        if options.max_jobs is not None:
            if options.max_jobs < 0:
                raise WorkflowError("max_jobs must be non-negative")
            unique_jobs = unique_jobs[: options.max_jobs]

        validation = CandidateKnowledgeBase(candidate).validate_facts()
        errors = list(discovery_errors) + list(ingestion.errors)
        outcomes: list[JobOutcome] = []
        if not validation.passed:
            reasons = tuple(issue.message for issue in validation.issues if issue.severity == "error")
            for job in unique_jobs:
                outcomes.append(
                    JobOutcome(
                        job_id=job.id,
                        employer=job.employer,
                        title=job.title,
                        market=job.country_code.value if job.country_code else None,
                        outcome="candidate_review",
                        reasons=reasons,
                        skipped_steps=(
                            "eligibility", "scoring", "document_generation", "policy_evaluation"
                        ),
                    )
                )
            return WorkflowResult(
                dry_run=options.dry_run,
                discovered=ingestion.discovered,
                unique=ingestion.unique,
                persisted=ingestion.persisted,
                candidate_id=candidate.id,
                candidate_valid=False,
                candidate_issues=reasons,
                job_outcomes=tuple(outcomes),
                rankings=(),
                errors=tuple(errors),
                skipped_steps=("scoring", "document_generation", "policy_evaluation"),
            )

        existing_applications = tuple(self.applications.list_for_candidate(candidate.id))
        scored: list[JobScore] = []
        for job in unique_jobs:
            outcome, score = self._process_job(
                candidate,
                job,
                existing_applications,
                options,
            )
            outcomes.append(outcome)
            if score is not None:
                scored.append(score)
            existing_applications = tuple(self.applications.list_for_candidate(candidate.id))

        rankings = tuple(score.job_id for score in rank_scores(scored))
        return WorkflowResult(
            dry_run=options.dry_run,
            discovered=ingestion.discovered,
            unique=ingestion.unique,
            persisted=ingestion.persisted,
            candidate_id=candidate.id,
            candidate_valid=True,
            candidate_issues=tuple(issue.message for issue in validation.issues),
            job_outcomes=tuple(outcomes),
            rankings=rankings,
            errors=tuple(errors),
        )

    def _discover(self, jobs: Iterable[Job] | None) -> tuple[list[Job], list[str]]:
        if jobs is not None:
            return list(jobs), []
        discovered: list[Job] = []
        errors: list[str] = []
        for source in self.discovery_sources:
            try:
                discovered.extend(source.discover())
            except Exception as exc:  # source failures are reported, not hidden
                errors.append(f"{getattr(source, 'name', source.__class__.__name__)}: {exc}")
        return discovered, errors

    def _process_job(
        self,
        candidate,
        job: Job,
        existing_applications: tuple[ApplicationRecord, ...],
        options: WorkflowOptions,
    ) -> tuple[JobOutcome, JobScore | None]:
        market = job.country_code
        if market is not None:
            completeness = CandidateKnowledgeBase(candidate).completeness_for_market(market)
            if not completeness.complete:
                return (
                    JobOutcome(
                        job_id=job.id,
                        employer=job.employer,
                        title=job.title,
                        market=market.value,
                        outcome="candidate_review",
                        reasons=completeness.missing,
                        skipped_steps=("eligibility", "scoring", "document_generation", "policy_evaluation"),
                    ),
                    None,
                )
            if not completeness.verified:
                return (
                    JobOutcome(
                        job_id=job.id,
                        employer=job.employer,
                        title=job.title,
                        market=market.value,
                        outcome="candidate_review",
                        reasons=("Candidate information is not fully verified for this market.",),
                        skipped_steps=("eligibility", "scoring", "document_generation", "policy_evaluation"),
                    ),
                    None,
                )

        try:
            evaluated = self.evaluation.evaluate(
                job,
                candidate,
                self.submission.rules_for(job),
                existing_applications,
            )
        except Exception as exc:
            return (
                JobOutcome(
                    job_id=job.id,
                    employer=job.employer,
                    title=job.title,
                    market=market.value if market else None,
                    outcome="failed",
                    reasons=(f"Scoring failed: {exc}",),
                    error=str(exc),
                    skipped_steps=("document_generation", "policy_evaluation"),
                ),
                None,
            )

        score = evaluated.score
        if evaluated.eligibility.failed_checks:
            return (
                JobOutcome(
                    job_id=job.id,
                    employer=job.employer,
                    title=job.title,
                    market=market.value if market else None,
                    outcome="excluded",
                    reasons=tuple(
                        f"{check.name}: {check.reason}" for check in evaluated.eligibility.failed_checks
                    ),
                    eligibility_passed=False,
                    eligibility_review_required=evaluated.eligibility.review_required,
                    score=score.stage_b_score if score else None,
                    score_band=score.band if score else None,
                    skipped_steps=("document_generation", "policy_evaluation"),
                ),
                score,
            )
        if evaluated.eligibility.review_required:
            return (
                JobOutcome(
                    job_id=job.id,
                    employer=job.employer,
                    title=job.title,
                    market=market.value if market else None,
                    outcome="review_required",
                    reasons=tuple(
                        f"{check.name}: {check.reason}" for check in evaluated.eligibility.review_checks
                    ),
                    eligibility_passed=False,
                    eligibility_review_required=True,
                    score=score.stage_b_score if score else None,
                    score_band=score.band if score else None,
                    skipped_steps=("document_generation", "policy_evaluation"),
                ),
                score,
            )
        if score is None:
            return (
                JobOutcome(
                    job_id=job.id,
                    employer=job.employer,
                    title=job.title,
                    market=market.value if market else None,
                    outcome="failed",
                    reasons=("Job passed eligibility but no score was produced.",),
                    eligibility_passed=True,
                    skipped_steps=("document_generation", "policy_evaluation"),
                ),
                None,
            )
        if score.stage_b_score < options.min_score:
            return (
                JobOutcome(
                    job_id=job.id,
                    employer=job.employer,
                    title=job.title,
                    market=market.value if market else None,
                    outcome="excluded",
                    reasons=(
                        f"Stage B score {score.stage_b_score} is below the configured minimum {options.min_score}.",
                    ),
                    eligibility_passed=True,
                    eligibility_review_required=False,
                    score=score.stage_b_score,
                    score_band=score.band,
                    skipped_steps=("document_generation", "policy_evaluation"),
                ),
                score,
            )

        if options.dry_run:
            return self._dry_run_documents(candidate, job, score), score

        return self._persist_and_prepare(candidate, job, score, options)

    def _dry_run_documents(self, candidate, job: Job, score: JobScore) -> JobOutcome:
        generator = DocumentGenerationService(self.output_dir)
        documents: list[DocumentOutcome] = []
        try:
            resume = generator.generate_resume(candidate, job)
            cover = generator.generate_cover_letter(candidate, job)
        except Exception as exc:
            return JobOutcome(
                job_id=job.id,
                employer=job.employer,
                title=job.title,
                market=job.country_code.value if job.country_code else None,
                outcome="failed",
                reasons=(f"Document generation failed: {exc}",),
                eligibility_passed=True,
                score=score.stage_b_score,
                score_band=score.band,
                documents=tuple(documents),
                skipped_steps=("policy_evaluation",),
                error=str(exc),
            )
        for generated, name in ((resume, "resume"), (cover, "cover_letter")):
            documents.append(
                DocumentOutcome(
                    document_type=name,
                    version=None,
                    pdf_path=generated.pdf_path,
                    docx_path=generated.docx_path,
                    validation_status="passed" if generated.validation_report.passed else "failed",
                    claims_checked=len(generated.claims),
                    passed=generated.validation_report.passed,
                )
            )
        return JobOutcome(
            job_id=job.id,
            employer=job.employer,
            title=job.title,
            market=job.country_code.value if job.country_code else None,
            outcome="dry_run_ready",
            eligibility_passed=True,
            score=score.stage_b_score,
            score_band=score.band,
            documents=tuple(documents),
            skipped_steps=("application_creation", "policy_evaluation", "authorization", "submission"),
        )

    def _persist_and_prepare(
        self,
        candidate,
        job: Job,
        score: JobScore,
        options: WorkflowOptions,
    ) -> tuple[JobOutcome, JobScore]:
        application = self.applications.find_for_job_and_candidate(job.id, candidate.id)
        if application is None:
            application = ApplicationRecord(
                id=new_id("app"),
                job_id=job.id,
                candidate_id=candidate.id,
                status=ApplicationStatus.QUALIFIED,
                application_url=job.apply_url,
                ats_platform=job.ats_platform,
            )
            try:
                self.applications.create(application)
            except Exception as exc:
                return (
                    JobOutcome(
                        job_id=job.id,
                        employer=job.employer,
                        title=job.title,
                        market=job.country_code.value if job.country_code else None,
                        outcome="failed",
                        reasons=(f"Application creation failed: {exc}",),
                        eligibility_passed=True,
                        score=score.stage_b_score,
                        score_band=score.band,
                        error=str(exc),
                        skipped_steps=("document_generation", "policy_evaluation"),
                    ),
                    score,
                )
        elif application.status in {
            ApplicationStatus.SUBMITTED,
            ApplicationStatus.ACKNOWLEDGED,
            ApplicationStatus.INTERVIEWING,
            ApplicationStatus.OFFERED,
            ApplicationStatus.REJECTED,
            ApplicationStatus.WITHDRAWN,
            ApplicationStatus.CLOSED,
            ApplicationStatus.APPLYING,
        }:
            return (
                JobOutcome(
                    job_id=job.id,
                    employer=job.employer,
                    title=job.title,
                    market=job.country_code.value if job.country_code else None,
                    outcome="excluded",
                    reasons=(f"Existing application is in {application.status.value}.",),
                    eligibility_passed=True,
                    score=score.stage_b_score,
                    score_band=score.band,
                    application_id=application.id,
                    application_status=application.status.value,
                    application_version=application.version,
                    skipped_steps=("document_generation", "policy_evaluation"),
                ),
                score,
            )

        self.documents.invalidate_for_candidate_version(candidate.id, candidate.version)
        documents = self._ensure_documents(candidate, job, application, options)
        if any(not document.passed for document in documents):
            try:
                self.applications.update_status(
                    application.id,
                    ApplicationStatus.REVIEW_REQUIRED,
                    "document_validation_failed",
                    "One or more generated documents failed validation.",
                )
            except Exception:
                pass
            current = self.applications.get(application.id)
            return (
                JobOutcome(
                    job_id=job.id,
                    employer=job.employer,
                    title=job.title,
                    market=job.country_code.value if job.country_code else None,
                    outcome="review_required",
                    reasons=("Generated documents did not pass factual validation.",),
                    eligibility_passed=True,
                    score=score.stage_b_score,
                    score_band=score.band,
                    application_id=application.id,
                    application_status=current.status.value if current else None,
                    application_version=current.version if current else None,
                    documents=documents,
                    skipped_steps=("policy_evaluation", "authorization", "submission"),
                ),
                score,
            )

        current = self.applications.get(application.id)
        if current is None:
            raise WorkflowError("Application disappeared during workflow.")
        if current.status is ApplicationStatus.QUALIFIED:
            self.applications.update_status(
                application.id,
                ApplicationStatus.TAILORED,
                "documents_generated",
                "Production documents generated and validated.",
            )
            self.applications.update_status(
                application.id,
                ApplicationStatus.READY,
                "documents_ready",
                "Documents passed validation.",
            )
        elif current.status is ApplicationStatus.REVIEW_REQUIRED:
            self.applications.update_status(
                application.id,
                ApplicationStatus.READY,
                "documents_ready",
                "Documents passed validation.",
            )

        evaluation = self.submission.evaluate(application.id)
        current = self.applications.get(application.id)
        decision = evaluation.decision.decision.value
        preview_decision = (
            evaluation.preview_decision.decision.value
            if evaluation.preview_decision is not None
            else decision
        )
        eligible = evaluation.eligible_for_human_approval
        outcome = "ready_for_human_review" if eligible else "review_required"
        return (
            JobOutcome(
                job_id=job.id,
                employer=job.employer,
                title=job.title,
                market=job.country_code.value if job.country_code else None,
                outcome=outcome,
                reasons=tuple(evaluation.reasons) if not eligible else (),
                eligibility_passed=True,
                score=score.stage_b_score,
                score_band=score.band,
                application_id=application.id,
                application_status=current.status.value if current else None,
                application_version=current.version if current else None,
                documents=documents,
                submission_decision=preview_decision,
                eligible_for_human_review=eligible,
                skipped_steps=("authorization", "submission"),
            ),
            score,
        )

    def _ensure_documents(
        self,
        candidate,
        job: Job,
        application: ApplicationRecord,
        options: WorkflowOptions,
    ) -> tuple[DocumentOutcome, ...]:
        existing = self.documents.list_for_application(application.id)
        latest: dict[DocumentType, DocumentRecord] = {}
        for document in existing:
            current = latest.get(document.document_type)
            if current is None or document.version > current.version:
                latest[document.document_type] = document

        results: list[DocumentOutcome] = []
        generator = DocumentGenerationService(self.output_dir, self.documents)
        for document_type in (DocumentType.RESUME, DocumentType.COVER_LETTER):
            document = latest.get(document_type)
            valid = self._document_is_current(document, candidate)
            if valid and not options.regenerate_documents:
                results.append(self._document_outcome(document, reused=True))
                continue
            try:
                if document_type is DocumentType.RESUME:
                    generated = generator.generate_resume(candidate, job, application_id=application.id)
                else:
                    generated = generator.generate_cover_letter(candidate, job, application_id=application.id)
            except Exception as exc:
                results.append(
                    DocumentOutcome(
                        document_type=document_type.value,
                        version=None,
                        pdf_path=None,
                        docx_path=None,
                        validation_status="failed",
                        claims_checked=None,
                        passed=False,
                        error=str(exc),
                    )
                )
                continue
            results.append(
                DocumentOutcome(
                    document_type=document_type.value,
                    version=generated.version,
                    pdf_path=generated.pdf_path,
                    docx_path=generated.docx_path,
                    validation_status=(
                        DocumentValidationStatus.PASSED.value
                        if generated.validation_report.passed
                        else DocumentValidationStatus.FAILED.value
                    ),
                    claims_checked=len(generated.claims),
                    passed=generated.validation_report.passed,
                )
            )
        return tuple(results)

    @staticmethod
    def _document_is_current(document: DocumentRecord | None, candidate) -> bool:
        if document is None:
            return False
        if document.validation_status is not DocumentValidationStatus.PASSED:
            return False
        report = document.validation_report
        return bool(
            isinstance(report, dict)
            and report.get("validated") is True
            and report.get("candidate_version") == candidate.version
        )

    @staticmethod
    def _document_outcome(document: DocumentRecord, *, reused: bool) -> DocumentOutcome:
        report = document.validation_report if isinstance(document.validation_report, dict) else {}
        return DocumentOutcome(
            document_type=document.document_type.value,
            version=document.version,
            pdf_path=document.file_path,
            docx_path=report.get("docx_path"),
            validation_status=document.validation_status.value,
            claims_checked=report.get("claims_checked"),
            passed=document.validation_status is DocumentValidationStatus.PASSED,
            reused=reused,
        )
