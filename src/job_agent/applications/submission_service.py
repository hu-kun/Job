"""Authoritative submission service.

The service builds every policy-critical input from SQLite and the candidate
knowledge base. Callers supply only an application ID; they cannot pass
counters, duplicate flags, verification flags, or authorization booleans.

WARNING: `source` and `actor` are caller-supplied and allowlisted; they are not
a proof of human identity. This is a development-only approval boundary. A
production boundary requires authenticated local approval (see
docs/human-approval-boundary.md).

Human approval is persisted in submission_permissions and tied to a
fingerprint of:
- application ID and application version
- candidate profile version
- policy version
- document IDs, versions, content hashes, validation status and reports
- answer content and verification state

Any material change invalidates the fingerprint and therefore the approval.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any

from ..candidate.knowledge_base import CandidateKnowledgeBase
from ..config import ProjectConfig
from ..database.connection import Database
from ..database.repositories import (
    ApplicationAnswerRepository,
    ApplicationRepository,
    AuditRepository,
    CandidateRepository,
    DocumentRepository,
    JobRepository,
    JobScoreRepository,
    SubmissionPermissionRepository,
)
from ..eligibility import EligibilityContext, EligibilityEngine, ImmigrationRules
from ..models import (
    ApplicationRecord,
    ApplicationStatus,
    AuditRecord,
    CandidateProfile,
    CheckStatus,
    CompletenessReport,
    DocumentRecord,
    DocumentValidationStatus,
    EligibilityCheck,
    EligibilityResult,
    Job,
    JobScore,
    PolicyDecision,
    SubmissionContext,
    SubmissionDecision,
    SubmissionPermissionRecord,
    SubmissionMode,
    WorkPermitEligibility,
    new_id,
    utc_now,
)
from ..policies.submission import SubmissionPolicyEngine
from .outcomes import (
    SubmissionOutcome,
    SubmissionProtectionError,
    is_confirmed_submission,
    status_for_submission_outcome,
)


HUMAN_APPROVAL_SOURCES = frozenset({"human_dashboard", "human_cli", "human_review"})
FORBIDDEN_APPROVAL_SOURCES = frozenset({"ai", "deepseek", "model", "automatic", "system"})


class SubmissionServiceError(RuntimeError):
    pass


class SubmissionNotAuthorized(SubmissionServiceError):
    pass


@dataclass(frozen=True)
class SubmissionEvaluation:
    application: ApplicationRecord | None
    decision: SubmissionDecision
    preview_decision: SubmissionDecision | None
    authorization_fingerprint: str | None
    human_authorized: bool
    eligible_for_human_approval: bool
    reasons: tuple[str, ...]
    document_versions: dict[str, Any] = field(default_factory=dict)
    answers_snapshot: dict[str, Any] = field(default_factory=dict)
    candidate_version: int | None = None
    application_version: int | None = None


class SubmissionService:
    def __init__(self, db: Database, config: ProjectConfig):
        self.db = db
        self.config = config
        self.apps = ApplicationRepository(db)
        self.jobs = JobRepository(db)
        self.candidates = CandidateRepository(db)
        self.scores = JobScoreRepository(db)
        self.documents = DocumentRepository(db)
        self.answers = ApplicationAnswerRepository(db)
        self.permissions = SubmissionPermissionRepository(db)
        self.audit = AuditRepository(db)
        self.policy = SubmissionPolicyEngine(config.submission_policy)
        self.eligibility = EligibilityEngine()

    # ---------------------------------------------------------------- evaluation
    def evaluate(self, application_id: str) -> SubmissionEvaluation:
        application = self.apps.get(application_id)
        if application is None:
            return self._denied("Application not found.")
        if application.status not in {
            ApplicationStatus.READY,
            ApplicationStatus.REVIEW_REQUIRED,
            ApplicationStatus.APPLYING,
        }:
            return self._denied(
                f"Application status {application.status.value} is not eligible for submission evaluation.",
                application,
            )

        job = self.jobs.get(application.job_id)
        if job is None:
            return self._denied("Job record not found.", application)
        candidate = self.candidates.get(application.candidate_id)
        if candidate is None:
            return self._denied("Candidate profile not found.", application)
        score = self.scores.latest_for_job(job.id)
        if score is None:
            return self._denied("No job score exists for this job.", application)

        documents = tuple(self.documents.list_for_application(application.id))
        all_answers = tuple(self.answers.list_for_application(application.id))
        required_answers = tuple(answer for answer in all_answers if answer.required)

        document_versions = self._document_versions(documents)
        answers_snapshot = {
            answer.question_key: {
                "answer": answer.answer_text,
                "verified": answer.verified,
                "review_required": answer.review_required,
                "required": answer.required,
                "updated_at": answer.updated_at,
            }
            for answer in all_answers
        }
        fingerprint = self._fingerprint(
            application,
            candidate,
            documents,
            all_answers,
        )

        if not self._documents_satisfy_contract(documents, candidate):
            return self._review(
                "Documents do not satisfy the production validation contract.",
                application,
                fingerprint,
                document_versions,
                answers_snapshot,
                candidate.version,
            )

        market = job.country_code
        if market is None:
            completeness = CompletenessReport(False, ("market_unknown",), ())
            eligibility = EligibilityResult(
                (EligibilityCheck("country_location", CheckStatus.REVIEW, "Job country is unknown."),)
            )
        else:
            completeness = CandidateKnowledgeBase(candidate).completeness_for_market(market)
            eligibility = self.eligibility.evaluate(
                EligibilityContext(
                    candidate=candidate,
                    job=job,
                    immigration_rules=self._rules(job),
                    existing_applications=tuple(self.apps.list_for_candidate(candidate.id)),
                )
            )

        now = datetime.now(timezone.utc)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        next_day = day_start + timedelta(days=1)
        monthly = self.apps.count_submitted_between(
            month_start.isoformat(), next_month.isoformat()
        )
        daily = self.apps.count_submitted_between(day_start.isoformat(), next_day.isoformat())
        employer_today = self.apps.count_submitted_for_employer_since(
            job.employer, day_start.isoformat()
        )
        last_submission = self._parse_dt(self.apps.last_submitted_at())
        last_employer = self._parse_dt(self.apps.last_submitted_at_for_employer(job.employer))
        duplicate_exists = self.apps.has_duplicate(job.id, candidate.id)

        permission = self.permissions.get(application.id, str(self.config.submission_policy.version))
        human_authorized = bool(
            permission
            and permission.human_approved
            and permission.authorization_fingerprint == fingerprint
            and permission.application_version == application.version
        )

        def context(explicit_authorization: bool) -> SubmissionContext:
            return SubmissionContext(
                application=application,
                job=job,
                job_score=score,
                eligibility=eligibility,
                candidate=candidate,
                documents=documents,
                answers=required_answers,
                candidate_profile_complete=completeness.complete,
                candidate_information_verified=completeness.verified,
                duplicate_exists=duplicate_exists,
                monthly_submissions=monthly,
                daily_submissions=daily,
                employer_submissions_today=employer_today,
                last_submission_at=last_submission,
                last_employer_submission_at=last_employer,
                now=now,
                explicit_authorization=explicit_authorization,
            )

        preview = self.policy.evaluate(context(True))
        final = self.policy.evaluate(context(human_authorized))

        if not human_authorized:
            self.permissions.record(
                SubmissionPermissionRecord(
                    id=permission.id if permission else new_id("permission"),
                    application_id=application.id,
                    policy_version=str(self.config.submission_policy.version),
                    decision=final.decision,
                    mode=final.mode,
                    reasons=final.reasons,
                    conditions={"fingerprint": fingerprint},
                    application_version=application.version,
                    document_versions=document_versions,
                    authorization_fingerprint=fingerprint,
                    human_approved=False,
                    decided_at=utc_now(),
                )
            )

        return SubmissionEvaluation(
            application=application,
            decision=final,
            preview_decision=preview,
            authorization_fingerprint=fingerprint,
            human_authorized=human_authorized,
            eligible_for_human_approval=preview.decision is PolicyDecision.ALLOWED and preview.eligible,
            reasons=final.reasons,
            document_versions=document_versions,
            answers_snapshot=answers_snapshot,
            candidate_version=candidate.version,
            application_version=application.version,
        )

    # ---------------------------------------------------------------- authorization
    def authorize(
        self,
        application_id: str,
        *,
        actor: str,
        source: str,
        expected_fingerprint: str,
    ) -> SubmissionEvaluation:
        evaluation = self.evaluate(application_id)
        if evaluation.application is None:
            raise SubmissionNotAuthorized("Application not found.")
        if evaluation.application.status not in {
            ApplicationStatus.READY,
            ApplicationStatus.REVIEW_REQUIRED,
        }:
            raise SubmissionNotAuthorized(
                f"Cannot approve from status {evaluation.application.status.value}."
            )
        if not evaluation.eligible_for_human_approval:
            raise SubmissionNotAuthorized(
                "Application is not eligible for human approval: "
                + "; ".join(evaluation.preview_decision.reasons if evaluation.preview_decision else evaluation.reasons)
            )
        if not evaluation.authorization_fingerprint:
            raise SubmissionNotAuthorized("No authorization fingerprint is available.")
        if expected_fingerprint != evaluation.authorization_fingerprint:
            raise SubmissionNotAuthorized(
                "Approval fingerprint no longer matches the application materials; review the latest version."
            )

        source_key = (source or "").strip().lower()
        if source_key in FORBIDDEN_APPROVAL_SOURCES or source_key not in HUMAN_APPROVAL_SOURCES:
            raise SubmissionNotAuthorized(
                "Human authorization must come from an approved human source; AI/system sources are forbidden."
            )
        if not actor.strip():
            raise SubmissionNotAuthorized("A named human actor is required for authorization.")

        policy_decision = {
            "decision": PolicyDecision.ALLOWED.value,
            "policy_version": str(self.config.submission_policy.version),
            "fingerprint": evaluation.authorization_fingerprint,
            "application_version": evaluation.application_version,
            "document_versions": evaluation.document_versions,
            "mode": evaluation.preview_decision.mode.value if evaluation.preview_decision else None,
        }
        policy_version = str(self.config.submission_policy.version)
        permission_id = new_id("permission")
        idempotent_existing = False
        # Authorization writes are one transaction: the permission row and the
        # append-only audit event either both exist or neither exists.
        with self.db.transaction(immediate=True) as conn:
            current = self._current_versions(conn, application_id)
            if current is None:
                raise SubmissionNotAuthorized("Application not found.")
            app_version, candidate_version = current
            if (
                app_version != evaluation.application_version
                or candidate_version != evaluation.candidate_version
            ):
                raise SubmissionNotAuthorized(
                    "Application materials changed during approval; review the latest version."
                )
            existing = self.permissions.get(application_id, policy_version, conn=conn)
            if existing is not None and existing.human_approved:
                if existing.authorization_fingerprint == evaluation.authorization_fingerprint:
                    if existing.approved_by != actor.strip() or existing.approval_source != source_key:
                        raise SubmissionNotAuthorized(
                            "This application is already approved by a different human actor; "
                            "review the existing approval instead of overwriting it."
                        )
                    # Idempotent repeat: the same human approval already exists.
                    idempotent_existing = True
                else:
                    raise SubmissionNotAuthorized(
                        "A different human approval already exists for this application; review the conflict."
                    )

            if not idempotent_existing:
                permission = SubmissionPermissionRecord(
                    id=permission_id,
                    application_id=application_id,
                    policy_version=policy_version,
                    decision=PolicyDecision.ALLOWED,
                    mode=evaluation.preview_decision.mode if evaluation.preview_decision else self.config.submission_policy.mode,
                    reasons=evaluation.preview_decision.reasons if evaluation.preview_decision else (),
                    conditions={"fingerprint": evaluation.authorization_fingerprint},
                    application_version=evaluation.application_version or 1,
                    document_versions=evaluation.document_versions,
                    authorization_fingerprint=evaluation.authorization_fingerprint,
                    human_approved=True,
                    approved_by=actor.strip(),
                    approval_source=source_key,
                    approval_at=utc_now(),
                    audit_ref=None,
                    decided_at=utc_now(),
                )
                # Write the permission first so a failure in the audit write proves
                # the entire operation rolls back.
                self.permissions.record(permission, conn=conn)
                audit = self.audit.append(
                    AuditRecord(
                        id=new_id("audit"),
                        application_id=application_id,
                        job_id=evaluation.application.job_id,
                        event_type="human_authorization",
                        actor=actor.strip(),
                        candidate_profile_version=evaluation.candidate_version or 0,
                        document_versions=evaluation.document_versions,
                        answers=evaluation.answers_snapshot,
                        policy_decision=policy_decision,
                        timestamp=utc_now(),
                        previous_hash=None,
                        record_hash="",
                    ),
                    conn=conn,
                )
                self.permissions.record(replace(permission, audit_ref=audit.id), conn=conn)
        return self.evaluate(application_id)

    # ---------------------------------------------------------------- submission lifecycle
    def begin_submission(self, application_id: str) -> ApplicationRecord:
        application = self.apps.get(application_id)
        if application is None:
            raise SubmissionServiceError("Application not found.")
        if application.status is ApplicationStatus.APPLYING:
            return application
        if application.status not in {ApplicationStatus.READY, ApplicationStatus.REVIEW_REQUIRED}:
            raise SubmissionServiceError(
                f"Cannot begin submission from status {application.status.value}."
            )
        self.apps.update_status(
            application_id,
            ApplicationStatus.APPLYING,
            "submission_started",
            "SubmissionService began a controlled submission attempt.",
        )
        updated = self.apps.get(application_id)
        assert updated is not None
        return updated

    def record_submission_outcome(
        self,
        application_id: str,
        outcome: SubmissionOutcome | str,
        *,
        confirmation_evidence: str | None = None,
        submitted_at: str | None = None,
        actor: str = "submission_service",
    ) -> ApplicationRecord:
        outcome = SubmissionOutcome(outcome) if isinstance(outcome, str) else outcome
        application = self.apps.get(application_id)
        if application is None:
            raise SubmissionServiceError("Application not found.")

        if is_confirmed_submission(outcome):
            if application.status is not ApplicationStatus.APPLYING:
                raise SubmissionNotAuthorized(
                    "A successful submission can only be recorded from APPLYING status."
                )
            if not confirmation_evidence or not confirmation_evidence.strip():
                raise SubmissionNotAuthorized(
                    "A confirmed submission requires confirmation evidence."
                )
            evaluation = self.evaluate(application_id)
            if not evaluation.human_authorized:
                raise SubmissionNotAuthorized(
                    "No valid human authorization matches the current application materials."
                )
            if evaluation.decision.decision is not PolicyDecision.ALLOWED:
                raise SubmissionNotAuthorized(
                    "Submission policy does not allow this application: "
                    + "; ".join(evaluation.decision.reasons)
                )
            policy_version = str(self.config.submission_policy.version)
            with self.db.transaction(immediate=True) as conn:
                current = self._current_versions(conn, application_id)
                if current is None:
                    raise SubmissionServiceError("Application not found.")
                app_version, candidate_version = current
                if app_version != evaluation.application_version or candidate_version != evaluation.candidate_version:
                    raise SubmissionNotAuthorized(
                        "Application materials changed before submission confirmation; review the latest version."
                    )
                permission = self.permissions.get(application_id, policy_version, conn=conn)
                if (
                    permission is None
                    or not permission.human_approved
                    or permission.authorization_fingerprint != evaluation.authorization_fingerprint
                ):
                    raise SubmissionNotAuthorized(
                        "No valid human authorization matches the current application materials."
                    )
                confirmed = self.apps.confirm_submission(
                    application_id,
                    confirmation_evidence=confirmation_evidence.strip(),
                    submitted_at=submitted_at,
                    conn=conn,
                )
                self.audit.append(
                    AuditRecord(
                        id=new_id("audit"),
                        application_id=application_id,
                        job_id=application.job_id,
                        event_type="submitted",
                        actor=actor,
                        candidate_profile_version=evaluation.candidate_version or 0,
                        document_versions=evaluation.document_versions,
                        answers=evaluation.answers_snapshot,
                        policy_decision={
                            "decision": PolicyDecision.ALLOWED.value,
                            "fingerprint": evaluation.authorization_fingerprint,
                        },
                        timestamp=utc_now(),
                        previous_hash=None,
                        record_hash="",
                        confirmation_evidence=confirmation_evidence.strip(),
                    ),
                    conn=conn,
                )
            return confirmed

        target = status_for_submission_outcome(outcome)
        if target is ApplicationStatus.SUBMITTED:
            raise SubmissionProtectionError("Unconfirmed outcomes can never produce SUBMITTED status.")
        with self.db.transaction(immediate=True) as conn:
            current = self.apps.get_with_connection(conn, application_id)
            if current is None:
                raise SubmissionServiceError("Application not found.")
            if current.status is target:
                return current
            if current.status not in {
                ApplicationStatus.READY,
                ApplicationStatus.APPLYING,
                ApplicationStatus.REVIEW_REQUIRED,
            }:
                raise SubmissionServiceError(
                    f"Cannot record {outcome.value} from status {current.status.value}."
                )
            self.apps.update_status(
                application_id,
                target,
                f"submission_{outcome.value}",
                confirmation_evidence.strip() if confirmation_evidence else None,
                conn=conn,
            )
            self.audit.append(
                AuditRecord(
                    id=new_id("audit"),
                    application_id=application_id,
                    job_id=application.job_id,
                    event_type=f"submission_{outcome.value}",
                    actor=actor,
                    candidate_profile_version=0,
                    document_versions={},
                    answers={},
                    policy_decision={"outcome": outcome.value, "resulting_status": target.value},
                    timestamp=utc_now(),
                    previous_hash=None,
                    record_hash="",
                    confirmation_evidence=confirmation_evidence.strip() if confirmation_evidence else None,
                ),
                conn=conn,
            )
        updated = self.apps.get(application_id)
        assert updated is not None
        return updated

    def rules_for(self, job: Job) -> ImmigrationRules:
        """Return the configured immigration rules for a job's market."""
        return self._rules(job)

    # ---------------------------------------------------------------- helpers
    def _current_versions(self, conn, application_id: str) -> tuple[int, int | None] | None:
        row = conn.execute(
            "SELECT version, candidate_id FROM applications WHERE id = ?",
            (application_id,),
        ).fetchone()
        if row is None:
            return None
        candidate = conn.execute(
            "SELECT version FROM candidate_profile WHERE id = ?",
            (row["candidate_id"],),
        ).fetchone()
        return int(row["version"]), (int(candidate["version"]) if candidate else None)

    def _rules(self, job: Job) -> ImmigrationRules:
        market = job.country_code
        if market is None:
            return ImmigrationRules(
                version="unknown",
                employer_sponsorship_supported=None,
                work_permit_eligibility=WorkPermitEligibility.UNKNOWN,
                human_review_required=True,
                notes="Unknown market.",
            )
        rules = self.config.markets.markets[market].immigration_rules
        return ImmigrationRules(
            version=rules.version,
            employer_sponsorship_supported=rules.employer_sponsorship_supported,
            work_permit_eligibility=rules.work_permit_eligibility,
            human_review_required=rules.human_review_required,
            notes=rules.notes,
        )

    def _document_versions(self, documents: tuple[DocumentRecord, ...]) -> dict[str, Any]:
        return {
            document.id: {
                "type": document.document_type.value,
                "version": document.version,
                "content_hash": document.content_hash,
                "validation_status": document.validation_status.value,
                "validation_report": document.validation_report,
            }
            for document in documents
        }

    def _documents_satisfy_contract(self, documents: tuple[DocumentRecord, ...], candidate: CandidateProfile) -> bool:
        if not documents:
            return False
        if not any(document.document_type.value == "resume" for document in documents):
            return False
        for document in documents:
            if document.validation_status is not DocumentValidationStatus.PASSED:
                return False
            report = document.validation_report
            if not (
                isinstance(report, dict)
                and report.get("validated") is True
                and isinstance(report.get("claims_checked"), int)
                and report.get("claims_checked", 0) > 0
                and report.get("validator_version")
                and isinstance(report.get("evidence_ids"), list)
                and report.get("evidence_ids")
                and report.get("candidate_version") == candidate.version
            ):
                return False
        return True

    def _fingerprint(
        self,
        application: ApplicationRecord,
        candidate: CandidateProfile,
        documents: tuple[DocumentRecord, ...],
        answers: tuple,
    ) -> str:
        payload = {
            "application_id": application.id,
            "application_version": application.version,
            "job_id": application.job_id,
            "candidate_id": candidate.id,
            "candidate_version": candidate.version,
            "policy_version": str(self.config.submission_policy.version),
            "documents": sorted(
                [
                    {
                        "id": document.id,
                        "type": document.document_type.value,
                        "version": document.version,
                        "content_hash": document.content_hash,
                        "validation_status": document.validation_status.value,
                        "validation_report": document.validation_report,
                    }
                    for document in documents
                ],
                key=lambda item: item["id"],
            ),
            "answers": sorted(
                [
                    {
                        "question_key": answer.question_key,
                        "answer": answer.answer_text,
                        "verified": answer.verified,
                        "review_required": answer.review_required,
                        "required": answer.required,
                        "updated_at": answer.updated_at,
                    }
                    for answer in answers
                ],
                key=lambda item: item["question_key"],
            ),
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _parse_dt(self, value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    def _base_decision(self, decision: PolicyDecision, reasons: tuple[str, ...]) -> SubmissionDecision:
        return SubmissionDecision(
            eligible=False,
            auto_submit_allowed=False,
            requires_human_approval=decision is PolicyDecision.REVIEW_REQUIRED,
            decision=decision,
            reasons=reasons,
            required_reviews=("unverified_information",) if decision is PolicyDecision.REVIEW_REQUIRED else (),
            policy_version=str(self.config.submission_policy.version),
            mode=self.config.submission_policy.mode,
        )

    def _denied(self, reason: str, application: ApplicationRecord | None = None) -> SubmissionEvaluation:
        decision = self._base_decision(PolicyDecision.DENIED, (reason,))
        return SubmissionEvaluation(
            application=application,
            decision=decision,
            preview_decision=None,
            authorization_fingerprint=None,
            human_authorized=False,
            eligible_for_human_approval=False,
            reasons=(reason,),
        )

    def _review(
        self,
        reason: str,
        application: ApplicationRecord,
        fingerprint: str,
        document_versions: dict[str, Any],
        answers_snapshot: dict[str, Any],
        candidate_version: int,
    ) -> SubmissionEvaluation:
        decision = self._base_decision(PolicyDecision.REVIEW_REQUIRED, (reason,))
        return SubmissionEvaluation(
            application=application,
            decision=decision,
            preview_decision=None,
            authorization_fingerprint=fingerprint,
            human_authorized=False,
            eligible_for_human_approval=False,
            reasons=(reason,),
            document_versions=document_versions,
            answers_snapshot=answers_snapshot,
            candidate_version=candidate_version,
            application_version=application.version,
        )
