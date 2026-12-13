"""Deterministic Stage A hard-eligibility checks.

No LLM is involved. Every check returns pass, fail, or review. A review result
is not a pass: it blocks automatic submission and sends the application to a
human.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from ..models import (
    ALREADY_APPLIED_STATUSES,
    ApplicationRecord,
    CandidateProfile,
    CheckStatus,
    EligibilityCheck,
    EligibilityResult,
    EmploymentType,
    Job,
    WorkArrangement,
)
from .immigration import ImmigrationEngine, ImmigrationRules


@dataclass(frozen=True)
class EligibilityContext:
    candidate: CandidateProfile
    job: Job
    immigration_rules: ImmigrationRules
    existing_applications: tuple[ApplicationRecord, ...] = ()
    now: datetime | None = None


class EligibilityEngine:
    def __init__(self, immigration: ImmigrationEngine | None = None):
        self.immigration = immigration or ImmigrationEngine()

    def evaluate(self, context: EligibilityContext) -> EligibilityResult:
        candidate = context.candidate
        job = context.job
        checks: list[EligibilityCheck] = []

        def add(name: str, status: CheckStatus, reason: str) -> None:
            checks.append(EligibilityCheck(name=name, status=status, reason=reason))

        # Job availability.
        if job.is_open:
            add("job_availability", CheckStatus.PASS, "Job is open.")
        else:
            add("job_availability", CheckStatus.FAIL, "Job is not open.")

        market = job.country_code
        if market is None:
            add("country_location", CheckStatus.REVIEW, "Job country is unknown.")
        elif market not in candidate.preferences.preferred_countries:
            add(
                "country_location",
                CheckStatus.FAIL,
                f"{market.value} is not in the candidate's preferred countries.",
            )
        else:
            add("country_location", CheckStatus.PASS, f"Job is in preferred market {market.value}.")

        # Employer exclusion list.
        employer = job.employer.strip().lower()
        excluded = {
            item.strip().lower()
            for item in candidate.preferences.excluded_employers
            if item.strip()
        }
        if employer in excluded:
            add("employer_exclusion", CheckStatus.FAIL, f"{job.employer} is on the exclusion list.")
        else:
            add("employer_exclusion", CheckStatus.PASS, "Employer is not excluded.")

        # Duplicate application. This is the job-id check; normalized
        # employer/title/location duplicate merging is handled at discovery.
        duplicate = any(
            application.job_id == job.id
            and application.candidate_id == candidate.id
            and application.status in ALREADY_APPLIED_STATUSES
            for application in context.existing_applications
        )
        if duplicate:
            add("duplicate_application", CheckStatus.FAIL, "An application to this job already exists.")
        else:
            add("duplicate_application", CheckStatus.PASS, "No existing application for this job.")

        # Employment type.
        if job.employment_type is EmploymentType.UNKNOWN:
            add("employment_type", CheckStatus.REVIEW, "Employment type is unknown.")
        elif candidate.preferences.employment_types and job.employment_type not in candidate.preferences.employment_types:
            add(
                "employment_type",
                CheckStatus.FAIL,
                f"{job.employment_type.value} is not in the candidate's target employment types.",
            )
        else:
            add("employment_type", CheckStatus.PASS, "Employment type matches.")

        # Work arrangement.
        if job.work_arrangement is WorkArrangement.UNKNOWN:
            add("work_arrangement", CheckStatus.REVIEW, "Work arrangement is unknown.")
        elif candidate.preferences.work_arrangements and job.work_arrangement not in candidate.preferences.work_arrangements:
            add(
                "work_arrangement",
                CheckStatus.FAIL,
                f"{job.work_arrangement.value} is not in the candidate's target arrangements.",
            )
        else:
            add("work_arrangement", CheckStatus.PASS, "Work arrangement matches.")

        # Seniority.
        if job.seniority is None:
            if candidate.preferences.seniority_targets:
                add("seniority", CheckStatus.REVIEW, "Job seniority is unknown.")
            else:
                add("seniority", CheckStatus.PASS, "No seniority preference is configured.")
        elif candidate.preferences.seniority_targets:
            targets = {item.strip().lower() for item in candidate.preferences.seniority_targets}
            if job.seniority.strip().lower() in targets:
                add("seniority", CheckStatus.PASS, "Seniority matches.")
            else:
                add(
                    "seniority",
                    CheckStatus.FAIL,
                    f"{job.seniority} is not in the candidate's target seniority.",
                )
        else:
            add("seniority", CheckStatus.PASS, "No seniority preference is configured.")

        # Salary expectation.
        if market is None:
            add("salary_expectation", CheckStatus.REVIEW, "Cannot compare salary without a market.")
        else:
            expectation = candidate.salary_expectation_for(market)
            if expectation is None:
                add(
                    "salary_expectation",
                    CheckStatus.REVIEW,
                    f"No salary expectation is configured for {market.value}.",
                )
            elif (
                job.salary_min is None
                or job.salary_max is None
                or not job.salary_currency
                or job.salary_period not in {"month", "year"}
            ):
                add("salary_expectation", CheckStatus.REVIEW, "Job salary is missing or incomplete.")
            elif job.salary_currency.upper() != expectation.currency.upper():
                add(
                    "salary_expectation",
                    CheckStatus.REVIEW,
                    f"Job currency {job.salary_currency} differs from expectation {expectation.currency}; FX review required.",
                )
            else:
                top = job.salary_annual_max or 0.0
                base = job.salary_annual_min or top
                if top < expectation.annual_amount:
                    add(
                        "salary_expectation",
                        CheckStatus.FAIL,
                        f"Top of range {job.salary_currency} {top:,.0f}/year is below "
                        f"{expectation.currency} {expectation.annual_amount:,.0f}/year.",
                    )
                elif base < expectation.annual_amount:
                    add(
                        "salary_expectation",
                        CheckStatus.PASS,
                        "Top of range clears the target; base is below target.",
                    )
                else:
                    add("salary_expectation", CheckStatus.PASS, "Salary range clears the target.")

        # Immigration.
        if market is None:
            add("immigration", CheckStatus.REVIEW, "Cannot assess immigration without a market.")
        else:
            assessment = self.immigration.assess(
                candidate.immigration_for(market),
                market,
                context.immigration_rules,
                employer_sponsors_visa=job.employer_sponsors_visa,
                now=context.now or datetime.now(timezone.utc),
            )
            if assessment.eligible is False:
                add("immigration", CheckStatus.FAIL, "; ".join(assessment.reasons))
            elif assessment.eligible is None or assessment.review_required:
                add("immigration", CheckStatus.REVIEW, "; ".join(assessment.reasons))
            else:
                add("immigration", CheckStatus.PASS, "; ".join(assessment.reasons))

        # Required qualifications: deterministic text matching against
        # verified skills and verified experience/achievement text. A missing
        # phrase is a review, not an automatic rejection, because natural
        # language requirements need human judgment.
        if not job.required_qualifications:
            add("required_qualifications", CheckStatus.PASS, "No required qualifications listed.")
        else:
            corpus_parts: list[str] = []
            corpus_parts.extend(
                skill.name.lower()
                for skill in candidate.skills
                if skill.verification_status.value == "verified"
            )
            corpus_parts.extend(
                (employment.summary or "").lower()
                for employment in candidate.employment
                if employment.verification_status.value == "verified"
            )
            corpus_parts.extend(
                achievement.description.lower()
                for achievement in candidate.achievements
                if achievement.verification_status.value == "verified"
            )
            corpus = " ".join(corpus_parts)
            missing = [
                requirement
                for requirement in job.required_qualifications
                if requirement.strip().lower() not in corpus
            ]
            if missing:
                add(
                    "required_qualifications",
                    CheckStatus.REVIEW,
                    "Unmatched requirements need human review: " + ", ".join(missing),
                )
            else:
                add("required_qualifications", CheckStatus.PASS, "All listed qualifications appear in verified facts.")

        return EligibilityResult(checks=tuple(checks))
