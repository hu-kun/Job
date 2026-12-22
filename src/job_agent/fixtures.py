"""Load synthetic fixtures.

Fixtures are deliberately synthetic: names, emails, employers, URLs, metrics,
and dates are fabricated for tests. No real candidate data belongs here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dataclasses import asdict

from .models import (
    Achievement,
    AnswerCategory,
    CandidateIdentity,
    CandidateProfile,
    CareerPreferences,
    CoverLetterTemplate,
    DocumentFormat,
    EducationRecord,
    EmploymentRecord,
    EmploymentType,
    ImmigrationProfile,
    Job,
    JobScore,
    Market,
    ResearchExperience,
    ResumeVersion,
    SalaryExpectation,
    Skill,
    VerificationStatus,
    VerifiedAnswer,
    WorkArrangement,
    WorkAuthorizationStatus,
    WorkPermitEligibility,
    new_id,
)


def _read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _verification(value: str | None) -> VerificationStatus:
    return VerificationStatus.from_storage(value)


def load_candidate(path: str | Path) -> CandidateProfile:
    return candidate_from_dict(_read_json(path))


def candidate_from_dict(data: dict[str, Any]) -> CandidateProfile:
    identity_data = data["identity"]
    identity = CandidateIdentity(
        full_name=identity_data["full_name"],
        preferred_name=identity_data.get("preferred_name"),
        email=identity_data["email"],
        phone=identity_data.get("phone"),
        current_country=identity_data.get("current_country"),
        current_city=identity_data.get("current_city"),
        linkedin_url=identity_data.get("linkedin_url"),
        github_url=identity_data.get("github_url"),
        website_url=identity_data.get("website_url"),
        summary=identity_data.get("summary"),
    )

    education = tuple(
        EducationRecord(
            id=item.get("id") or new_id("edu"),
            institution=item["institution"],
            degree=item.get("degree"),
            discipline=item.get("discipline"),
            start_date=item.get("start_date"),
            end_date=item.get("end_date"),
            location=item.get("location"),
            verification_status=_verification(item.get("verification_status")),
            evidence=item.get("evidence"),
        )
        for item in data.get("education", [])
    )
    employment = tuple(
        EmploymentRecord(
            id=item.get("id") or new_id("emp"),
            employer=item["employer"],
            title=item["title"],
            location=item.get("location"),
            start_date=item.get("start_date"),
            end_date=item.get("end_date"),
            is_current=bool(item.get("is_current", False)),
            summary=item.get("summary"),
            verification_status=_verification(item.get("verification_status")),
            evidence=item.get("evidence"),
            allows_concurrent=bool(item.get("allows_concurrent", False)),
            created_at=item.get("created_at") or "2026-12-13T00:00:00Z",
            updated_at=item.get("updated_at") or "2026-12-13T00:00:00Z",
        )
        for item in data.get("employment", [])
    )
    achievements = tuple(
        Achievement(
            id=item.get("id") or new_id("ach"),
            employment_id=item.get("employment_id"),
            title=item["title"],
            description=item["description"],
            metric_value=item.get("metric_value"),
            metric_unit=item.get("metric_unit"),
            verification_status=_verification(item.get("verification_status")),
            evidence=item.get("evidence"),
        )
        for item in data.get("achievements", [])
    )
    skills = tuple(
        Skill(
            id=item.get("id") or new_id("skill"),
            name=item["name"],
            category=item.get("category"),
            verification_status=_verification(item.get("verification_status")),
            evidence=item.get("evidence"),
        )
        for item in data.get("skills", [])
    )
    research = tuple(
        ResearchExperience(
            id=item.get("id") or new_id("research"),
            institution=item["institution"],
            role=item["role"],
            topic=item.get("topic"),
            start_date=item.get("start_date"),
            end_date=item.get("end_date"),
            description=item.get("description"),
            verification_status=_verification(item.get("verification_status")),
            evidence=item.get("evidence"),
        )
        for item in data.get("research", [])
    )

    prefs_data = data.get("career_preferences", {})
    salary_expectations = tuple(
        SalaryExpectation(
            market=Market(item["market"]),
            currency=item["currency"],
            amount=float(item["amount"]),
            period=item["period"],
            verified=bool(item.get("verified", False)),
            source=item.get("source", ""),
            notes=item.get("notes"),
        )
        for item in prefs_data.get("salary_expectations", [])
    )
    preferences = CareerPreferences(
        target_titles=tuple(prefs_data.get("target_titles", [])),
        job_families=tuple(prefs_data.get("job_families", [])),
        preferred_countries=tuple(Market(item) for item in prefs_data.get("preferred_countries", [])),
        preferred_cities=tuple(prefs_data.get("preferred_cities", [])),
        work_arrangements=tuple(
            WorkArrangement(item) for item in prefs_data.get("work_arrangements", [])
        ),
        employment_types=tuple(
            EmploymentType(item) for item in prefs_data.get("employment_types", [])
        ),
        seniority_targets=tuple(prefs_data.get("seniority_targets", [])),
        industries=tuple(prefs_data.get("industries", [])),
        excluded_employers=tuple(prefs_data.get("excluded_employers", [])),
        salary_expectations=salary_expectations,
        notes=prefs_data.get("notes"),
    )

    immigration_profiles = tuple(
        ImmigrationProfile(
            id=item.get("id") or new_id("imm"),
            market=Market(item["market"]),
            citizenship_country=item.get("citizenship_country"),
            current_residence_country=item.get("current_residence_country"),
            residence_status=item.get("residence_status"),
            work_authorization_status=(
                WorkAuthorizationStatus(item["work_authorization_status"])
                if item.get("work_authorization_status") is not None
                else None
            ),
            work_permit_eligibility=(
                WorkPermitEligibility(item["work_permit_eligibility"])
                if item.get("work_permit_eligibility") is not None
                else None
            ),
            requires_employer_sponsorship=item.get("requires_employer_sponsorship"),
            existing_work_permit_type=item.get("existing_work_permit_type"),
            existing_work_permit_expiry=item.get("existing_work_permit_expiry"),
            employer_sponsorship_available=item.get("employer_sponsorship_available"),
            verification_status=_verification(item.get("verification_status")),
            evidence=item.get("evidence"),
            notes=item.get("notes"),
        )
        for item in data.get("immigration_profiles", [])
    )

    resumes = tuple(
        ResumeVersion(
            id=item.get("id") or new_id("resume"),
            name=item["name"],
            file_path=item["file_path"],
            format=DocumentFormat(item.get("format", "pdf")),
            is_master=bool(item.get("is_master", False)),
            target_family=item.get("target_family"),
            verification_status=_verification(item.get("verification_status")),
        )
        for item in data.get("resumes", [])
    )
    templates = tuple(
        CoverLetterTemplate(
            id=item.get("id") or new_id("template"),
            name=item["name"],
            file_path=item["file_path"],
            format=DocumentFormat(item.get("format", "md")),
            target_family=item.get("target_family"),
            verification_status=_verification(item.get("verification_status")),
        )
        for item in data.get("cover_letter_templates", [])
    )
    answers = tuple(
        VerifiedAnswer(
            id=item.get("id") or new_id("answer"),
            question_key=item["question_key"],
            question_text=item["question_text"],
            answer_text=item.get("answer_text"),
            category=AnswerCategory(item["category"]),
            verified=bool(item.get("verified", False)),
            review_required=bool(item.get("review_required", False)),
            evidence=item.get("evidence"),
        )
        for item in data.get("verified_answers", [])
    )

    return CandidateProfile(
        id=data["id"],
        version=int(data["version"]),
        identity=identity,
        education=education,
        employment=employment,
        achievements=achievements,
        skills=skills,
        research=research,
        preferences=preferences,
        immigration_profiles=immigration_profiles,
        resumes=resumes,
        cover_letter_templates=templates,
        verified_answers=answers,
        created_at=data.get("created_at") or "2026-12-13T00:00:00Z",
        updated_at=data.get("updated_at") or "2026-12-13T00:00:00Z",
    )


def candidate_to_dict(candidate: CandidateProfile) -> dict[str, Any]:
    """Serialize the canonical profile without filesystem paths or secrets."""
    return asdict(candidate)


def load_jobs(path: str | Path) -> list[Job]:
    data = _read_json(path)
    raw_jobs = data["jobs"] if isinstance(data, dict) else data
    jobs: list[Job] = []
    for item in raw_jobs:
        jobs.append(
            Job(
                id=item["id"],
                source=item["source"],
                source_job_id=item["source_job_id"],
                employer=item["employer"],
                title=item["title"],
                description=item["description"],
                location_text=item["location_text"],
                city=item.get("city"),
                country_code=Market(item["country_code"]) if item.get("country_code") else None,
                employment_type=EmploymentType(item.get("employment_type", "unknown")),
                work_arrangement=WorkArrangement(item.get("work_arrangement", "unknown")),
                apply_url=item["apply_url"],
                posting_url=item.get("posting_url"),
                ats_platform=item["ats_platform"],
                seniority=item.get("seniority"),
                salary_min=item.get("salary_min"),
                salary_max=item.get("salary_max"),
                salary_currency=item.get("salary_currency"),
                salary_period=item.get("salary_period"),
                required_qualifications=tuple(item.get("required_qualifications", [])),
                posted_at=item.get("posted_at"),
                discovered_at=item.get("discovered_at") or "2026-12-13T00:00:00Z",
                last_seen_at=item.get("last_seen_at") or "2026-12-13T00:00:00Z",
                is_open=bool(item.get("is_open", True)),
                employer_sponsors_visa=item.get("employer_sponsors_visa"),
                raw=item,
            )
        )
    return jobs


def load_job_scores(path: str | Path) -> list[JobScore]:
    data = _read_json(path)
    raw_scores = data["scores"] if isinstance(data, dict) else data
    return [
        JobScore(
            job_id=item["job_id"],
            stage_b_score=float(item["stage_b_score"]),
            subscores={key: float(value) for key, value in item.get("subscores", {}).items()},
            explanation=item["explanation"],
            scoring_model=item["scoring_model"],
            prompt_version=item["prompt_version"],
            scored_at=item["scored_at"],
            job_description_snapshot=item["job_description_snapshot"],
            stage_a_passed=item.get("stage_a_passed"),
        )
        for item in raw_scores
    ]
