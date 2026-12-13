"""Deterministic, country-specific immigration assessment.

This engine never asks an LLM for a legal conclusion. It compares recorded
candidate facts with placeholder market rules and returns unknown/review
instead of guessing. The rules are configuration, not code.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from ..models import (
    ImmigrationAssessment,
    ImmigrationProfile,
    Market,
    WorkAuthorizationStatus,
    WorkPermitEligibility,
)


@dataclass(frozen=True)
class ImmigrationRules:
    version: str
    employer_sponsorship_supported: bool | None
    work_permit_eligibility: WorkPermitEligibility
    human_review_required: bool
    notes: str


class ImmigrationEngine:
    def assess(
        self,
        profile: ImmigrationProfile | None,
        market: Market,
        rules: ImmigrationRules,
        employer_sponsors_visa: bool | None = None,
        now: datetime | None = None,
    ) -> ImmigrationAssessment:
        now = now or datetime.now(timezone.utc)
        reasons: list[str] = []

        if profile is None:
            return ImmigrationAssessment(
                market=market,
                work_authorized=None,
                requires_sponsorship=None,
                eligible=None,
                review_required=True,
                reasons=("No immigration profile exists for this market; human review required.",),
            )
        if profile.market is not market:
            return ImmigrationAssessment(
                market=market,
                work_authorized=None,
                requires_sponsorship=None,
                eligible=None,
                review_required=True,
                reasons=(f"Immigration profile is for {profile.market.value}, not {market.value}.",),
            )

        status = profile.work_authorization_status
        if status is None or status is WorkAuthorizationStatus.UNKNOWN:
            return ImmigrationAssessment(
                market=market,
                work_authorized=None,
                requires_sponsorship=None,
                eligible=None,
                review_required=True,
                reasons=("Work authorization status is unknown; human review required.",),
            )

        if profile.existing_work_permit_expiry:
            try:
                expiry = datetime.fromisoformat(profile.existing_work_permit_expiry.replace("Z", "+00:00"))
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
                if expiry < now:
                    return ImmigrationAssessment(
                        market=market,
                        work_authorized=False,
                        requires_sponsorship=profile.requires_employer_sponsorship,
                        eligible=False,
                        review_required=True,
                        reasons=(
                            f"Existing work permit expired on {profile.existing_work_permit_expiry}; review required.",
                        ),
                    )
            except ValueError:
                reasons.append("Existing work-permit expiry is unreadable; review required.")

        requires_sponsorship = profile.requires_employer_sponsorship
        if requires_sponsorship is None:
            if status in {
                WorkAuthorizationStatus.CITIZEN,
                WorkAuthorizationStatus.PERMANENT_RESIDENT,
            }:
                requires_sponsorship = False
            elif status in {
                WorkAuthorizationStatus.REQUIRES_SPONSORSHIP,
                WorkAuthorizationStatus.NOT_AUTHORIZED,
            }:
                requires_sponsorship = True
            else:
                # Temporary authorization without a sponsorship flag is
                # ambiguous: do not assume it is transferable.
                return ImmigrationAssessment(
                    market=market,
                    work_authorized=True,
                    requires_sponsorship=None,
                    eligible=None,
                    review_required=True,
                    reasons=(
                        "Temporary work authorization is recorded, but employer sponsorship/transfer is unknown.",
                    ),
                )

        work_authorized = status in {
            WorkAuthorizationStatus.CITIZEN,
            WorkAuthorizationStatus.PERMANENT_RESIDENT,
            WorkAuthorizationStatus.TEMPORARY_WORK_AUTHORIZED,
        }

        if status is WorkAuthorizationStatus.NOT_AUTHORIZED:
            if profile.work_permit_eligibility in {None, WorkPermitEligibility.UNKNOWN}:
                return ImmigrationAssessment(
                    market=market,
                    work_authorized=False,
                    requires_sponsorship=True,
                    eligible=None,
                    review_required=True,
                    reasons=("Not currently authorized; work-permit eligibility is unknown.",),
                )
            if profile.work_permit_eligibility is WorkPermitEligibility.NOT_ELIGIBLE:
                return ImmigrationAssessment(
                    market=market,
                    work_authorized=False,
                    requires_sponsorship=True,
                    eligible=False,
                    review_required=False,
                    reasons=("Recorded as not eligible for a work permit in this market.",),
                )

        if not requires_sponsorship:
            if not work_authorized:
                return ImmigrationAssessment(
                    market=market,
                    work_authorized=False,
                    requires_sponsorship=False,
                    eligible=False,
                    review_required=False,
                    reasons=("No authorization is recorded and sponsorship is not required.",),
                )
            return ImmigrationAssessment(
                market=market,
                work_authorized=True,
                requires_sponsorship=False,
                eligible=True,
                review_required=bool(reasons),
                reasons=tuple(reasons) or ("Recorded as authorized without employer sponsorship.",),
            )

        # Sponsorship is required.
        availability = employer_sponsors_visa
        if availability is None:
            availability = profile.employer_sponsorship_available
        if availability is None:
            availability = rules.employer_sponsorship_supported

        if availability is False:
            return ImmigrationAssessment(
                market=market,
                work_authorized=work_authorized,
                requires_sponsorship=True,
                eligible=False,
                review_required=False,
                reasons=("Sponsorship is required, but employer/market sponsorship availability is false.",),
            )
        if availability is None:
            return ImmigrationAssessment(
                market=market,
                work_authorized=work_authorized,
                requires_sponsorship=True,
                eligible=None,
                review_required=True,
                reasons=("Sponsorship is required, but employer sponsorship availability is unknown.",),
            )

        permit = profile.work_permit_eligibility
        if permit in {None, WorkPermitEligibility.UNKNOWN}:
            return ImmigrationAssessment(
                market=market,
                work_authorized=work_authorized,
                requires_sponsorship=True,
                eligible=None,
                review_required=True,
                reasons=(
                    *reasons,
                    "Sponsorship is available, but work-permit eligibility is unknown; human review required.",
                ),
            )
        if permit is WorkPermitEligibility.NOT_ELIGIBLE:
            return ImmigrationAssessment(
                market=market,
                work_authorized=work_authorized,
                requires_sponsorship=True,
                eligible=False,
                review_required=False,
                reasons=("Recorded as not eligible for a work permit in this market.",),
            )

        if rules.human_review_required and rules.work_permit_eligibility is WorkPermitEligibility.UNKNOWN:
            return ImmigrationAssessment(
                market=market,
                work_authorized=work_authorized,
                requires_sponsorship=True,
                eligible=None,
                review_required=True,
                reasons=(
                    *reasons,
                    f"Market rules {rules.version} are placeholders; legal review is required.",
                ),
            )

        return ImmigrationAssessment(
            market=market,
            work_authorized=work_authorized,
            requires_sponsorship=True,
            eligible=True,
            review_required=bool(reasons),
            reasons=tuple(reasons) or (
                "Recorded work-permit eligibility and employer sponsorship are sufficient under the placeholder rules.",
            ),
        )
