"""Deterministic candidate knowledge-base and evidence validation.

The validator derives explicit CandidateFact records from the profile. It does
not promote unverified information and does not delete or overwrite conflicts;
it reports them for human review.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from enum import Enum
import re
from typing import Any

from ..models import (
    CandidateProfile,
    EducationRecord,
    EmploymentRecord,
    VerificationStatus,
    utc_now,
)


VALIDATOR_VERSION = "candidate-facts-v1"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


class FactVerificationState(str, Enum):
    VERIFIED = "verified"
    USER_PROVIDED_UNVERIFIED = "user_provided_unverified"
    UNKNOWN = "unknown"
    CONFLICTED = "conflicted"


@dataclass(frozen=True)
class CandidateFact:
    fact_id: str
    candidate_id: str
    category: str
    value: str | None
    verification_state: FactVerificationState
    evidence_ids: tuple[str, ...]
    evidence_source: str | None
    created_at: str
    updated_at: str
    profile_version: int


@dataclass(frozen=True)
class CandidateValidationIssue:
    code: str
    message: str
    fact_ids: tuple[str, ...]
    severity: str = "error"
    review_required: bool = True


@dataclass(frozen=True)
class CandidateValidationReport:
    profile_version: int
    validator_version: str
    facts: tuple[CandidateFact, ...]
    issues: tuple[CandidateValidationIssue, ...]
    passed: bool
    conflicted_fact_ids: tuple[str, ...]
    unknown_fact_ids: tuple[str, ...]
    unverified_fact_ids: tuple[str, ...]
    duplicate_evidence_ids: tuple[str, ...]
    generated_at: str

    def facts_by_id(self) -> dict[str, CandidateFact]:
        return {fact.fact_id: fact for fact in self.facts}

    def facts_in_state(self, state: FactVerificationState) -> tuple[CandidateFact, ...]:
        return tuple(fact for fact in self.facts if fact.verification_state is state)


@dataclass(frozen=True)
class _ParsedDate:
    value: date
    precision: str  # year | month | day
    present: bool = False


_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def parse_fact_date(value: str | None) -> _ParsedDate | None:
    """Parse year, year-month, ISO day, month-name/year, or Present."""
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    if text.lower() in {"present", "current", "now", "today"}:
        return _ParsedDate(date.max, "present", present=True)
    match = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", text)
    if match:
        year = int(match.group(1))
        month = int(match.group(2) or 1)
        day = int(match.group(3) or 1)
        try:
            return _ParsedDate(date(year, month, day), "day" if match.group(3) else "month" if match.group(2) else "year")
        except ValueError:
            return None
    match = re.fullmatch(r"([A-Za-z]+)\s+(\d{4})", text)
    if match and match.group(1).lower() in _MONTHS:
        try:
            return _ParsedDate(date(int(match.group(2)), _MONTHS[match.group(1).lower()], 1), "month")
        except ValueError:
            return None
    return None


def _date_bounds(parsed: _ParsedDate) -> tuple[date, date]:
    if parsed.present:
        return date.max, date.max
    if parsed.precision == "year":
        return date(parsed.value.year, 1, 1), date(parsed.value.year, 12, 31)
    if parsed.precision == "month":
        year, month = parsed.value.year, parsed.value.month
        next_month = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
        end = date.fromordinal(next_month.toordinal() - 1)
        return date(year, month, 1), end
    return parsed.value, parsed.value


def _evidence_ids(evidence: str | None) -> tuple[str, ...]:
    if not evidence:
        return ()
    return tuple(part.strip() for part in re.split(r"[;,]+", evidence) if part.strip())


def _value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class CandidateKnowledgeBaseValidator:
    def __init__(self, validator_version: str = VALIDATOR_VERSION):
        self.validator_version = validator_version

    def validate(self, profile: CandidateProfile) -> CandidateValidationReport:
        facts: list[CandidateFact] = []
        issues: list[CandidateValidationIssue] = []

        def add(
            fact_id: str,
            category: str,
            value: Any,
            verification: VerificationStatus | None,
            evidence: str | None,
            created_at: str,
            updated_at: str,
            source: str = "candidate_profile",
        ) -> CandidateFact:
            text = _value(value)
            ids = _evidence_ids(evidence)
            if text is None:
                state = FactVerificationState.UNKNOWN
            elif verification is VerificationStatus.VERIFIED and ids:
                state = FactVerificationState.VERIFIED
            elif verification in {VerificationStatus.VERIFIED, VerificationStatus.UNVERIFIED, VerificationStatus.SELF_REPORTED}:
                state = FactVerificationState.USER_PROVIDED_UNVERIFIED
            else:
                state = FactVerificationState.UNKNOWN
            fact = CandidateFact(
                fact_id=fact_id,
                candidate_id=profile.id,
                category=category,
                value=text,
                verification_state=state,
                evidence_ids=ids,
                evidence_source=source if ids else None,
                created_at=created_at,
                updated_at=updated_at,
                profile_version=profile.version,
            )
            facts.append(fact)
            if text is None:
                pass  # unknown facts are reported through unknown_fact_ids
            if verification is VerificationStatus.VERIFIED and not ids:
                issues.append(CandidateValidationIssue(
                    "missing_evidence",
                    f"Verified fact {fact_id} has no evidence identifier.",
                    (fact_id,),
                ))
            if len(ids) != len(set(ids)):
                issues.append(CandidateValidationIssue(
                    "duplicate_evidence_id",
                    f"Fact {fact_id} repeats an evidence identifier.",
                    (fact_id,),
                ))
            return fact

        identity = profile.identity
        for field_name in ("full_name", "email", "phone", "current_country", "current_city", "linkedin_url", "github_url", "website_url"):
            add(
                f"identity:{field_name}",
                "identity",
                getattr(identity, field_name, None),
                VerificationStatus.UNVERIFIED,
                None,
                profile.created_at,
                profile.updated_at,
            )

        for item in profile.education:
            for field_name in ("institution", "degree", "discipline", "start_date", "end_date", "location"):
                add(
                    f"education:{item.id}:{field_name}",
                    "education",
                    getattr(item, field_name),
                    item.verification_status,
                    item.evidence,
                    item.created_at,
                    item.updated_at,
                )

        for item in profile.employment:
            for field_name in ("employer", "title", "start_date", "end_date", "location", "summary"):
                add(
                    f"employment:{item.id}:{field_name}",
                    "employment",
                    getattr(item, field_name),
                    item.verification_status,
                    item.evidence,
                    item.created_at,
                    item.updated_at,
                )

        for item in profile.achievements:
            for field_name in ("title", "description"):
                add(
                    f"achievement:{item.id}:{field_name}",
                    "achievement",
                    getattr(item, field_name),
                    item.verification_status,
                    item.evidence,
                    item.created_at,
                    item.updated_at,
                )

        for item in profile.skills:
            add(
                f"skill:{item.id}:name",
                "skill",
                item.name,
                item.verification_status,
                item.evidence,
                item.created_at,
                item.updated_at,
            )

        for item in profile.research:
            for field_name in ("institution", "role", "topic", "description"):
                add(
                    f"research:{item.id}:{field_name}",
                    "research",
                    getattr(item, field_name),
                    item.verification_status,
                    item.evidence,
                    item.created_at,
                    item.updated_at,
                )

        for item in profile.immigration_profiles:
            for field_name, value in (
                ("work_authorization_status", item.work_authorization_status.value if item.work_authorization_status else None),
                ("work_permit_eligibility", item.work_permit_eligibility.value if item.work_permit_eligibility else None),
                ("requires_employer_sponsorship", item.requires_employer_sponsorship),
                ("employer_sponsorship_available", item.employer_sponsorship_available),
            ):
                add(
                    f"immigration:{item.market.value}:{field_name}",
                    "immigration",
                    value,
                    item.verification_status,
                    item.evidence,
                    item.created_at,
                    item.updated_at,
                )

        for field_name, value in (
            ("target_titles", ", ".join(profile.preferences.target_titles)),
            ("preferred_countries", ", ".join(item.value for item in profile.preferences.preferred_countries)),
            ("salary_expectations", ", ".join(
                f"{item.market.value}:{item.currency}:{item.amount:g}/{item.period}"
                for item in profile.preferences.salary_expectations
            )),
        ):
            add(
                f"preferences:{field_name}",
                "preference",
                value,
                VerificationStatus.UNVERIFIED,
                None,
                profile.created_at,
                profile.updated_at,
            )

        # Email validation.
        email_fact = next((fact for fact in facts if fact.fact_id == "identity:email"), None)
        if email_fact is None or not email_fact.value:
            issues.append(CandidateValidationIssue("missing_email", "Candidate email is missing.", ("identity:email",)))
        elif not EMAIL_RE.match(email_fact.value):
            issues.append(CandidateValidationIssue("invalid_email", f"Invalid email address: {email_fact.value}", ("identity:email",)))

        # Date and interval validation.
        employment_intervals: list[tuple[EmploymentRecord, date, date, str, str]] = []
        for item in profile.employment:
            start = parse_fact_date(item.start_date)
            end = parse_fact_date(item.end_date)
            start_id = f"employment:{item.id}:start_date"
            end_id = f"employment:{item.id}:end_date"
            if item.start_date and start is None:
                issues.append(CandidateValidationIssue("invalid_date", f"Invalid employment start date: {item.start_date}", (start_id,)))
            if item.end_date and end is None:
                issues.append(CandidateValidationIssue("invalid_date", f"Invalid employment end date: {item.end_date}", (end_id,)))
            if start and end and not end.present:
                start_bound, _ = _date_bounds(start)
                _, end_bound = _date_bounds(end)
                if end_bound < start_bound:
                    issues.append(CandidateValidationIssue("date_order", f"Employment end precedes start for {item.employer}.", (start_id, end_id)))
            if start:
                start_bound, _ = _date_bounds(start)
                end_bound = date.max if (end is None or end.present) else _date_bounds(end)[1]
                employment_intervals.append((item, start_bound, end_bound, start_id, end_id))
            if item.is_current and item.end_date and item.end_date.lower() not in {"present", "current", "now", "today"}:
                issues.append(CandidateValidationIssue("current_with_end", f"Current employment {item.employer} has an end date.", (end_id,)))

        for left, right in ((employment_intervals[i], employment_intervals[j]) for i in range(len(employment_intervals)) for j in range(i + 1, len(employment_intervals))):
            a, a_start, a_end, a_start_id, a_end_id = left
            b, b_start, b_end, b_start_id, b_end_id = right
            if a_start <= b_end and b_start <= a_end:
                if not (a.allows_concurrent or b.allows_concurrent):
                    issues.append(CandidateValidationIssue(
                        "overlapping_employment",
                        f"Employment periods overlap: {a.employer} and {b.employer}. Mark legitimate concurrent roles explicitly.",
                        (a_start_id, a_end_id, b_start_id, b_end_id),
                    ))

        for collection, label in ((profile.education, "education"), (profile.research, "research")):
            for item in collection:
                start = parse_fact_date(item.start_date)
                end = parse_fact_date(item.end_date)
                start_id = f"{label}:{item.id}:start_date"
                end_id = f"{label}:{item.id}:end_date"
                if item.start_date and start is None:
                    issues.append(CandidateValidationIssue("invalid_date", f"Invalid {label} start date: {item.start_date}", (start_id,)))
                if item.end_date and end is None:
                    issues.append(CandidateValidationIssue("invalid_date", f"Invalid {label} end date: {item.end_date}", (end_id,)))
                if start and end and not end.present:
                    start_bound, _ = _date_bounds(start)
                    _, end_bound = _date_bounds(end)
                    if end_bound < start_bound:
                        issues.append(CandidateValidationIssue("date_order", f"{label.title()} end precedes start for {getattr(item, 'institution', '')}.", (start_id, end_id)))

        # Duplicate record IDs and duplicate/conflicting facts.
        conflict_ids: set[str] = set()
        duplicate_ids: set[str] = set()
        seen_ids: set[str] = set()
        for collection in (profile.education, profile.employment, profile.achievements, profile.skills, profile.research):
            for item in collection:
                if item.id in seen_ids:
                    duplicate_ids.add(item.id)
                seen_ids.add(item.id)

        for item in profile.skills:
            same = [other for other in profile.skills if other.id != item.id and other.name.strip().lower() == item.name.strip().lower()]
            if same:
                conflict_ids.add(f"skill:{item.id}:name")
                conflict_ids.update(f"skill:{other.id}:name" for other in same)
        for item in profile.employment:
            same = [
                other for other in profile.employment
                if other.id != item.id
                and other.employer.strip().lower() == item.employer.strip().lower()
                and other.title.strip().lower() == item.title.strip().lower()
                and (other.start_date or "") == (item.start_date or "")
            ]
            if same:
                conflict_ids.update({
                    f"employment:{item.id}:employer", f"employment:{item.id}:title", f"employment:{item.id}:start_date",
                })
                for other in same:
                    conflict_ids.update({
                        f"employment:{other.id}:employer", f"employment:{other.id}:title", f"employment:{other.id}:start_date",
                    })
        for item in profile.achievements:
            same = [other for other in profile.achievements if other.id != item.id and other.title.strip().lower() == item.title.strip().lower()]
            if same:
                conflict_ids.update(f"achievement:{item.id}:title" for _ in [0])
                conflict_ids.update(f"achievement:{other.id}:title" for other in same)

        for duplicate_id in duplicate_ids:
            issues.append(CandidateValidationIssue(
                "duplicate_fact_id",
                f"Duplicate candidate record identifier: {duplicate_id}",
                tuple(fact.fact_id for fact in facts if f":{duplicate_id}:" in fact.fact_id),
            ))
            conflict_ids.update(fact.fact_id for fact in facts if f":{duplicate_id}:" in fact.fact_id)
        if conflict_ids:
            issues.append(CandidateValidationIssue(
                "conflicting_facts",
                "Candidate facts conflict or duplicate one another; human review required.",
                tuple(sorted(conflict_ids)),
            ))

        # Apply conflict states and build report sets.
        final_facts: list[CandidateFact] = []
        for fact in facts:
            if fact.fact_id in conflict_ids:
                fact = replace(fact, verification_state=FactVerificationState.CONFLICTED)
            final_facts.append(fact)
        unknown_ids = tuple(fact.fact_id for fact in final_facts if fact.verification_state is FactVerificationState.UNKNOWN)
        unverified_ids = tuple(fact.fact_id for fact in final_facts if fact.verification_state is FactVerificationState.USER_PROVIDED_UNVERIFIED)
        conflicted_ids = tuple(sorted({fact.fact_id for fact in final_facts if fact.verification_state is FactVerificationState.CONFLICTED}))
        duplicate_evidence = tuple(sorted({
            fact.fact_id
            for fact in final_facts
            if len(fact.evidence_ids) != len(set(fact.evidence_ids))
        }))
        errors = [issue for issue in issues if issue.severity == "error"]
        return CandidateValidationReport(
            profile_version=profile.version,
            validator_version=self.validator_version,
            facts=tuple(final_facts),
            issues=tuple(issues),
            passed=not errors,
            conflicted_fact_ids=conflicted_ids,
            unknown_fact_ids=unknown_ids,
            unverified_fact_ids=unverified_ids,
            duplicate_evidence_ids=duplicate_evidence,
            generated_at=utc_now(),
        )
