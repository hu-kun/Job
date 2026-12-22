#!/usr/bin/env python3
"""Validate a candidate profile JSON file without importing it."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from job_agent.candidate import CandidateKnowledgeBase, CandidateKnowledgeBaseValidator, FactVerificationState
from job_agent.models import Market, VerificationStatus

from _common import (
    DEFAULT_CANDIDATE_ID,
    OnboardingError,
    candidate_counts,
    issue_text,
    load_profile,
    redact_text,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate a candidate profile without writing to SQLite")
    parser.add_argument("--profile", required=True, type=Path, help="Candidate JSON path")
    parser.add_argument("--market", choices=[item.value for item in Market], default=None)
    parser.add_argument(
        "--allow-other-id", action="store_true",
        help="Allow a candidate ID other than cand_real_001",
    )
    return parser


def run(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    if profile.id != DEFAULT_CANDIDATE_ID and not args.allow_other_id:
        raise OnboardingError(
            f"Candidate ID is not {DEFAULT_CANDIDATE_ID}; pass --allow-other-id "
            "if this is intentional."
        )
    if not profile.identity.full_name.strip() or not profile.identity.email.strip():
        raise OnboardingError("Required identity fields are missing: full_name and email.")

    report = CandidateKnowledgeBaseValidator().validate(profile)
    counts = candidate_counts(profile)
    print(f"candidate_id: {profile.id}")
    print(f"profile_version: {profile.version}")
    print(f"validation_passed: {str(report.passed).lower()}")
    print("record_counts: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
    print(
        "json_declared_verified_facts: "
        f"{len(report.facts_in_state(FactVerificationState.VERIFIED))} "
        "(not database verification; import downgrades these)"
    )
    print(
        "fact_states: "
        f"user_provided_unverified={len(report.facts_in_state(FactVerificationState.USER_PROVIDED_UNVERIFIED))}, "
        f"unknown={len(report.facts_in_state(FactVerificationState.UNKNOWN))}, "
        f"conflicted={len(report.facts_in_state(FactVerificationState.CONFLICTED))}"
    )

    input_verified = sum(
        1 for items in (profile.education, profile.employment, profile.achievements, profile.skills, profile.research)
        for item in items if item.verification_status is VerificationStatus.VERIFIED
    )
    input_verified += sum(1 for item in profile.verified_answers if item.verified)
    input_verified += sum(1 for item in profile.preferences.salary_expectations if item.verified)
    if input_verified:
        print(
            f"input_verified_claims: {input_verified} "
            "(import will downgrade these to unverified; they are not field-level evidence)"
        )

    if report.issues:
        print("validation_issues:")
        for line in issue_text(report, profile):
            print(f"- {line}")
    else:
        print("validation_issues: none")

    if args.market:
        market = Market(args.market)
        completeness = CandidateKnowledgeBase(profile).completeness_for_market(market)
        print(f"market_completeness[{market.value}]: complete={str(completeness.complete).lower()}")
        if completeness.missing:
            print("missing: " + ", ".join(completeness.missing))
        if completeness.unverified:
            print("unverified: " + ", ".join(completeness.unverified))

    return 0 if report.passed else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except OnboardingError as exc:
        print(f"error: {redact_text(str(exc), None)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
