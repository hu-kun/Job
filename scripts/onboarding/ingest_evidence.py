#!/usr/bin/env python3
"""Ingest one supporting artifact without linking or verifying it."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from job_agent.candidate import CandidateProvenanceError, EvidenceIntegrityError
from job_agent.database import CandidateRepository

from _common import (
    OnboardingError,
    load_context,
    open_evidence,
    require_migration_012,
    safe_metadata,
)


SUPPORTED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".md"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Ingest one evidence artifact for a candidate")
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--source-label", default=None)
    return parser


def run(args: argparse.Namespace) -> int:
    source = args.file.expanduser()
    if not source.is_file():
        raise OnboardingError("Evidence file does not exist or is not a regular file.")
    if source.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise OnboardingError("Unsupported evidence file type.")
    if source.is_symlink():
        raise OnboardingError("Symlink evidence files are not accepted.")

    context = load_context()
    require_migration_012(context.db)
    candidate = CandidateRepository(context.db).get(args.candidate_id)
    if candidate is None:
        raise OnboardingError("Candidate does not exist.")
    evidence_service = open_evidence(context)
    record = evidence_service.ingest_file(
        args.candidate_id, source, source_label=args.source_label
    )
    if record.deleted_at is not None:
        raise OnboardingError("Evidence is marked deleted; it will not be used.")
    if not evidence_service.verify_evidence(args.candidate_id, record.id):
        raise OnboardingError("Evidence failed integrity verification after ingestion.")

    metadata = safe_metadata(record)
    print(f"candidate_id: {args.candidate_id}")
    print(f"evidence_id: {metadata['id']}")
    print(f"evidence_type: {metadata['evidence_type']}")
    print(f"source_label: {metadata['source_label']}")
    print(f"mime_type: {metadata['mime_type']}")
    print(f"size_bytes: {metadata['size_bytes']}")
    print(f"content_hash: {metadata['content_hash']}")
    print("integrity_valid: true")
    print("links_created: 0")
    print("claims_verified: 0")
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
