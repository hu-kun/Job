"""Classify form fields into auto-fill, market override, or human-required.

The important rule: OpenApply's `workAuthorizedUS` must never answer a
Singapore or Hong Kong authorization question. Those fields are market
overrides, and combined questions such as "authorized to work without
sponsorship" need the opposite answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re

from .candidate_profile import DEFAULT_CANDIDATE, CandidateProfile
from .market_policy import Market, MarketPolicy, policy_for


class FieldAction(str, Enum):
    AUTO = "auto"
    MARKET_OVERRIDE = "market_override"
    HUMAN_REQUIRED = "human_required"


@dataclass(frozen=True)
class FieldDecision:
    label: str
    category: str
    action: FieldAction
    value: str | None
    reason: str


def _norm(label: str) -> str:
    return re.sub(r"[^\w]+", " ", (label or "").lower(), flags=re.UNICODE).strip()


def _has(text: str, *needles: str) -> bool:
    return any(needle in text for needle in needles)


def classify_field(
    label: str,
    market: Market,
    candidate: CandidateProfile = DEFAULT_CANDIDATE,
) -> FieldDecision:
    policy: MarketPolicy = policy_for(market)
    text = _norm(label)

    def decision(action: FieldAction, category: str, value: str | None, reason: str) -> FieldDecision:
        return FieldDecision(label=label, category=category, action=action, value=value, reason=reason)

    # Nationality/citizenship/PR is never inferred from the US profile.
    if _has(
        text,
        "nationality",
        "citizen",
        "citizenship",
        "permanent resident",
        "pr status",
        "right of abode",
        "residency status",
    ):
        return decision(
            FieldAction.HUMAN_REQUIRED,
            "nationality_citizenship",
            None,
            "Nationality/citizenship/PR status is not stored in the profile; ask the user.",
        )

    work_authorization = _has(
        text,
        "authorized to work",
        "authorised to work",
        "legally authorized",
        "legally authorised",
        "right to work",
        "eligible to work",
        "entitled to work",
        "work authorization",
        "work authorisation",
        "permitted to work",
    )
    if work_authorization:
        # A status/type question is not a yes/no question.
        if _has(text, "status", "type of authorization", "type of authorisation", "what authorization", "what authorisation"):
            return decision(
                FieldAction.MARKET_OVERRIDE,
                "work_authorization_status",
                policy.visa_status_answer,
                "Market-specific work authorization status.",
            )
        without_sponsorship = _has(
            text,
            "without sponsorship",
            "without requiring sponsorship",
            "do not require sponsorship",
            "no sponsorship required",
            "without visa sponsorship",
            "without a sponsor",
        )
        if without_sponsorship:
            answer = policy.work_authorization_without_sponsorship_answer
            return decision(
                FieldAction.MARKET_OVERRIDE,
                "work_authorization_without_sponsorship",
                answer,
                f"{policy.country_name}: requires sponsorship, so 'authorized without sponsorship' is {answer}.",
            )
        answer = policy.work_authorization_answer
        return decision(
            FieldAction.MARKET_OVERRIDE,
            "work_authorization",
            answer,
            f"{policy.country_name}: {policy.visa_status_answer}",
        )

    # Sponsorship / work pass / employment visa questions.
    sponsorship = _has(
        text,
        "sponsor",
        "sponsorship",
        "work pass",
        "employment pass",
        "work permit",
        "employment visa",
        "visa support",
        "visa sponsorship",
        "require a visa",
        "need a visa",
    )
    if sponsorship:
        # "What pass type do you hold?" is a status question, not yes/no.
        if _has(
            text,
            "visa status",
            "immigration status",
            "pass type",
            "permit type",
            "current visa",
            "current pass",
            "type of pass",
            "type of visa",
            "type of employment pass",
            "type of work pass",
            "type of employment visa",
            "employment pass type",
            "work pass type",
            "which pass",
            "which visa",
            "what pass",
            "what visa",
        ):
            return decision(
                FieldAction.MARKET_OVERRIDE,
                "visa_status",
                policy.visa_status_answer,
                "Market-specific visa/pass status.",
            )
        return decision(
            FieldAction.MARKET_OVERRIDE,
            "sponsorship",
            policy.sponsorship_answer,
            f"{policy.country_name}: {policy.visa_status_answer}",
        )

    # Visa status without the word "sponsor".
    if _has(
        text,
        "visa status",
        "immigration status",
        "pass type",
        "permit type",
        "current visa",
        "current pass",
        "type of visa",
        "type of pass",
    ):
        return decision(
            FieldAction.MARKET_OVERRIDE,
            "visa_status",
            policy.visa_status_answer,
            "Market-specific visa/pass status.",
        )

    if _has(
        text,
        "salary expectation",
        "expected salary",
        "salary requirement",
        "compensation expectation",
        "expected compensation",
        "desired compensation",
        "desired salary",
        "salary range",
        "expected salary range",
        "remuneration expectation",
        "pay expectation",
        "expected pay",
    ):
        return decision(
            FieldAction.MARKET_OVERRIDE,
            "salary_expectation",
            policy.salary_answer,
            f"{policy.country_name} target: {policy.salary_answer} "
            f"({policy.currency} {policy.annual_target:,.0f}/year).",
        )

    if _has(
        text,
        "notice period",
        "when can you start",
        "earliest start",
        "available to start",
        "start date",
        "availability to start",
        "availability",
    ):
        if candidate.notice_period:
            return decision(
                FieldAction.MARKET_OVERRIDE,
                "notice_period",
                candidate.notice_period,
                "Candidate notice period.",
            )
        return decision(
            FieldAction.HUMAN_REQUIRED,
            "notice_period",
            None,
            "Notice period is not set; ask the user.",
        )

    if _has(text, "relocat", "relocation", "willing to move"):
        return decision(
            FieldAction.HUMAN_REQUIRED,
            "relocation",
            None,
            "Relocation preference is not set; ask the user.",
        )

    # A full street/mailing address is not stored; only a general location is.
    if _has(text, "home address", "mailing address", "street address", "postal address", "address"):
        return decision(
            FieldAction.HUMAN_REQUIRED,
            "address",
            None,
            "Full address is not stored; ask the user.",
        )

    # A yes/no question about being based in, residing in, or located in a
    # place is not the same as "where are you based?". Keep it human-required
    # rather than dropping a city/country into a Yes/No field.
    if re.match(r"^(are|do|does|will|did)\b", text) and _has(
        text,
        "currently based",
        "currently located",
        "currently residing",
        "currently live",
        "based in",
        "located in",
        "reside in",
        "live in",
        "relocate",
        "willing to work",
    ):
        return decision(
            FieldAction.HUMAN_REQUIRED,
            "location_yes_no",
            None,
            "Yes/No location or relocation question; ask the user.",
        )

    if _has(
        text,
        "current location",
        "where are you based",
        "where are you currently based",
        "currently based",
        "where are you currently located",
        "currently located",
        "where do you live",
    ):
        return decision(
            FieldAction.MARKET_OVERRIDE,
            "candidate_location",
            candidate.current_location,
            "Candidate current location.",
        )

    if _has(text, "country of residence", "current country"):
        return decision(
            FieldAction.MARKET_OVERRIDE,
            "candidate_country",
            candidate.current_country,
            "Candidate current country.",
        )

    if _has(text, "current city"):
        return decision(
            FieldAction.MARKET_OVERRIDE,
            "candidate_city",
            candidate.current_city,
            "Candidate current city.",
        )

    if _has(
        text,
        "gender",
        "race",
        "ethnicity",
        "veteran",
        "disability",
        "sexual orientation",
        "pronoun",
        "self identify",
        "demographic",
    ):
        return decision(
            FieldAction.HUMAN_REQUIRED,
            "eeo",
            None,
            "Demographic/EEO answers are human-required for these markets.",
        )

    return decision(
        FieldAction.AUTO,
        "other",
        None,
        "No market-specific rule; OpenApply's profile/pack mapping may handle it.",
    )


def market_answers(
    labels: list[str],
    market: Market,
    candidate: CandidateProfile = DEFAULT_CANDIDATE,
) -> dict[str, str]:
    """Return the answers an orchestrator should pass to `fill_application`.

    Only MARKET_OVERRIDE decisions are included. HUMAN_REQUIRED fields are left
    out so the orchestrator can block on them before filling.
    """
    answers: dict[str, str] = {}
    for label in labels:
        decision = classify_field(label, market, candidate)
        if decision.action is FieldAction.MARKET_OVERRIDE and decision.value is not None:
            answers[label] = decision.value
    return answers
