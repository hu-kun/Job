#!/usr/bin/env python3
"""Inspect candidate onboarding status without modifying data."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

from job_agent.candidate.provenance import _FIELD_TYPES
from job_agent.database import CandidateRepository
from job_agent.models import VerificationStatus

from _common import (
    OnboardingError,
    candidate_counts,
    load_context,
    open_evidence,
    require_migration_012,
    safe_metadata,
)


RECORD_TYPES = ("education", "employment", "achievement", "skill", "research", "immigration", "answer")
RECORD_ATTRS = {
    "education": "education",
    "employment": "employment",
    "achievement": "achievements",
    "skill": "skills",
    "research": "research",
    "immigration": "immigration_profiles",
    "answer": "verified_answers",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect candidate evidence and verification status")
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--json", action="store_true")
    return parser


def _versions(context, candidate_id: str) -> list[dict]:
    with context.db.connect() as conn:
        rows = conn.execute(
            """
            SELECT version, created_at, operation_id
            FROM candidate_profile_versions
            WHERE candidate_id = ?
            ORDER BY version
            """,
            (candidate_id,),
        ).fetchall()
    return [
        {
            "version": int(row["version"]),
            "created_at": row["created_at"],
            "operation_id": row["operation_id"],
        }
        for row in rows
    ]


def _record_list(candidate, record_type: str):
    return getattr(candidate, RECORD_ATTRS[record_type])


def _inspect(context, candidate_id: str) -> dict:
    candidates = CandidateRepository(context.db)
    candidate = candidates.get(candidate_id)
    if candidate is None:
        raise OnboardingError("Candidate does not exist.")
    evidence_service = open_evidence(context)
    evidence_records = evidence_service.repo.list_evidence(candidate_id)
    structured = evidence_service.has_structured_evidence(candidate_id)

    evidence_items = []
    for item in evidence_records:
        valid = (
            item.deleted_at is None
            and item.evidence_type == "stored_artifact"
            and evidence_service.verify_evidence(candidate_id, item.id)
        )
        evidence_items.append({
            **safe_metadata(item),
            "integrity_valid": valid,
            "status": "deleted" if item.deleted_at else ("valid" if valid else "invalid"),
        })

    links_by_record: dict[tuple[str, str], list] = defaultdict(list)
    links_output = []
    legacy_verified = []
    valid_field_counts: dict[str, int] = {}
    for record_type in RECORD_TYPES:
        for record in _record_list(candidate, record_type):
            links = evidence_service.repo.list_links_for_record(
                candidate_id, record_type, record.id
            )
            for link in links:
                links_by_record[(record_type, record.id)].append(link)
                field_name = link.fact_key or "<record>"
                valid_ids = ()
                if link.fact_key and link.fact_key in _FIELD_TYPES.get(record_type, set()):
                    valid_ids = evidence_service.valid_field_evidence_ids(
                        candidate_id, record_type, record.id, link.fact_key
                    )
                links_output.append({
                    "record_type": record_type,
                    "record_id": record.id,
                    "fact_key": field_name,
                    "evidence_id": link.evidence_id,
                    "reviewed": bool(link.reviewed_at and link.reviewed_by),
                    "reviewed_at": link.reviewed_at,
                    "valid_evidence_ids": list(valid_ids),
                })
                if valid_ids:
                    key = f"{record_type}:{record.id}:{link.fact_key}"
                    valid_field_counts[key] = len(valid_ids)
            if structured and getattr(record, "verification_status", None) is VerificationStatus.VERIFIED:
                reviewed_fields = [
                    link for link in links_by_record[(record_type, record.id)]
                    if link.reviewed_at and link.reviewed_by and link.fact_key
                ]
                if not reviewed_fields:
                    legacy_verified.append({
                        "record_type": record_type,
                        "record_id": record.id,
                    })

    latest_report = evidence_service.provenance.repo.latest_validation_report(candidate_id)
    report_summary = None
    if latest_report is not None:
        try:
            parsed = json.loads(latest_report.report_json)
        except (TypeError, ValueError):
            parsed = {}
        report_summary = {
            "passed": latest_report.passed,
            "candidate_version": latest_report.candidate_version,
            "validator_version": latest_report.validator_version,
            "created_at": latest_report.created_at,
            "invalidated_at": latest_report.invalidated_at,
            "issue_codes": [issue.get("code") for issue in parsed.get("issues", [])],
            "issue_count": len(parsed.get("issues", [])),
        }

    return {
        "candidate_id": candidate.id,
        "candidate_version": candidate.version,
        "record_counts": candidate_counts(candidate),
        "profile_versions": _versions(context, candidate_id),
        "has_structured_evidence": structured,
        "evidence_count": len(evidence_items),
        "evidence": evidence_items,
        "field_links": links_output,
        "valid_field_counts": valid_field_counts,
        "latest_validation_report": report_summary,
        "legacy_verified_without_field_links": legacy_verified,
        "legacy_record_level_only": not structured,
    }


def run(args: argparse.Namespace) -> int:
    context = load_context()
    if not Path(context.config.settings.paths.database_path).exists():
        raise OnboardingError("Database file does not exist.")
    require_migration_012(context.db)
    result = _inspect(context, args.candidate_id)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0

    print(f"candidate_id: {result['candidate_id']}")
    print(f"candidate_version: {result['candidate_version']}")
    print("record_counts: " + ", ".join(f"{key}={value}" for key, value in result["record_counts"].items()))
    print(f"profile_version_history: {len(result['profile_versions'])}")
    print(f"has_structured_evidence: {str(result['has_structured_evidence']).lower()}")
    print(f"evidence_count: {result['evidence_count']}")
    for item in result["evidence"]:
        print(
            f"- evidence_id={item['id']} type={item['evidence_type']} "
            f"status={item['status']} size={item['size_bytes']} "
            f"source_label={item['source_label']}"
        )
    print("field_links:")
    if not result["field_links"]:
        print("- none")
    for link in result["field_links"]:
        print(
            f"- {link['record_type']}:{link['record_id']}:{link['fact_key']} "
            f"evidence_id={link['evidence_id']} reviewed={str(link['reviewed']).lower()} "
            f"valid_evidence_ids={','.join(link['valid_evidence_ids']) or 'none'}"
        )
    report = result["latest_validation_report"]
    if report is None:
        print("latest_validation_report: none")
    else:
        print(
            f"latest_validation_report: passed={str(report['passed']).lower()} "
            f"candidate_version={report['candidate_version']} "
            f"validator_version={report['validator_version']} "
            f"issue_count={report['issue_count']}"
        )
    if result["legacy_record_level_only"]:
        print("legacy_record_level_only: true (record-level VERIFIED is not field-level verification)")
    if result["legacy_verified_without_field_links"]:
        print("legacy_verified_without_field_links:")
        for item in result["legacy_verified_without_field_links"]:
            print(f"- {item['record_type']}:{item['record_id']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except OnboardingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
