#!/usr/bin/env python3
"""Generate the project-local real candidate profile from the private source.

The real candidate source is intentionally kept under the ignored
data/private/ tree. This tracked script contains no candidate identity or
professional-history values. It validates the private source and writes the
canonical profile only after validating both the schema and the Git ignore rule.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from job_agent.candidate import CandidateKnowledgeBaseValidator
from job_agent.fixtures import candidate_from_dict, candidate_to_dict
from job_agent.models import VerificationStatus

from _common import OnboardingError, project_root, redact_text


CANDIDATE_ID = "cand_real_001"
DEFAULT_RELATIVE_SOURCE = Path("data/private/candidate/real_candidate_source.json")
DEFAULT_RELATIVE_OUTPUT = Path("data/private/candidate/real_candidate.json")
PRIVATE_ROOT = Path("data/private")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate the real candidate profile inside data/private/"
    )
    parser.add_argument("--output", default=None, help="Override the default private output path")
    parser.add_argument("--force", action="store_true", help="Permit overwriting an existing profile")
    parser.add_argument("--validate", action="store_true", help="Print validation details")
    return parser


def _source_path(root: Path) -> Path:
    source = (root / DEFAULT_RELATIVE_SOURCE).resolve()
    if not source.is_file():
        raise OnboardingError(
            "Private candidate source is missing. Create "
            "data/private/candidate/real_candidate_source.json from the reviewed "
            "master resume and confirmed preferences before generating."
        )
    return source


def _output_path(args, root: Path) -> Path:
    configured = Path(args.output) if args.output else DEFAULT_RELATIVE_OUTPUT
    output = configured if configured.is_absolute() else root / configured
    output = output.expanduser().resolve()
    private_root = (root / PRIVATE_ROOT).resolve()
    try:
        output.relative_to(private_root)
    except ValueError:
        raise OnboardingError(
            "The output path must be inside the project's data/private directory."
        ) from None
    if output.suffix.lower() != ".json":
        raise OnboardingError("Output must be a JSON file inside data/private.")
    return output


def _load_source(source: Path):
    try:
        with source.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("candidate source must be an object")
        profile = candidate_from_dict(data)
    except (OSError, KeyError, TypeError, ValueError):
        raise OnboardingError("Private candidate source is not valid candidate JSON.") from None
    if profile.id != CANDIDATE_ID:
        raise OnboardingError(f"Private candidate source must use id {CANDIDATE_ID}.")
    if profile.version != 1:
        raise OnboardingError("Private candidate source must use profile version 1.")
    return _downgrade_verification(profile)


def _downgrade_verification(profile):
    """The source may contain assertions; generated profile starts unverified."""
    def record(item):
        return replace(item, verification_status=VerificationStatus.UNVERIFIED)

    return replace(
        profile,
        education=tuple(record(item) for item in profile.education),
        employment=tuple(record(item) for item in profile.employment),
        achievements=tuple(record(item) for item in profile.achievements),
        skills=tuple(record(item) for item in profile.skills),
        research=tuple(record(item) for item in profile.research),
        immigration_profiles=tuple(record(item) for item in profile.immigration_profiles),
        preferences=replace(
            profile.preferences,
            salary_expectations=tuple(
                replace(item, verified=False)
                for item in profile.preferences.salary_expectations
            ),
        ),
        verified_answers=tuple(
            replace(item, verified=False, review_required=True)
            for item in profile.verified_answers
        ),
    )


def profile_dict(profile) -> dict:
    data = candidate_to_dict(profile)
    data["career_preferences"] = data.pop("preferences")
    return data


def _git_ignored(root: Path, output: Path) -> bool:
    git = shutil.which("git")
    if not git:
        raise OnboardingError("git is unavailable; refusing to write unverified private data.")
    try:
        relative = output.relative_to(root)
    except ValueError:
        raise OnboardingError("Output path is outside the project root.") from None
    result = subprocess.run(
        [git, "-C", str(root), "check-ignore", "-q", "--", str(relative)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def _ensure_private_dirs(root: Path, output: Path) -> None:
    private_root = (root / PRIVATE_ROOT).resolve()
    required = (
        private_root,
        private_root / "candidate",
        private_root / "evidence",
        private_root / "resumes",
        private_root / "cover_letters",
        private_root / "application_packages",
        output.parent,
    )
    for directory in dict.fromkeys(required):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "posix":
            try:
                os.chmod(directory, 0o700)
            except OSError:
                pass


def _validate(profile) -> None:
    if not profile.identity.full_name.strip() or not profile.identity.email.strip():
        raise OnboardingError("Generated profile is missing required identity fields.")
    report = CandidateKnowledgeBaseValidator().validate(profile)
    if not report.passed:
        codes = ", ".join(issue.code for issue in report.issues)
        raise OnboardingError(f"Generated profile failed validation: {codes}")
    if not profile.preferences.target_titles:
        raise OnboardingError("Generated profile has no target titles.")


def _write_atomic(output: Path, data: dict) -> None:
    serialized = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=".real_candidate.", dir=str(output.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            os.chmod(temp_name, 0o600)
        os.replace(temp_name, output)
        if os.name == "posix":
            os.chmod(output, 0o600)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def run(args: argparse.Namespace) -> int:
    root = project_root()
    if not (root / "config" / "settings.yaml").is_file():
        raise OnboardingError("Project root could not be resolved reliably.")
    source = _source_path(root)
    output = _output_path(args, root)
    if output.is_symlink():
        raise OnboardingError("Refusing to write through a symlink.")
    if output.exists() and not args.force:
        raise OnboardingError(
            "Output profile already exists; pass --force only when explicitly intended."
        )

    profile = _load_source(source)
    data = profile_dict(profile)
    _validate(profile)

    if not _git_ignored(root, output):
        raise OnboardingError(
            "Git does not report the output path as ignored. Refusing to write real "
            "candidate data. Add the exact `.gitignore` rule `/data/private/` first."
        )

    _ensure_private_dirs(root, output)
    _write_atomic(output, data)
    print(f"output_path: {output}")
    print(f"candidate_id: {profile.id}")
    print(f"candidate_version: {profile.version}")
    print("validation: passed")
    print("database_modified: false")
    if args.validate:
        print("validation_details: loader and CandidateKnowledgeBaseValidator passed")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except OnboardingError as exc:
        print(f"error: {redact_text(str(exc), None)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
