"""SQLite repository implementations.

The repositories are deliberately thin: SQLite is a persistence detail, and
the workflow components depend on the protocols in ``protocols.py``.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from ..applications.outcomes import SubmissionProtectionError
from ..applications.state_machine import require_transition
from ..models import (
    ALREADY_APPLIED_STATUSES,
    Achievement,
    AnswerCategory,
    ApplicationAnswerRecord,
    ApplicationRecord,
    ApplicationStatus,
    AuditRecord,
    CandidateIdentity,
    CandidateProfile,
    CareerPreferences,
    CoverLetterTemplate,
    DocumentFormat,
    DocumentRecord,
    DocumentType,
    DocumentValidationStatus,
    EducationRecord,
    EmailRecord,
    EmployerAccountRecord,
    EmploymentRecord,
    EmploymentType,
    ImmigrationProfile,
    Job,
    JobScore,
    Market,
    PolicyDecision,
    ResearchExperience,
    ResumeVersion,
    SalaryExpectation,
    Skill,
    SubmissionMode,
    SubmissionPermissionRecord,
    VerificationStatus,
    VerifiedAnswer,
    WorkArrangement,
    WorkAuthorizationStatus,
    WorkPermitEligibility,
    WorkflowEvent,
    new_id,
    utc_now,
)
from .connection import Database


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _loads(value: str | None, default: Any) -> Any:
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _bool(value: Any) -> bool | None:
    if value is None:
        return None
    return bool(value)


def _int(value: bool | None) -> int | None:
    return None if value is None else int(value)


def _enum(enum_type: type, value: Any):
    return None if value is None else enum_type(value)


def _verification(value: str) -> VerificationStatus:
    return VerificationStatus(value)


def _is_valid_validation_report(report: dict[str, Any] | None) -> bool:
    return bool(
        isinstance(report, dict)
        and report.get("validated") is True
        and isinstance(report.get("claims_checked"), int)
        and report.get("claims_checked", 0) > 0
        and isinstance(report.get("validator_version"), str)
        and report.get("validator_version")
        and isinstance(report.get("evidence_ids"), list)
        and report.get("evidence_ids")
    )


def _bump_application_version(conn: sqlite3.Connection, application_id: str | None) -> None:
    if not application_id:
        return
    conn.execute(
        "UPDATE applications SET version = version + 1, updated_at = ? WHERE id = ?",
        (utc_now(), application_id),
    )


def _iso(value: str | None) -> str | None:
    return value


class CandidateRepository:
    def __init__(self, db: Database):
        self.db = db

    def save(self, candidate: CandidateProfile) -> None:
        with self.db.transaction() as conn:
            identity = candidate.identity
            conn.execute(
                """
                INSERT INTO candidate_profile (
                    id, version, full_name, preferred_name, email, phone,
                    current_country, current_city, linkedin_url, github_url,
                    website_url, summary, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    version = excluded.version,
                    full_name = excluded.full_name,
                    preferred_name = excluded.preferred_name,
                    email = excluded.email,
                    phone = excluded.phone,
                    current_country = excluded.current_country,
                    current_city = excluded.current_city,
                    linkedin_url = excluded.linkedin_url,
                    github_url = excluded.github_url,
                    website_url = excluded.website_url,
                    summary = excluded.summary,
                    updated_at = excluded.updated_at
                """,
                (
                    candidate.id,
                    candidate.version,
                    identity.full_name,
                    identity.preferred_name,
                    identity.email,
                    identity.phone,
                    identity.current_country,
                    identity.current_city,
                    identity.linkedin_url,
                    identity.github_url,
                    identity.website_url,
                    identity.summary,
                    candidate.created_at,
                    candidate.updated_at,
                ),
            )

            for table in (
                "achievements",
                "education",
                "employment_history",
                "candidate_skills",
                "research_experience",
                "career_preferences",
                "immigration_profiles",
                "resumes",
                "cover_letter_templates",
                "verified_application_answers",
            ):
                conn.execute(f"DELETE FROM {table} WHERE candidate_id = ?", (candidate.id,))

            for item in candidate.education:
                conn.execute(
                    """
                    INSERT INTO education (
                        id, candidate_id, institution, degree, discipline,
                        start_date, end_date, location, verification_status, evidence,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.institution,
                        item.degree,
                        item.discipline,
                        item.start_date,
                        item.end_date,
                        item.location,
                        item.verification_status.value,
                        item.evidence,
                        item.created_at,
                        item.updated_at,
                    ),
                )

            for item in candidate.employment:
                conn.execute(
                    """
                    INSERT INTO employment_history (
                        id, candidate_id, employer, title, location, start_date,
                        end_date, is_current, summary, verification_status, evidence,
                        allows_concurrent, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.employer,
                        item.title,
                        item.location,
                        item.start_date,
                        item.end_date,
                        int(item.is_current),
                        item.summary,
                        item.verification_status.value,
                        item.evidence,
                        int(item.allows_concurrent),
                        item.created_at,
                        item.updated_at,
                    ),
                )

            for item in candidate.achievements:
                conn.execute(
                    """
                    INSERT INTO achievements (
                        id, candidate_id, employment_id, title, description,
                        metric_value, metric_unit, verification_status, evidence,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.employment_id,
                        item.title,
                        item.description,
                        item.metric_value,
                        item.metric_unit,
                        item.verification_status.value,
                        item.evidence,
                        item.created_at,
                        item.updated_at,
                    ),
                )

            for item in candidate.skills:
                conn.execute(
                    """
                    INSERT INTO candidate_skills (
                        id, candidate_id, name, category, verification_status, evidence,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.name,
                        item.category,
                        item.verification_status.value,
                        item.evidence,
                        item.created_at,
                        item.updated_at,
                    ),
                )

            for item in candidate.research:
                conn.execute(
                    """
                    INSERT INTO research_experience (
                        id, candidate_id, institution, role, topic, start_date,
                        end_date, description, verification_status, evidence,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.institution,
                        item.role,
                        item.topic,
                        item.start_date,
                        item.end_date,
                        item.description,
                        item.verification_status.value,
                        item.evidence,
                        item.created_at,
                        item.updated_at,
                    ),
                )

            preferences = candidate.preferences
            conn.execute(
                """
                INSERT INTO career_preferences (
                    id, candidate_id, target_titles_json, job_families_json,
                    preferred_countries_json, preferred_cities_json,
                    work_arrangements_json, employment_types_json,
                    seniority_targets_json, industries_json,
                    excluded_employers_json, salary_expectations_json, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"pref_{candidate.id}",
                    candidate.id,
                    _json(list(preferences.target_titles)),
                    _json(list(preferences.job_families)),
                    _json([market.value for market in preferences.preferred_countries]),
                    _json(list(preferences.preferred_cities)),
                    _json([item.value for item in preferences.work_arrangements]),
                    _json([item.value for item in preferences.employment_types]),
                    _json(list(preferences.seniority_targets)),
                    _json(list(preferences.industries)),
                    _json(list(preferences.excluded_employers)),
                    _json([
                        {
                            "market": item.market.value,
                            "currency": item.currency,
                            "amount": item.amount,
                            "period": item.period,
                            "verified": item.verified,
                            "source": item.source,
                            "notes": item.notes,
                        }
                        for item in preferences.salary_expectations
                    ]),
                    preferences.notes,
                ),
            )

            for item in candidate.immigration_profiles:
                conn.execute(
                    """
                    INSERT INTO immigration_profiles (
                        id, candidate_id, country_code, citizenship_country,
                        current_residence_country, residence_status,
                        work_authorization_status, work_permit_eligibility,
                        requires_employer_sponsorship, existing_work_permit_type,
                        existing_work_permit_expiry, employer_sponsorship_available,
                        verification_status, evidence, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.market.value,
                        item.citizenship_country,
                        item.current_residence_country,
                        item.residence_status,
                        item.work_authorization_status.value if item.work_authorization_status else None,
                        item.work_permit_eligibility.value if item.work_permit_eligibility else None,
                        _int(item.requires_employer_sponsorship),
                        item.existing_work_permit_type,
                        item.existing_work_permit_expiry,
                        _int(item.employer_sponsorship_available),
                        item.verification_status.value,
                        item.evidence,
                        item.notes,
                        item.created_at,
                        item.updated_at,
                    ),
                )

            for item in candidate.resumes:
                conn.execute(
                    """
                    INSERT INTO resumes (
                        id, candidate_id, name, file_path, file_format, is_master,
                        target_family, verification_status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.name,
                        item.file_path,
                        item.format.value,
                        int(item.is_master),
                        item.target_family,
                        item.verification_status.value,
                        item.created_at,
                    ),
                )

            for item in candidate.cover_letter_templates:
                conn.execute(
                    """
                    INSERT INTO cover_letter_templates (
                        id, candidate_id, name, file_path, file_format,
                        target_family, verification_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.name,
                        item.file_path,
                        item.format.value,
                        item.target_family,
                        item.verification_status.value,
                    ),
                )

            for item in candidate.verified_answers:
                conn.execute(
                    """
                    INSERT INTO verified_application_answers (
                        id, candidate_id, question_key, question_text, answer_text,
                        category, verified, review_required, evidence, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        candidate.id,
                        item.question_key,
                        item.question_text,
                        item.answer_text,
                        item.category.value,
                        int(item.verified),
                        int(item.review_required),
                        item.evidence,
                        item.created_at,
                        item.updated_at,
                    ),
                )

    def get(self, candidate_id: str) -> CandidateProfile | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM candidate_profile WHERE id = ?", (candidate_id,)
            ).fetchone()
            if row is None:
                return None
            identity = CandidateIdentity(
                full_name=row["full_name"],
                preferred_name=row["preferred_name"],
                email=row["email"],
                phone=row["phone"],
                current_country=row["current_country"],
                current_city=row["current_city"],
                linkedin_url=row["linkedin_url"],
                github_url=row["github_url"],
                website_url=row["website_url"],
                summary=row["summary"],
            )
            education = tuple(
                EducationRecord(
                    id=item["id"],
                    institution=item["institution"],
                    degree=item["degree"],
                    discipline=item["discipline"],
                    start_date=item["start_date"],
                    end_date=item["end_date"],
                    location=item["location"],
                    verification_status=_verification(item["verification_status"]),
                    evidence=item["evidence"],
                    created_at=item["created_at"],
                    updated_at=item["updated_at"],
                )
                for item in conn.execute(
                    "SELECT * FROM education WHERE candidate_id = ? ORDER BY start_date", (candidate_id,)
                )
            )
            employment = tuple(
                EmploymentRecord(
                    id=item["id"],
                    employer=item["employer"],
                    title=item["title"],
                    location=item["location"],
                    start_date=item["start_date"],
                    end_date=item["end_date"],
                    is_current=bool(item["is_current"]),
                    summary=item["summary"],
                    verification_status=_verification(item["verification_status"]),
                    evidence=item["evidence"],
                    allows_concurrent=bool(item["allows_concurrent"]),
                    created_at=item["created_at"],
                    updated_at=item["updated_at"],
                )
                for item in conn.execute(
                    "SELECT * FROM employment_history WHERE candidate_id = ? ORDER BY start_date", (candidate_id,)
                )
            )
            achievements = tuple(
                Achievement(
                    id=item["id"],
                    employment_id=item["employment_id"],
                    title=item["title"],
                    description=item["description"],
                    metric_value=item["metric_value"],
                    metric_unit=item["metric_unit"],
                    verification_status=_verification(item["verification_status"]),
                    evidence=item["evidence"],
                    created_at=item["created_at"],
                    updated_at=item["updated_at"],
                )
                for item in conn.execute(
                    "SELECT * FROM achievements WHERE candidate_id = ?", (candidate_id,)
                )
            )
            skills = tuple(
                Skill(
                    id=item["id"],
                    name=item["name"],
                    category=item["category"],
                    verification_status=_verification(item["verification_status"]),
                    evidence=item["evidence"],
                    created_at=item["created_at"],
                    updated_at=item["updated_at"],
                )
                for item in conn.execute(
                    "SELECT * FROM candidate_skills WHERE candidate_id = ? ORDER BY name", (candidate_id,)
                )
            )
            research = tuple(
                ResearchExperience(
                    id=item["id"],
                    institution=item["institution"],
                    role=item["role"],
                    topic=item["topic"],
                    start_date=item["start_date"],
                    end_date=item["end_date"],
                    description=item["description"],
                    verification_status=_verification(item["verification_status"]),
                    evidence=item["evidence"],
                    created_at=item["created_at"],
                    updated_at=item["updated_at"],
                )
                for item in conn.execute(
                    "SELECT * FROM research_experience WHERE candidate_id = ?", (candidate_id,)
                )
            )
            preferences_row = conn.execute(
                "SELECT * FROM career_preferences WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()
            preferences = CareerPreferences()
            if preferences_row is not None:
                salary_data = _loads(preferences_row["salary_expectations_json"], [])
                preferences = CareerPreferences(
                    target_titles=tuple(_loads(preferences_row["target_titles_json"], [])),
                    job_families=tuple(_loads(preferences_row["job_families_json"], [])),
                    preferred_countries=tuple(
                        Market(item) for item in _loads(preferences_row["preferred_countries_json"], [])
                    ),
                    preferred_cities=tuple(_loads(preferences_row["preferred_cities_json"], [])),
                    work_arrangements=tuple(
                        WorkArrangement(item) for item in _loads(preferences_row["work_arrangements_json"], [])
                    ),
                    employment_types=tuple(
                        EmploymentType(item) for item in _loads(preferences_row["employment_types_json"], [])
                    ),
                    seniority_targets=tuple(_loads(preferences_row["seniority_targets_json"], [])),
                    industries=tuple(_loads(preferences_row["industries_json"], [])),
                    excluded_employers=tuple(_loads(preferences_row["excluded_employers_json"], [])),
                    salary_expectations=tuple(
                        SalaryExpectation(
                            market=Market(item["market"]),
                            currency=item["currency"],
                            amount=float(item["amount"]),
                            period=item["period"],
                            verified=bool(item.get("verified", False)),
                            source=item.get("source", ""),
                            notes=item.get("notes"),
                        )
                        for item in salary_data
                    ),
                    notes=preferences_row["notes"],
                )
            immigration = tuple(
                ImmigrationProfile(
                    id=item["id"],
                    market=Market(item["country_code"]),
                    citizenship_country=item["citizenship_country"],
                    current_residence_country=item["current_residence_country"],
                    residence_status=item["residence_status"],
                    work_authorization_status=_enum(WorkAuthorizationStatus, item["work_authorization_status"]),
                    work_permit_eligibility=_enum(WorkPermitEligibility, item["work_permit_eligibility"]),
                    requires_employer_sponsorship=_bool(item["requires_employer_sponsorship"]),
                    existing_work_permit_type=item["existing_work_permit_type"],
                    existing_work_permit_expiry=item["existing_work_permit_expiry"],
                    employer_sponsorship_available=_bool(item["employer_sponsorship_available"]),
                    verification_status=_verification(item["verification_status"]),
                    evidence=item["evidence"],
                    notes=item["notes"],
                    created_at=item["created_at"],
                    updated_at=item["updated_at"],
                )
                for item in conn.execute(
                    "SELECT * FROM immigration_profiles WHERE candidate_id = ?", (candidate_id,)
                )
            )
            resumes = tuple(
                ResumeVersion(
                    id=item["id"],
                    name=item["name"],
                    file_path=item["file_path"],
                    format=DocumentFormat(item["file_format"]),
                    is_master=bool(item["is_master"]),
                    target_family=item["target_family"],
                    verification_status=_verification(item["verification_status"]),
                    created_at=item["created_at"],
                )
                for item in conn.execute(
                    "SELECT * FROM resumes WHERE candidate_id = ?", (candidate_id,)
                )
            )
            templates = tuple(
                CoverLetterTemplate(
                    id=item["id"],
                    name=item["name"],
                    file_path=item["file_path"],
                    format=DocumentFormat(item["file_format"]),
                    target_family=item["target_family"],
                    verification_status=_verification(item["verification_status"]),
                )
                for item in conn.execute(
                    "SELECT * FROM cover_letter_templates WHERE candidate_id = ?", (candidate_id,)
                )
            )
            answers = tuple(
                VerifiedAnswer(
                    id=item["id"],
                    question_key=item["question_key"],
                    question_text=item["question_text"],
                    answer_text=item["answer_text"],
                    category=AnswerCategory(item["category"]),
                    verified=bool(item["verified"]),
                    review_required=bool(item["review_required"]),
                    evidence=item["evidence"],
                    created_at=item["created_at"],
                    updated_at=item["updated_at"],
                )
                for item in conn.execute(
                    "SELECT * FROM verified_application_answers WHERE candidate_id = ?", (candidate_id,)
                )
            )
            return CandidateProfile(
                id=row["id"],
                version=row["version"],
                identity=identity,
                education=education,
                employment=employment,
                achievements=achievements,
                skills=skills,
                research=research,
                preferences=preferences,
                immigration_profiles=immigration,
                resumes=resumes,
                cover_letter_templates=templates,
                verified_answers=answers,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )


class JobRepository:
    def __init__(self, db: Database):
        self.db = db

    def upsert(self, job: Job) -> str:
        with self.db.transaction() as conn:
            existing = conn.execute(
                """
                SELECT id FROM jobs
                WHERE dedupe_key = ?
                   OR (source = ? AND source_job_id = ?)
                   OR apply_url = ?
                LIMIT 1
                """,
                (job.dedupe_key, job.source, job.source_job_id, job.apply_url),
            ).fetchone()
            if existing is not None:
                job_id = existing["id"]
                conn.execute(
                    """
                    UPDATE jobs SET
                        source = ?, source_job_id = ?, employer = ?, title = ?,
                        description = ?, location_text = ?, city = ?, country_code = ?,
                        employment_type = ?, work_arrangement = ?, seniority = ?,
                        salary_min = ?, salary_max = ?, salary_currency = ?, salary_period = ?,
                        apply_url = ?, posting_url = ?, ats_platform = ?,
                        required_qualifications_json = ?, posted_at = ?, last_seen_at = ?,
                        is_open = ?, employer_sponsors_visa = ?, dedupe_key = ?,
                        raw_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        job.source, job.source_job_id, job.employer, job.title,
                        job.description, job.location_text, job.city,
                        job.country_code.value if job.country_code else None,
                        job.employment_type.value, job.work_arrangement.value, job.seniority,
                        job.salary_min, job.salary_max, job.salary_currency, job.salary_period,
                        job.apply_url, job.posting_url, job.ats_platform,
                        _json(list(job.required_qualifications)), job.posted_at, job.last_seen_at,
                        int(job.is_open), _int(job.employer_sponsors_visa), job.dedupe_key,
                        _json(job.raw) if job.raw is not None else None, utc_now(), job_id,
                    ),
                )
                return job_id

            conn.execute(
                """
                INSERT INTO jobs (
                    id, source, source_job_id, employer, title, description,
                    location_text, city, country_code, employment_type,
                    work_arrangement, seniority, salary_min, salary_max,
                    salary_currency, salary_period, apply_url, posting_url,
                    ats_platform, required_qualifications_json, posted_at,
                    discovered_at, last_seen_at, is_open, employer_sponsors_visa,
                    dedupe_key, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.id, job.source, job.source_job_id, job.employer, job.title,
                    job.description, job.location_text, job.city,
                    job.country_code.value if job.country_code else None,
                    job.employment_type.value, job.work_arrangement.value, job.seniority,
                    job.salary_min, job.salary_max, job.salary_currency, job.salary_period,
                    job.apply_url, job.posting_url, job.ats_platform,
                    _json(list(job.required_qualifications)), job.posted_at,
                    job.discovered_at, job.last_seen_at, int(job.is_open),
                    _int(job.employer_sponsors_visa), job.dedupe_key,
                    _json(job.raw) if job.raw is not None else None,
                ),
            )
            return job.id

    def _row_to_job(self, row: sqlite3.Row) -> Job:
        return Job(
            id=row["id"],
            source=row["source"],
            source_job_id=row["source_job_id"],
            employer=row["employer"],
            title=row["title"],
            description=row["description"],
            location_text=row["location_text"],
            city=row["city"],
            country_code=_enum(Market, row["country_code"]),
            employment_type=EmploymentType(row["employment_type"]),
            work_arrangement=WorkArrangement(row["work_arrangement"]),
            seniority=row["seniority"],
            salary_min=row["salary_min"],
            salary_max=row["salary_max"],
            salary_currency=row["salary_currency"],
            salary_period=row["salary_period"],
            apply_url=row["apply_url"],
            posting_url=row["posting_url"],
            ats_platform=row["ats_platform"],
            required_qualifications=tuple(_loads(row["required_qualifications_json"], [])),
            posted_at=row["posted_at"],
            discovered_at=row["discovered_at"],
            last_seen_at=row["last_seen_at"],
            is_open=bool(row["is_open"]),
            employer_sponsors_visa=_bool(row["employer_sponsors_visa"]),
            raw=_loads(row["raw_json"], None),
        )

    def get(self, job_id: str) -> Job | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def list_open(self) -> list[Job]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE is_open = 1 ORDER BY discovered_at DESC"
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def count(self) -> int:
        with self.db.connect() as conn:
            return int(conn.execute("SELECT count(*) FROM jobs").fetchone()[0])


class JobScoreRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, score: JobScore) -> str:
        score_id = new_id("score")
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO job_scores (
                    id, job_id, stage_a_passed, stage_b_score, subscores_json,
                    explanation, scoring_model, prompt_version, scored_at,
                    job_description_snapshot
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, scoring_model, prompt_version) DO UPDATE SET
                    stage_a_passed = excluded.stage_a_passed,
                    stage_b_score = excluded.stage_b_score,
                    subscores_json = excluded.subscores_json,
                    explanation = excluded.explanation,
                    scored_at = excluded.scored_at,
                    job_description_snapshot = excluded.job_description_snapshot
                """,
                (
                    score_id, score.job_id, _int(score.stage_a_passed),
                    score.stage_b_score, _json(score.subscores), score.explanation,
                    score.scoring_model, score.prompt_version, score.scored_at,
                    score.job_description_snapshot,
                ),
            )
        return score_id

    def latest_for_job(self, job_id: str) -> JobScore | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM job_scores WHERE job_id = ? ORDER BY scored_at DESC LIMIT 1",
                (job_id,),
            ).fetchone()
        if row is None:
            return None
        return JobScore(
            job_id=row["job_id"],
            stage_b_score=row["stage_b_score"],
            subscores=_loads(row["subscores_json"], {}),
            explanation=row["explanation"],
            scoring_model=row["scoring_model"],
            prompt_version=row["prompt_version"],
            scored_at=row["scored_at"],
            job_description_snapshot=row["job_description_snapshot"],
            stage_a_passed=_bool(row["stage_a_passed"]),
        )


class ApplicationRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, application: ApplicationRecord) -> str:
        if application.status is ApplicationStatus.SUBMITTED:
            raise SubmissionProtectionError(
                "Applications cannot be created directly in SUBMITTED status; "
                "use SubmissionService.record_submission_outcome with confirmation evidence."
            )
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO applications (
                    id, job_id, candidate_id, status, application_url,
                    ats_platform, version, resume_id, submitted_at, confirmation_reference,
                    confirmation_evidence_path, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    application.id, application.job_id, application.candidate_id,
                    application.status.value, application.application_url,
                    application.ats_platform, application.version, application.resume_id,
                    application.submitted_at, application.confirmation_reference,
                    application.confirmation_evidence_path, application.last_error,
                    application.created_at, application.updated_at,
                ),
            )
        return application.id

    def get(self, application_id: str) -> ApplicationRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM applications WHERE id = ?", (application_id,)
            ).fetchone()
        return self._row_to_application(row) if row else None

    def _row_to_application(self, row: sqlite3.Row) -> ApplicationRecord:
        return ApplicationRecord(
            id=row["id"],
            job_id=row["job_id"],
            candidate_id=row["candidate_id"],
            status=ApplicationStatus(row["status"]),
            application_url=row["application_url"],
            ats_platform=row["ats_platform"],
            version=row["version"],
            resume_id=row["resume_id"],
            submitted_at=row["submitted_at"],
            confirmation_reference=row["confirmation_reference"],
            confirmation_evidence_path=row["confirmation_evidence_path"],
            last_error=row["last_error"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def find_for_job_and_candidate(self, job_id: str, candidate_id: str) -> ApplicationRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM applications WHERE job_id = ? AND candidate_id = ?",
                (job_id, candidate_id),
            ).fetchone()
        return self._row_to_application(row) if row else None

    def list_for_candidate(self, candidate_id: str) -> list[ApplicationRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM applications WHERE candidate_id = ? ORDER BY created_at",
                (candidate_id,),
            ).fetchall()
        return [self._row_to_application(row) for row in rows]

    def has_duplicate(self, job_id: str, candidate_id: str) -> bool:
        statuses = tuple(status.value for status in ALREADY_APPLIED_STATUSES)
        placeholders = ",".join("?" for _ in statuses)
        with self.db.connect() as conn:
            row = conn.execute(
                f"""
                SELECT 1 FROM applications
                WHERE job_id = ? AND candidate_id = ? AND status IN ({placeholders})
                LIMIT 1
                """,
                (job_id, candidate_id, *statuses),
            ).fetchone()
        return row is not None

    def count_submitted_between(self, start_iso: str, end_iso: str) -> int:
        statuses = tuple(status.value for status in ALREADY_APPLIED_STATUSES)
        placeholders = ",".join("?" for _ in statuses)
        with self.db.connect() as conn:
            row = conn.execute(
                f"""
                SELECT count(*) FROM applications
                WHERE status IN ({placeholders})
                  AND submitted_at IS NOT NULL
                  AND submitted_at >= ? AND submitted_at < ?
                """,
                (*statuses, start_iso, end_iso),
            ).fetchone()
        return int(row[0])

    def count_submitted_for_employer_since(self, employer: str, start_iso: str) -> int:
        statuses = tuple(status.value for status in ALREADY_APPLIED_STATUSES)
        placeholders = ",".join("?" for _ in statuses)
        with self.db.connect() as conn:
            row = conn.execute(
                f"""
                SELECT count(*) FROM applications a
                JOIN jobs j ON j.id = a.job_id
                WHERE lower(j.employer) = lower(?)
                  AND a.status IN ({placeholders})
                  AND a.submitted_at IS NOT NULL
                  AND a.submitted_at >= ?
                """,
                (employer, *statuses, start_iso),
            ).fetchone()
        return int(row[0])

    def last_submitted_at_for_employer(self, employer: str) -> str | None:
        statuses = tuple(status.value for status in ALREADY_APPLIED_STATUSES)
        placeholders = ",".join("?" for _ in statuses)
        with self.db.connect() as conn:
            row = conn.execute(
                f"""
                SELECT max(a.submitted_at) FROM applications a
                JOIN jobs j ON j.id = a.job_id
                WHERE lower(j.employer) = lower(?)
                  AND a.status IN ({placeholders})
                """,
                (employer, *statuses),
            ).fetchone()
        return row[0] if row and row[0] else None

    def last_submitted_at(self) -> str | None:
        statuses = tuple(status.value for status in ALREADY_APPLIED_STATUSES)
        placeholders = ",".join("?" for _ in statuses)
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT max(submitted_at) FROM applications WHERE status IN ({placeholders})",
                statuses,
            ).fetchone()
        return row[0] if row and row[0] else None

    def get_with_connection(self, conn: sqlite3.Connection, application_id: str) -> ApplicationRecord | None:
        row = conn.execute("SELECT * FROM applications WHERE id = ?", (application_id,)).fetchone()
        return self._row_to_application(row) if row else None

    def update_status(
        self,
        application_id: str,
        status: ApplicationStatus,
        event_type: str = "status_changed",
        message: str | None = None,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                self._update_status(own, application_id, status, event_type, message)
            return
        self._update_status(conn, application_id, status, event_type, message)

    def _update_status(
        self,
        conn: sqlite3.Connection,
        application_id: str,
        status: ApplicationStatus,
        event_type: str,
        message: str | None,
    ) -> None:
        current = self.get_with_connection(conn, application_id)
        if current is None:
            raise ValueError(f"Unknown application: {application_id}")
        if status is ApplicationStatus.SUBMITTED:
            raise SubmissionProtectionError(
                "Direct transition to SUBMITTED is forbidden; use the verified "
                "SubmissionService submission path."
            )
        require_transition(current.status, status)
        conn.execute(
            "UPDATE applications SET status = ?, updated_at = ? WHERE id = ?",
            (status.value, utc_now(), application_id),
        )
        conn.execute(
            """
            INSERT INTO workflow_events (
                id, application_id, event_type, to_state, message
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (new_id("event"), application_id, event_type, status.value, message),
        )

    def confirm_submission(
        self,
        application_id: str,
        *,
        confirmation_evidence: str,
        submitted_at: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ApplicationRecord:
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                return self._confirm_submission(
                    own,
                    application_id,
                    confirmation_evidence=confirmation_evidence,
                    submitted_at=submitted_at,
                )
        return self._confirm_submission(
            conn,
            application_id,
            confirmation_evidence=confirmation_evidence,
            submitted_at=submitted_at,
        )

    def _confirm_submission(
        self,
        conn: sqlite3.Connection,
        application_id: str,
        *,
        confirmation_evidence: str,
        submitted_at: str | None,
    ) -> ApplicationRecord:
        current = self.get_with_connection(conn, application_id)
        if current is None:
            raise ValueError(f"Unknown application: {application_id}")
        if current.status is not ApplicationStatus.APPLYING:
            raise SubmissionProtectionError(
                f"Cannot confirm submission from {current.status.value}; application must be APPLYING."
            )
        if not confirmation_evidence or not confirmation_evidence.strip():
            raise SubmissionProtectionError("Confirmation evidence is required for a successful submission.")
        conn.execute(
            """
            UPDATE applications
            SET status = ?, submitted_at = ?, confirmation_evidence_path = ?, updated_at = ?
            WHERE id = ? AND status = ?
            """,
            (
                ApplicationStatus.SUBMITTED.value,
                submitted_at or utc_now(),
                confirmation_evidence.strip(),
                utc_now(),
                application_id,
                ApplicationStatus.APPLYING.value,
            ),
        )
        row = conn.execute("SELECT * FROM applications WHERE id = ?", (application_id,)).fetchone()
        if row is None or row["status"] != ApplicationStatus.SUBMITTED.value:
            raise SubmissionProtectionError("Submission confirmation lost a concurrent status race.")
        conn.execute(
            """
            INSERT INTO workflow_events (
                id, application_id, event_type, from_state, to_state, message
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                new_id("event"),
                application_id,
                "submitted_confirmed",
                ApplicationStatus.APPLYING.value,
                ApplicationStatus.SUBMITTED.value,
                confirmation_evidence.strip(),
            ),
        )
        return self._row_to_application(row)


class DocumentRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, document: DocumentRecord) -> str:
        if document.validation_status is DocumentValidationStatus.PASSED and not _is_valid_validation_report(
            document.validation_report
        ):
            raise ValueError(
                "A document cannot be marked PASSED without a validated report "
                "(validated, claims_checked, validator_version, evidence_ids)."
            )
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO documents (
                    id, application_id, job_id, candidate_id, resume_id,
                    document_type, version, file_path, file_format, content_hash,
                    validation_status, validation_report_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document.id, document.application_id, document.job_id,
                    document.candidate_id, document.resume_id,
                    document.document_type.value, document.version,
                    document.file_path, document.file_format.value,
                    document.content_hash, document.validation_status.value,
                    _json(document.validation_report) if document.validation_report is not None else None,
                    document.created_at, document.updated_at,
                ),
            )
            _bump_application_version(conn, document.application_id)
        return document.id

    def get(self, document_id: str) -> DocumentRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
        return self._row_to_document(row) if row else None

    def update_validation(
        self,
        document_id: str,
        status: DocumentValidationStatus,
        report: dict[str, Any],
    ) -> DocumentRecord:
        if status is DocumentValidationStatus.PASSED and not _is_valid_validation_report(report):
            raise ValueError(
                "A document cannot be marked PASSED without a validated report "
                "(validated, claims_checked, validator_version, evidence_ids)."
            )
        document = self.get(document_id)
        if document is None:
            raise ValueError(f"Unknown document: {document_id}")
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE documents SET validation_status = ?, validation_report_json = ?, updated_at = ? WHERE id = ?",
                (status.value, _json(report), utc_now(), document_id),
            )
            _bump_application_version(conn, document.application_id)
        updated = self.get(document_id)
        assert updated is not None
        return updated

    def list_for_application(self, application_id: str) -> list[DocumentRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM documents WHERE application_id = ? ORDER BY document_type, version",
                (application_id,),
            ).fetchall()
        return [self._row_to_document(row) for row in rows]

    def next_version(self, application_id: str, document_type: DocumentType) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT max(version) FROM documents WHERE application_id = ? AND document_type = ?",
                (application_id, document_type.value),
            ).fetchone()
        return int(row[0] or 0) + 1

    def invalidate_for_candidate_version(self, candidate_id: str, current_version: int) -> int:
        """Invalidate documents validated against older candidate evidence."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM documents WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchall()
        invalidated = 0
        for row in rows:
            report = _loads(row["validation_report_json"], {})
            if isinstance(report, dict) and report.get("candidate_version") == current_version:
                continue
            document = self._row_to_document(row)
            updated_report = dict(report) if isinstance(report, dict) else {}
            updated_report.update({
                "validated": False,
                "passed": False,
                "invalidated_reason": (
                    f"Candidate evidence version changed to {current_version}; "
                    "regenerate and revalidate this document."
                ),
                "candidate_version": current_version,
            })
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE documents SET validation_status = ?, validation_report_json = ?, updated_at = ? WHERE id = ?",
                    (DocumentValidationStatus.PENDING.value, _json(updated_report), utc_now(), document.id),
                )
                _bump_application_version(conn, document.application_id)
            invalidated += 1
        return invalidated

    def _row_to_document(self, row: sqlite3.Row) -> DocumentRecord:
        return DocumentRecord(
            id=row["id"],
            application_id=row["application_id"],
            job_id=row["job_id"],
            candidate_id=row["candidate_id"],
            resume_id=row["resume_id"],
            document_type=DocumentType(row["document_type"]),
            version=row["version"],
            file_path=row["file_path"],
            file_format=DocumentFormat(row["file_format"]),
            content_hash=row["content_hash"],
            validation_status=DocumentValidationStatus(row["validation_status"]),
            validation_report=_loads(row["validation_report_json"], None),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


class ApplicationAnswerRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, answer: ApplicationAnswerRecord) -> str:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO application_answers (
                    id, application_id, question_key, question_text, answer_text,
                    source, verified, policy_category, review_required, required,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    answer.id, answer.application_id, answer.question_key,
                    answer.question_text, answer.answer_text, answer.source,
                    int(answer.verified), answer.policy_category.value,
                    int(answer.review_required), int(answer.required),
                    answer.created_at, answer.updated_at,
                ),
            )
            _bump_application_version(conn, answer.application_id)
        return answer.id

    def list_for_application(self, application_id: str) -> list[ApplicationAnswerRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM application_answers WHERE application_id = ?",
                (application_id,),
            ).fetchall()
        return [
            ApplicationAnswerRecord(
                id=row["id"],
                application_id=row["application_id"],
                question_key=row["question_key"],
                question_text=row["question_text"],
                answer_text=row["answer_text"],
                source=row["source"],
                verified=bool(row["verified"]),
                policy_category=AnswerCategory(row["policy_category"]),
                review_required=bool(row["review_required"]),
                required=bool(row["required"]),
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            for row in rows
        ]


def _audit_payload(record: AuditRecord) -> str:
    return _json({
        "application_id": record.application_id,
        "job_id": record.job_id,
        "event_type": record.event_type,
        "actor": record.actor,
        "candidate_profile_version": record.candidate_profile_version,
        "document_versions": record.document_versions,
        "answers": record.answers,
        "policy_decision": record.policy_decision,
        "timestamp": record.timestamp,
        "confirmation_evidence": record.confirmation_evidence,
    })


class AuditRepository:
    def __init__(self, db: Database):
        self.db = db

    def append(self, record: AuditRecord, *, conn: sqlite3.Connection | None = None) -> AuditRecord:
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                return self._append(own, record)
        return self._append(conn, record)

    def _append(self, conn: sqlite3.Connection, record: AuditRecord) -> AuditRecord:
        previous = conn.execute(
            "SELECT record_hash FROM audit_logs ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        previous_hash = previous["record_hash"] if previous else None
        payload = _audit_payload(record)
        record_hash = hashlib.sha256(
            f"{previous_hash or ''}{payload}".encode("utf-8")
        ).hexdigest()
        audit = AuditRecord(
            id=record.id or new_id("audit"),
            application_id=record.application_id,
            job_id=record.job_id,
            event_type=record.event_type,
            actor=record.actor,
            candidate_profile_version=record.candidate_profile_version,
            document_versions=record.document_versions,
            answers=record.answers,
            policy_decision=record.policy_decision,
            timestamp=record.timestamp or utc_now(),
            previous_hash=previous_hash,
            record_hash=record_hash,
            confirmation_evidence=record.confirmation_evidence,
        )
        conn.execute(
            """
            INSERT INTO audit_logs (
                id, application_id, job_id, event_type, actor,
                candidate_profile_version, document_versions_json,
                answers_json, policy_decision_json, timestamp,
                previous_hash, record_hash, confirmation_evidence
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit.id, audit.application_id, audit.job_id,
                audit.event_type, audit.actor,
                audit.candidate_profile_version,
                _json(audit.document_versions), _json(audit.answers),
                _json(audit.policy_decision), audit.timestamp,
                audit.previous_hash, audit.record_hash,
                audit.confirmation_evidence,
            ),
        )
        return audit

    def verify_chain(self) -> bool:
        """Recompute the append-only hash chain and report whether it is intact."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY rowid").fetchall()
        previous_hash: str | None = None
        for row in rows:
            record = AuditRecord(
                id=row["id"],
                application_id=row["application_id"],
                job_id=row["job_id"],
                event_type=row["event_type"],
                actor=row["actor"],
                candidate_profile_version=row["candidate_profile_version"],
                document_versions=_loads(row["document_versions_json"], {}),
                answers=_loads(row["answers_json"], {}),
                policy_decision=_loads(row["policy_decision_json"], {}),
                timestamp=row["timestamp"],
                previous_hash=row["previous_hash"],
                record_hash=row["record_hash"],
                confirmation_evidence=row["confirmation_evidence"],
            )
            expected = hashlib.sha256(
                f"{previous_hash or ''}{_audit_payload(record)}".encode("utf-8")
            ).hexdigest()
            if record.previous_hash != previous_hash or record.record_hash != expected:
                return False
            previous_hash = record.record_hash
        return True

    def list_for_application(self, application_id: str) -> list[AuditRecord]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE application_id = ? ORDER BY rowid",
                (application_id,),
            ).fetchall()
        return [
            AuditRecord(
                id=row["id"],
                application_id=row["application_id"],
                job_id=row["job_id"],
                event_type=row["event_type"],
                actor=row["actor"],
                candidate_profile_version=row["candidate_profile_version"],
                document_versions=_loads(row["document_versions_json"], {}),
                answers=_loads(row["answers_json"], {}),
                policy_decision=_loads(row["policy_decision_json"], {}),
                timestamp=row["timestamp"],
                previous_hash=row["previous_hash"],
                record_hash=row["record_hash"],
                confirmation_evidence=row["confirmation_evidence"],
            )
            for row in rows
        ]


class SubmissionPermissionRepository:
    def __init__(self, db: Database):
        self.db = db

    def record(self, permission: SubmissionPermissionRecord, *, conn: sqlite3.Connection | None = None) -> str:
        if conn is None:
            with self.db.transaction(immediate=True) as own:
                return self._record(own, permission)
        return self._record(conn, permission)

    def _record(self, conn: sqlite3.Connection, permission: SubmissionPermissionRecord) -> str:
        conn.execute(
            """
            INSERT INTO submission_permissions (
                id, application_id, policy_version, decision, mode,
                reasons_json, conditions_json, application_version,
                document_versions_json, authorization_fingerprint,
                human_approved, approved_by, approval_source, approval_at,
                audit_ref, decided_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(application_id, policy_version) DO UPDATE SET
                decision = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN submission_permissions.decision ELSE excluded.decision END,
                mode = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN submission_permissions.mode ELSE excluded.mode END,
                reasons_json = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN submission_permissions.reasons_json ELSE excluded.reasons_json END,
                conditions_json = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN submission_permissions.conditions_json ELSE excluded.conditions_json END,
                application_version = excluded.application_version,
                document_versions_json = excluded.document_versions_json,
                authorization_fingerprint = excluded.authorization_fingerprint,
                human_approved = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN 1 ELSE excluded.human_approved END,
                approved_by = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN submission_permissions.approved_by ELSE excluded.approved_by END,
                approval_source = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN submission_permissions.approval_source ELSE excluded.approval_source END,
                approval_at = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN submission_permissions.approval_at ELSE excluded.approval_at END,
                audit_ref = CASE
                    WHEN submission_permissions.human_approved = 1
                     AND submission_permissions.authorization_fingerprint = excluded.authorization_fingerprint
                    THEN COALESCE(submission_permissions.audit_ref, excluded.audit_ref)
                    ELSE excluded.audit_ref END,
                decided_at = excluded.decided_at,
                expires_at = excluded.expires_at
            """,
            (
                permission.id, permission.application_id,
                permission.policy_version, permission.decision.value,
                permission.mode.value, _json(list(permission.reasons)),
                _json(permission.conditions), permission.application_version,
                _json(permission.document_versions),
                permission.authorization_fingerprint,
                int(permission.human_approved), permission.approved_by,
                permission.approval_source, permission.approval_at,
                permission.audit_ref, permission.decided_at,
                permission.expires_at,
            ),
        )
        return permission.id

    def get(self, application_id: str, policy_version: str, *, conn: sqlite3.Connection | None = None) -> SubmissionPermissionRecord | None:
        if conn is None:
            with self.db.connect() as own:
                return self._get(own, application_id, policy_version)
        return self._get(conn, application_id, policy_version)

    def _get(self, conn: sqlite3.Connection, application_id: str, policy_version: str) -> SubmissionPermissionRecord | None:
        row = conn.execute(
            "SELECT * FROM submission_permissions WHERE application_id = ? AND policy_version = ?",
            (application_id, policy_version),
        ).fetchone()
        return self._row_to_permission(row) if row else None

    def is_human_approved(
        self,
        application_id: str,
        policy_version: str,
        authorization_fingerprint: str,
    ) -> bool:
        permission = self.get(application_id, policy_version)
        return bool(
            permission
            and permission.human_approved
            and permission.authorization_fingerprint == authorization_fingerprint
        )

    def _row_to_permission(self, row: sqlite3.Row) -> SubmissionPermissionRecord:
        return SubmissionPermissionRecord(
            id=row["id"],
            application_id=row["application_id"],
            policy_version=row["policy_version"],
            decision=PolicyDecision(row["decision"]),
            mode=SubmissionMode(row["mode"]),
            reasons=tuple(_loads(row["reasons_json"], [])),
            conditions=_loads(row["conditions_json"], {}),
            application_version=row["application_version"],
            document_versions=_loads(row["document_versions_json"], {}),
            authorization_fingerprint=row["authorization_fingerprint"] or "",
            human_approved=bool(row["human_approved"]),
            approved_by=row["approved_by"],
            approval_source=row["approval_source"],
            approval_at=row["approval_at"],
            audit_ref=row["audit_ref"],
            decided_at=row["decided_at"],
            expires_at=row["expires_at"],
        )


class WorkflowEventRepository:
    def __init__(self, db: Database):
        self.db = db

    def append(self, event: WorkflowEvent) -> WorkflowEvent:
        with self.db.transaction() as conn:
            if event.idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM workflow_events WHERE idempotency_key = ?",
                    (event.idempotency_key,),
                ).fetchone()
                if existing is not None:
                    return self._row_to_event(existing)
            conn.execute(
                """
                INSERT INTO workflow_events (
                    id, application_id, job_id, event_type, from_state, to_state,
                    message, metadata_json, idempotency_key, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id, event.application_id, event.job_id,
                    event.event_type,
                    event.from_state.value if event.from_state else None,
                    event.to_state.value if event.to_state else None,
                    event.message,
                    _json(event.metadata) if event.metadata is not None else None,
                    event.idempotency_key, event.created_at,
                ),
            )
        return event

    def _row_to_event(self, row: sqlite3.Row) -> WorkflowEvent:
        return WorkflowEvent(
            id=row["id"],
            application_id=row["application_id"],
            job_id=row["job_id"],
            event_type=row["event_type"],
            from_state=_enum(ApplicationStatus, row["from_state"]),
            to_state=_enum(ApplicationStatus, row["to_state"]),
            message=row["message"],
            metadata=_loads(row["metadata_json"], None),
            idempotency_key=row["idempotency_key"],
            created_at=row["created_at"],
        )


class EmployerAccountRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, account: EmployerAccountRecord) -> str:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO employer_accounts (
                    id, employer_name, employer_domain, ats_platform,
                    registration_status, account_email, verification_status,
                    login_status, existing_account_detected,
                    last_successful_login_at, credential_reference, notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account.id, account.employer_name, account.employer_domain,
                    account.ats_platform, account.registration_status,
                    account.account_email, account.verification_status,
                    account.login_status, _int(account.existing_account_detected),
                    account.last_successful_login_at, account.credential_reference,
                    account.notes, account.created_at, account.updated_at,
                ),
            )
        return account.id

    def get(self, account_id: str) -> EmployerAccountRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM employer_accounts WHERE id = ?", (account_id,)
            ).fetchone()
        return self._row_to_account(row) if row else None

    def _row_to_account(self, row: sqlite3.Row) -> EmployerAccountRecord:
        return EmployerAccountRecord(
            id=row["id"],
            employer_name=row["employer_name"],
            employer_domain=row["employer_domain"],
            ats_platform=row["ats_platform"],
            registration_status=row["registration_status"],
            account_email=row["account_email"],
            verification_status=row["verification_status"],
            login_status=row["login_status"],
            existing_account_detected=_bool(row["existing_account_detected"]),
            last_successful_login_at=row["last_successful_login_at"],
            credential_reference=row["credential_reference"],
            notes=row["notes"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


class EmailRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, email: EmailRecord) -> str:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO emails (
                    id, gmail_message_id, thread_id, from_address, subject,
                    received_at, snippet, category, application_id,
                    employer_domain, processed_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    email.id, email.gmail_message_id, email.thread_id,
                    email.from_address, email.subject, email.received_at,
                    email.snippet, email.category, email.application_id,
                    email.employer_domain, email.processed_at, email.created_at,
                ),
            )
        return email.id
