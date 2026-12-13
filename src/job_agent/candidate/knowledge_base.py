"""Candidate knowledge base and completeness checks.

The knowledge base is the only source of candidate facts. AI components may
select and rephrase verified achievements, but they may not add facts.
"""

from __future__ import annotations

from ..models import (
    AnswerCategory,
    CandidateProfile,
    CompletenessReport,
    Market,
    VerificationStatus,
    VerifiedAnswer,
)


class CandidateKnowledgeBase:
    def __init__(self, profile: CandidateProfile):
        self.profile = profile

    def validate_facts(self):
        from .validation import CandidateKnowledgeBaseValidator

        return CandidateKnowledgeBaseValidator().validate(self.profile)

    def completeness_for_market(self, market: Market) -> CompletenessReport:
        profile = self.profile
        missing: list[str] = []
        unverified: list[str] = []

        for field_name in ("full_name", "email"):
            if not getattr(profile.identity, field_name):
                missing.append(f"identity.{field_name}")
        if not profile.identity.current_country:
            missing.append("identity.current_country")
        if not profile.identity.current_city:
            missing.append("identity.current_city")
        if not profile.education:
            missing.append("education")
        if not profile.employment:
            missing.append("employment_history")
        if not profile.achievements:
            missing.append("achievements")
        if not profile.skills:
            missing.append("skills")
        if not profile.preferences.target_titles:
            missing.append("career_preferences.target_titles")
        if not profile.preferences.preferred_countries:
            missing.append("career_preferences.preferred_countries")
        if not profile.preferences.salary_expectations:
            missing.append("career_preferences.salary_expectations")

        if profile.immigration_for(market) is None:
            missing.append(f"immigration_profiles.{market.value}")
        if profile.salary_expectation_for(market) is None:
            missing.append(f"salary_expectation.{market.value}")

        for item in profile.education:
            if item.verification_status is not VerificationStatus.VERIFIED:
                unverified.append(f"education:{item.id}")
        for item in profile.employment:
            if item.verification_status is not VerificationStatus.VERIFIED:
                unverified.append(f"employment:{item.id}")
        for item in profile.achievements:
            if item.verification_status is not VerificationStatus.VERIFIED:
                unverified.append(f"achievement:{item.id}")
        for item in profile.skills:
            if item.verification_status is not VerificationStatus.VERIFIED:
                unverified.append(f"skill:{item.id}")

        immigration = profile.immigration_for(market)
        if immigration is not None and immigration.verification_status is not VerificationStatus.VERIFIED:
            unverified.append(f"immigration:{market.value}")
        salary = profile.salary_expectation_for(market)
        if salary is not None and not salary.verified:
            unverified.append(f"salary:{market.value}")

        return CompletenessReport(
            complete=not missing,
            missing=tuple(missing),
            unverified=tuple(unverified),
        )

    def verified_answers(self, category: AnswerCategory | None = None) -> tuple[VerifiedAnswer, ...]:
        answers = [
            answer
            for answer in self.profile.verified_answers
            if answer.verified and not answer.review_required and answer.answer_text
        ]
        if category is not None:
            answers = [answer for answer in answers if answer.category is category]
        return tuple(answers)

    def answer_for(self, question_key: str) -> VerifiedAnswer | None:
        for answer in self.profile.verified_answers:
            if answer.question_key == question_key and answer.verified and not answer.review_required:
                return answer
        return None

    def all_required_answers_verified(self, required_question_keys: tuple[str, ...]) -> bool:
        return all(self.answer_for(key) is not None for key in required_question_keys)

    def salary_for(self, market: Market):
        return self.profile.salary_expectation_for(market)
