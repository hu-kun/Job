#!/usr/bin/env python3
"""Safely import one new real candidate profile."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from job_agent.candidate import CandidateKnowledgeBaseValidator, CandidateProvenanceError, CandidateProvenanceService
from job_agent.database import CandidateRepository
from job_agent.models import VerificationStatus

from _common import (
    OnboardingError,
    candidate_counts,
    ensure_private_parent,
    find_email_conflict,
    load_context,
    load_profile,
    redact_text,
    require_migration_012,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Import a new candidate profile into the configured SQLite database")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--dry-run", action="store_true")
    return parser


def _validate(profile) -> None:
    if not profile.identity.full_name.strip() or not profile.identity.email.strip():
        raise OnboardingError("Required identity fields are missing: full_name and email.")
    report = CandidateKnowledgeBaseValidator().validate(profile)
    if not report.passed:
        raise OnboardingError(
            "Candidate validation failed; fix the profile before importing. "
            + "; ".join(f"{issue.code}" for issue in report.issues)
        )


def run(args: argparse.Namespace) -> int:
    if not args.actor.strip() or not args.reason.strip():
        raise OnboardingError("Both --actor and --reason must be non-empty.")
    profile = load_profile(args.profile)
    if not profile.id.strip():
        raise OnboardingError("Candidate ID must be non-empty.")
    if profile.version < 1:
        raise OnboardingError("Candidate profile version must be at least 1.")
    _validate(profile)

    context = load_context()
    require_migration_012(context.db)
    candidates = CandidateRepository(context.db)

    if candidates.get(profile.id) is not None:
        raise OnboardingError(
            f"Candidate {profile.id} already exists. Refusing to overwrite it. "
            "Use inspect_candidate.py to inspect the existing profile."
        )
    service = CandidateProvenanceService(context.db)
    if service.repo.latest_profile_version(profile.id) is not None:
        raise OnboardingError(
            f"Candidate {profile.id} already has profile-version history. "
            "Refusing to overwrite it. Use inspect_candidate.py to inspect it."
        )
    conflict = find_email_conflict(context.db, profile.identity.email, exclude_id=profile.id)
    if conflict is not None:
        raise OnboardingError(
            f"The profile email conflicts with existing candidate {conflict}. "
            "Refusing to create a duplicate-email candidate."
        )

    counts = candidate_counts(profile)
    input_verified = sum(
        1 for items in (profile.education, profile.employment, profile.achievements, profile.skills, profile.research)
        for item in items if item.verification_status is VerificationStatus.VERIFIED
    )
    input_verified += sum(1 for item in profile.verified_answers if item.verified)
    input_verified += sum(1 for item in profile.preferences.salary_expectations if item.verified)
    if input_verified:
        print("warning: input contains VERIFIED claims; import will downgrade them to unverified")
    print(f"candidate_id: {profile.id}")
    print(f"profile_version: {profile.version}")
    print("checks: new_id=ok, no_profile_history=ok, email_unique=ok, validation=ok, migration_012=ok")
    print("record_counts: " + ", ".join(f"{key}={value}" for key, value in counts.items()))

    if args.dry_run:
        print("dry_run: no database writes performed")
        return 0

    ensure_private_parent(args.profile)
    service.import_json(args.profile, actor=args.actor.strip(), reason=args.reason.strip())

    imported = candidates.get(profile.id)
    if imported is None:
        raise OnboardingError("Import completed but the candidate could not be read back.")
    if imported.version != profile.version:
        raise OnboardingError("Imported candidate version does not match the input profile version.")

    all_unverified = all(
        item.verification_status is VerificationStatus.UNVERIFIED
        for items in (
            imported.education, imported.employment, imported.achievements,
            imported.skills, imported.research, imported.immigration_profiles,
        )
        for item in items
    )
    answers_unverified = all(not item.verified for item in imported.verified_answers)
    salaries_unverified = all(
        not item.verified for item in imported.preferences.salary_expectations
    )
    if not (all_unverified and answers_unverified and salaries_unverified):
        raise OnboardingError(
            "Imported verification states were not fully downgraded. "
            "Do not treat this import as verified."
        )

    latest = service.repo.latest_profile_version(profile.id)
    print("import_status: imported")
    print(f"imported_candidate_id: {imported.id}")
    print(f"imported_version: {imported.version}")
    print(f"profile_version_record: {latest.version if latest else 'missing'}")
    print("verification_states: downgraded_to_unverified")
    print("record_counts: " + ", ".join(f"{key}={value}" for key, value in candidate_counts(imported).items()))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except OnboardingError as exc:
        print(f"error: {redact_text(str(exc), None)}", file=sys.stderr)
        return 1
    except CandidateProvenanceError as exc:
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
