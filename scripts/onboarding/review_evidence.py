#!/usr/bin/env python3
"""Explicitly link and review one artifact for one candidate field."""

from __future__ import annotations

import argparse
import sys

from job_agent.candidate import CandidateProvenanceError, EvidenceIntegrityError
from job_agent.candidate.provenance import _FIELD_TYPES, _normalize_field_key
from job_agent.database import CandidateRepository

from _common import (
    OnboardingError,
    find_record,
    load_context,
    open_evidence,
    require_migration_012,
)


RECORD_TYPES = tuple(sorted(_FIELD_TYPES))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Review evidence for one specific candidate field")
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--record-type", required=True, choices=RECORD_TYPES)
    parser.add_argument("--record-id", required=True)
    parser.add_argument("--field", required=True)
    parser.add_argument("--evidence-id", required=True)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--confirm-review", action="store_true")
    return parser


def run(args: argparse.Namespace) -> int:
    if not args.actor.strip() or not args.reason.strip():
        raise OnboardingError("Both --actor and --reason must be non-empty.")
    if args.field not in _FIELD_TYPES[args.record_type]:
        raise OnboardingError("Unsupported field for this record type.")

    context = load_context()
    require_migration_012(context.db)
    candidate = CandidateRepository(context.db).get(args.candidate_id)
    if candidate is None:
        raise OnboardingError("Candidate does not exist.")
    record = find_record(candidate, args.record_type, args.record_id)
    if record is None:
        raise OnboardingError("Target record does not exist for this candidate.")

    evidence_service = open_evidence(context)
    evidence = evidence_service.repo.get_evidence(args.candidate_id, args.evidence_id)
    if evidence is None:
        raise OnboardingError("Evidence does not belong to this candidate.")
    if evidence.deleted_at is not None:
        raise OnboardingError("Evidence is deleted and cannot be reviewed.")
    if evidence.evidence_type != "stored_artifact":
        raise OnboardingError("Only stored artifacts can be reviewed.")
    if not evidence_service.verify_evidence(args.candidate_id, args.evidence_id):
        raise OnboardingError("Evidence failed integrity verification.")
    if args.field not in _FIELD_TYPES[args.record_type]:
        raise OnboardingError("Unsupported field for this record type.")

    links = evidence_service.repo.list_links_for_record(
        args.candidate_id, args.record_type, args.record_id
    )
    matching = [
        link for link in links
        if link.evidence_id == args.evidence_id
        and _normalize_field_key(args.record_type, link.fact_key) == args.field
    ]
    reviewed = [link for link in matching if link.reviewed_at and link.reviewed_by]
    if reviewed:
        valid = evidence_service.valid_field_evidence_ids(
            args.candidate_id, args.record_type, args.record_id, args.field
        )
        if args.evidence_id in valid:
            print("review_status: already_reviewed")
            print("valid_evidence_ids: " + ",".join(valid))
            return 0
        raise OnboardingError(
            "A reviewed link exists but its artifact is no longer valid. "
            "Use unlink_evidence() explicitly before relinking; no duplicate was created."
        )

    print(f"candidate_id: {args.candidate_id}")
    print(f"record_type: {args.record_type}")
    print(f"record_id: {args.record_id}")
    print(f"field: {args.field}")
    print(f"evidence_id: {evidence.id}")
    print(f"source_label: {evidence.source_label}")
    print(f"integrity_valid: true")
    print(f"review_status: {'confirmed' if args.confirm_review else 'confirmation_required'}")
    if not args.confirm_review:
        raise OnboardingError(
            "Review requires explicit human confirmation. Re-run with --confirm-review "
            "after inspecting the artifact and confirming it supports this specific field."
        )

    link = matching[0] if matching else evidence_service.link_evidence(
        args.candidate_id, args.evidence_id, args.record_type, args.record_id,
        fact_key=args.field,
    )
    try:
        evidence_service.verify_field(
            args.candidate_id, args.record_type, args.record_id, args.field,
            args.evidence_id, actor=args.actor.strip(), reason=args.reason.strip(),
        )
    except (CandidateProvenanceError, EvidenceIntegrityError):
        print("review_status: failed_after_link", file=sys.stderr)
        print("The link may exist unreviewed; inspect it before retrying.", file=sys.stderr)
        return 1

    valid = evidence_service.valid_field_evidence_ids(
        args.candidate_id, args.record_type, args.record_id, args.field
    )
    if args.evidence_id not in valid:
        print("review_status: failed_validation", file=sys.stderr)
        return 1
    print("review_status: verified")
    print("valid_evidence_ids: " + ",".join(valid))
    print(f"link_id: {link.id}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except OnboardingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (CandidateProvenanceError, EvidenceIntegrityError) as exc:
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
