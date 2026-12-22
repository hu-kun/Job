"""Core data models shared by every component.

The models are intentionally plain dataclasses. They define the boundary
between candidate data, discovered jobs, evaluation, eligibility, submission
policy, and persistence without tying any component to a framework.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
import uuid


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class Market(str, Enum):
    CN = "CN"
    SG = "SG"
    HK = "HK"
    US = "US"
    CA = "CA"
    NL = "NL"


class EmploymentType(str, Enum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    TEMPORARY = "temporary"
    INTERNSHIP = "internship"
    UNKNOWN = "unknown"


class WorkArrangement(str, Enum):
    ONSITE = "onsite"
    HYBRID = "hybrid"
    REMOTE = "remote"
    UNKNOWN = "unknown"


class VerificationStatus(str, Enum):
    """Canonical record-level verification vocabulary.

    USER_PROVIDED_UNVERIFIED is the canonical stored state. UNVERIFIED and
    SELF_REPORTED are legacy aliases for the same state, not distinct fact
    states. UNKNOWN and CONFLICTED are fact-level states in
    FactVerificationState, not record-level storage values.
    """

    USER_PROVIDED_UNVERIFIED = "unverified"
    VERIFIED = "verified"
    # Backward-compatible aliases; they intentionally have the same value.
    UNVERIFIED = "unverified"
    SELF_REPORTED = "unverified"

    @classmethod
    def from_storage(cls, value: str | None) -> "VerificationStatus":
        if value in {None, "", "unverified", "self_reported", "user_provided_unverified"}:
            return cls.USER_PROVIDED_UNVERIFIED
        if value == "verified":
            return cls.VERIFIED
        raise ValueError(f"unknown verification status: {value}")


class WorkAuthorizationStatus(str, Enum):
    CITIZEN = "citizen"
    PERMANENT_RESIDENT = "permanent_resident"
    TEMPORARY_WORK_AUTHORIZED = "temporary_work_authorized"
    REQUIRES_SPONSORSHIP = "requires_sponsorship"
    NOT_AUTHORIZED = "not_authorized"
    UNKNOWN = "unknown"


class WorkPermitEligibility(str, Enum):
    ELIGIBLE = "eligible"
    NOT_ELIGIBLE = "not_eligible"
    UNKNOWN = "unknown"


class ApplicationStatus(str, Enum):
    DISCOVERED = "discovered"
    SCREENED = "screened"
    QUALIFIED = "qualified"
    TAILORED = "tailored"
    READY = "ready"
    REVIEW_REQUIRED = "review_required"
    APPLYING = "applying"
    SUBMITTED = "submitted"
    ACKNOWLEDGED = "acknowledged"
    INTERVIEWING = "interviewing"
    OFFERED = "offered"
    REJECTED = "rejected"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"
    CLOSED = "closed"


# Applications that count as already applied for duplicate protection.
ALREADY_APPLIED_STATUSES = frozenset({
    ApplicationStatus.SUBMITTED,
    ApplicationStatus.ACKNOWLEDGED,
    ApplicationStatus.INTERVIEWING,
    ApplicationStatus.OFFERED,
    ApplicationStatus.REJECTED,
})


class PolicyDecision(str, Enum):
    ALLOWED = "allowed"
    DENIED = "denied"
    REVIEW_REQUIRED = "review_required"


class SubmissionMode(str, Enum):
    SUPERVISED = "supervised"
    SELECTIVE_AUTO = "selective_auto"


class DocumentType(str, Enum):
    RESUME = "resume"
    COVER_LETTER = "cover_letter"
    ANSWER = "answer"
    OTHER = "other"


class DocumentFormat(str, Enum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    MD = "md"


class DocumentValidationStatus(str, Enum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"


class CheckStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    REVIEW = "review"


class AnswerCategory(str, Enum):
    IDENTITY = "identity"
    IMMIGRATION = "immigration"
    SALARY = "salary"
    CRIMINAL_HISTORY = "criminal_history"
    DEMOGRAPHIC = "demographic"
    OTHER = "other"


@dataclass(frozen=True)
class SalaryExpectation:
    market: Market
    currency: str
    amount: float
    period: str  # "month" or "year"
    verified: bool = False
    source: str = ""
    notes: str | None = None

    @property
    def annual_amount(self) -> float:
        return self.amount * (12.0 if self.period == "month" else 1.0)


@dataclass(frozen=True)
class CandidateIdentity:
    full_name: str
    email: str
    phone: str | None = None
    preferred_name: str | None = None
    current_country: str | None = None
    current_city: str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    website_url: str | None = None
    summary: str | None = None


@dataclass(frozen=True)
class EducationRecord:
    id: str
    institution: str
    degree: str | None = None
    discipline: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    location: str | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    evidence: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class EmploymentRecord:
    id: str
    employer: str
    title: str
    location: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_current: bool = False
    summary: str | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    evidence: str | None = None
    allows_concurrent: bool = False
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class Achievement:
    id: str
    title: str
    description: str
    employment_id: str | None = None
    metric_value: float | None = None
    metric_unit: str | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    evidence: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    category: str | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    evidence: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class ResearchExperience:
    id: str
    institution: str
    role: str
    topic: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    description: str | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    evidence: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class CareerPreferences:
    target_titles: tuple[str, ...] = ()
    job_families: tuple[str, ...] = ()
    preferred_countries: tuple[Market, ...] = ()
    preferred_cities: tuple[str, ...] = ()
    work_arrangements: tuple[WorkArrangement, ...] = ()
    employment_types: tuple[EmploymentType, ...] = ()
    seniority_targets: tuple[str, ...] = ()
    industries: tuple[str, ...] = ()
    excluded_employers: tuple[str, ...] = ()
    salary_expectations: tuple[SalaryExpectation, ...] = ()
    notes: str | None = None

    def salary_for(self, market: Market) -> SalaryExpectation | None:
        for expectation in self.salary_expectations:
            if expectation.market == market:
                return expectation
        return None


@dataclass(frozen=True)
class ImmigrationProfile:
    """Country-specific immigration facts.

    None means unknown. A boolean is used only when the fact is actually known.
    """

    id: str
    market: Market
    citizenship_country: str | None = None
    current_residence_country: str | None = None
    residence_status: str | None = None
    work_authorization_status: WorkAuthorizationStatus | None = None
    work_permit_eligibility: WorkPermitEligibility | None = None
    requires_employer_sponsorship: bool | None = None
    existing_work_permit_type: str | None = None
    existing_work_permit_expiry: str | None = None
    employer_sponsorship_available: bool | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    evidence: str | None = None
    notes: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class ResumeVersion:
    id: str
    name: str
    file_path: str
    format: DocumentFormat = DocumentFormat.PDF
    is_master: bool = False
    target_family: str | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    created_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class CoverLetterTemplate:
    id: str
    name: str
    file_path: str
    format: DocumentFormat = DocumentFormat.MD
    target_family: str | None = None
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED


@dataclass(frozen=True)
class VerifiedAnswer:
    id: str
    question_key: str
    question_text: str
    answer_text: str | None
    category: AnswerCategory
    verified: bool = False
    review_required: bool = False
    evidence: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class CandidateProfile:
    id: str
    version: int
    identity: CandidateIdentity
    education: tuple[EducationRecord, ...] = ()
    employment: tuple[EmploymentRecord, ...] = ()
    achievements: tuple[Achievement, ...] = ()
    skills: tuple[Skill, ...] = ()
    research: tuple[ResearchExperience, ...] = ()
    preferences: CareerPreferences = field(default_factory=CareerPreferences)
    immigration_profiles: tuple[ImmigrationProfile, ...] = ()
    resumes: tuple[ResumeVersion, ...] = ()
    cover_letter_templates: tuple[CoverLetterTemplate, ...] = ()
    verified_answers: tuple[VerifiedAnswer, ...] = ()
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def immigration_for(self, market: Market) -> ImmigrationProfile | None:
        for profile in self.immigration_profiles:
            if profile.market == market:
                return profile
        return None

    def salary_expectation_for(self, market: Market) -> SalaryExpectation | None:
        return self.preferences.salary_for(market)

    def answers_for(self, category: AnswerCategory) -> tuple[VerifiedAnswer, ...]:
        return tuple(answer for answer in self.verified_answers if answer.category == category)

    def verified_skill_names(self) -> frozenset[str]:
        return frozenset(
            skill.name.strip().lower()
            for skill in self.skills
            if skill.verification_status == VerificationStatus.VERIFIED
        )


@dataclass(frozen=True)
class Job:
    id: str
    source: str
    source_job_id: str
    employer: str
    title: str
    description: str
    location_text: str
    country_code: Market | None
    employment_type: EmploymentType
    work_arrangement: WorkArrangement
    apply_url: str
    ats_platform: str
    city: str | None = None
    seniority: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    posting_url: str | None = None
    required_qualifications: tuple[str, ...] = ()
    posted_at: str | None = None
    discovered_at: str = field(default_factory=utc_now)
    last_seen_at: str = field(default_factory=utc_now)
    is_open: bool = True
    employer_sponsors_visa: bool | None = None
    raw: dict[str, Any] | None = None

    @property
    def market(self) -> Market | None:
        return self.country_code

    @property
    def identity_key(self) -> str:
        """Employer/title/location identity. Identity matches are ambiguous, not definite."""
        def norm(value: str | None) -> str:
            return " ".join((value or "").lower().split())

        return "|".join((
            norm(self.employer),
            norm(self.title),
            norm(self.location_text),
        ))

    @property
    def dedupe_key(self) -> str:
        """A per-source record key. Only identical source records share this."""
        return f"{self.source}:{self.source_job_id}"

    @property
    def salary_annual_max(self) -> float | None:
        if self.salary_max is None:
            return None
        return self.salary_max * (12.0 if self.salary_period == "month" else 1.0)

    @property
    def salary_annual_min(self) -> float | None:
        if self.salary_min is None:
            return None
        return self.salary_min * (12.0 if self.salary_period == "month" else 1.0)


@dataclass(frozen=True)
class JobScore:
    job_id: str
    stage_b_score: float
    explanation: str
    scoring_model: str
    prompt_version: str
    scored_at: str
    job_description_snapshot: str
    subscores: dict[str, float] = field(default_factory=dict)
    stage_a_passed: bool | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.stage_b_score <= 100:
            raise ValueError("stage_b_score must be between 0 and 100")
        for key, value in self.subscores.items():
            if not 0 <= value <= 100:
                raise ValueError(f"subscore {key} must be between 0 and 100")

    @property
    def band(self) -> str:
        if self.stage_b_score < 70:
            return "reject"
        if self.stage_b_score < 85:
            return "review"
        if self.stage_b_score < 93:
            return "eligible"
        return "high_priority"


@dataclass(frozen=True)
class EligibilityCheck:
    name: str
    status: CheckStatus
    reason: str


@dataclass(frozen=True)
class EligibilityResult:
    checks: tuple[EligibilityCheck, ...]

    @property
    def failed_checks(self) -> tuple[EligibilityCheck, ...]:
        return tuple(check for check in self.checks if check.status is CheckStatus.FAIL)

    @property
    def review_checks(self) -> tuple[EligibilityCheck, ...]:
        return tuple(check for check in self.checks if check.status is CheckStatus.REVIEW)

    @property
    def passed(self) -> bool:
        return not self.failed_checks and not self.review_checks

    @property
    def review_required(self) -> bool:
        return bool(self.review_checks)

    @property
    def reasons(self) -> tuple[str, ...]:
        return tuple(f"{check.name}: {check.reason}" for check in self.checks)


@dataclass(frozen=True)
class ImmigrationAssessment:
    market: Market
    work_authorized: bool | None
    requires_sponsorship: bool | None
    eligible: bool | None
    review_required: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class DocumentRecord:
    id: str
    candidate_id: str
    document_type: DocumentType
    version: int
    file_path: str
    file_format: DocumentFormat
    content_hash: str
    validation_status: DocumentValidationStatus
    application_id: str | None = None
    job_id: str | None = None
    resume_id: str | None = None
    validation_report: dict[str, Any] | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class ApplicationAnswerRecord:
    id: str
    application_id: str
    question_key: str
    question_text: str
    answer_text: str | None
    source: str
    verified: bool
    policy_category: AnswerCategory = AnswerCategory.OTHER
    review_required: bool = False
    required: bool = True
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class ApplicationRecord:
    id: str
    job_id: str
    candidate_id: str
    status: ApplicationStatus
    application_url: str
    ats_platform: str
    version: int = 1
    resume_id: str | None = None
    submitted_at: str | None = None
    confirmation_reference: str | None = None
    confirmation_evidence_path: str | None = None
    last_error: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class SubmissionContext:
    application: ApplicationRecord
    job: Job
    job_score: JobScore
    eligibility: EligibilityResult
    candidate: CandidateProfile
    documents: tuple[DocumentRecord, ...]
    answers: tuple[ApplicationAnswerRecord, ...]
    candidate_profile_complete: bool
    candidate_information_verified: bool
    duplicate_exists: bool
    monthly_submissions: int
    daily_submissions: int
    employer_submissions_today: int
    last_submission_at: datetime | None = None
    last_employer_submission_at: datetime | None = None
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    explicit_authorization: bool = False


@dataclass(frozen=True)
class SubmissionDecision:
    eligible: bool
    auto_submit_allowed: bool
    requires_human_approval: bool
    decision: PolicyDecision
    reasons: tuple[str, ...]
    required_reviews: tuple[str, ...]
    policy_version: str
    mode: SubmissionMode


@dataclass(frozen=True)
class SubmissionPermissionRecord:
    id: str
    application_id: str
    policy_version: str
    decision: PolicyDecision
    mode: SubmissionMode
    reasons: tuple[str, ...]
    conditions: dict[str, Any]
    application_version: int = 1
    document_versions: dict[str, Any] = field(default_factory=dict)
    authorization_fingerprint: str = ""
    human_approved: bool = False
    approved_by: str | None = None
    approval_source: str | None = None
    approval_at: str | None = None
    audit_ref: str | None = None
    decided_at: str = field(default_factory=utc_now)
    expires_at: str | None = None


@dataclass(frozen=True)
class AuditRecord:
    id: str
    application_id: str | None
    job_id: str | None
    event_type: str
    actor: str
    candidate_profile_version: int
    document_versions: dict[str, Any]
    answers: dict[str, Any]
    policy_decision: dict[str, Any]
    timestamp: str
    previous_hash: str | None
    record_hash: str
    confirmation_evidence: str | None = None
    candidate_id: str | None = None
    payload_version: int = 0
    operation_id: str | None = None


@dataclass(frozen=True)
class WorkflowEvent:
    id: str
    event_type: str
    application_id: str | None = None
    job_id: str | None = None
    from_state: ApplicationStatus | None = None
    to_state: ApplicationStatus | None = None
    message: str | None = None
    metadata: dict[str, Any] | None = None
    idempotency_key: str | None = None
    created_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class EmployerAccountRecord:
    id: str
    employer_name: str
    employer_domain: str
    ats_platform: str
    registration_status: str
    account_email: str | None = None
    verification_status: str | None = None
    login_status: str | None = None
    existing_account_detected: bool | None = None
    last_successful_login_at: str | None = None
    credential_reference: str | None = None
    notes: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class EmailRecord:
    id: str
    gmail_message_id: str
    from_address: str
    subject: str
    received_at: str
    snippet: str
    category: str | None = None
    thread_id: str | None = None
    application_id: str | None = None
    employer_domain: str | None = None
    processed_at: str | None = None
    created_at: str = field(default_factory=utc_now)


@dataclass(frozen=True)
class CompletenessReport:
    complete: bool
    missing: tuple[str, ...]
    unverified: tuple[str, ...]

    @property
    def verified(self) -> bool:
        return self.complete and not self.unverified
