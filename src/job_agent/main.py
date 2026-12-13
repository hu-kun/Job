"""Command-line entry point for Milestone 1."""

from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys

from .candidate.knowledge_base import CandidateKnowledgeBase
from .config import ConfigError, config_summary, load_project_config
from .database import (
    CandidateRepository,
    Database,
    JobRepository,
    JobScoreRepository,
)
from .discovery import JobDeduplicator
from .eligibility import EligibilityContext, EligibilityEngine, ImmigrationRules
from .fixtures import load_candidate, load_job_scores, load_jobs
from .models import (
    ApplicationAnswerRecord,
    ApplicationRecord,
    ApplicationStatus,
    DocumentFormat,
    DocumentRecord,
    DocumentType,
    DocumentValidationStatus,
    Market,
    SubmissionContext,
    new_id,
)
from .policies import SubmissionPolicyEngine


def _project_root(value: str) -> Path:
    return Path(value).expanduser().resolve()


def _summary(config) -> dict:
    return config_summary(config)


def command_init_db(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    paths = config.settings.paths
    for directory in (
        paths.data_dir,
        paths.candidate_dir,
        paths.document_dir,
        paths.generated_dir,
        paths.log_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)
    (paths.data_dir / ".gitkeep").touch(exist_ok=True)
    (paths.document_dir / ".gitkeep").touch(exist_ok=True)
    (paths.generated_dir / ".gitkeep").touch(exist_ok=True)

    db = Database(paths.database_path)
    applied = db.initialize()
    print(f"database: {paths.database_path}")
    print(f"migrations applied: {applied}")
    print(f"tables: {len(db.table_names())}")
    return 0


def command_check_config(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    print(json.dumps(_summary(config), indent=2))
    return 0


def command_seed_synthetic(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    paths = config.settings.paths
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(paths.database_path)
    db.initialize()

    candidate = load_candidate(config.settings.fixtures.candidate)
    CandidateRepository(db).save(candidate)

    jobs = load_jobs(config.settings.fixtures.jobs)
    job_repo = JobRepository(db)
    canonical: dict[str, str] = {}
    stored = 0
    for job in jobs:
        stored_id = job_repo.upsert(job)
        canonical[job.id] = stored_id
        stored += 1

    scores = load_job_scores(config.settings.fixtures.job_scores)
    score_repo = JobScoreRepository(db)
    score_count = 0
    seen_scores: set[tuple[str, str, str]] = set()
    for score in scores:
        stored_id = canonical.get(score.job_id, score.job_id)
        mapped = replace(score, job_id=stored_id)
        key = (mapped.job_id, mapped.scoring_model, mapped.prompt_version)
        if key in seen_scores:
            continue
        seen_scores.add(key)
        score_repo.create(mapped)
        score_count += 1

    print(f"candidate: {candidate.id}")
    print(f"jobs loaded: {len(jobs)}; upsert calls: {stored}; stored jobs: {job_repo.count()}")
    print(f"job scores stored: {score_count}")
    print(f"database: {paths.database_path}")
    return 0


def _immigration_rules(config, market: Market) -> ImmigrationRules:
    market_config = config.markets.markets[market]
    rules = market_config.immigration_rules
    return ImmigrationRules(
        version=rules.version,
        employer_sponsorship_supported=rules.employer_sponsorship_supported,
        work_permit_eligibility=rules.work_permit_eligibility,
        human_review_required=rules.human_review_required,
        notes=rules.notes,
    )


def _demo_documents(job_id: str, candidate_id: str) -> tuple[DocumentRecord, ...]:
    return (
        DocumentRecord(
            id=new_id("doc"),
            application_id=None,
            job_id=job_id,
            candidate_id=candidate_id,
            document_type=DocumentType.RESUME,
            version=1,
            file_path="data/candidate/resumes/synthetic_master.md",
            file_format=DocumentFormat.MD,
            content_hash="synthetic-content-hash",
            validation_status=DocumentValidationStatus.PASSED,
            validation_report={"result": "synthetic pass"},
        ),
    )


def _demo_answers(application_id: str, candidate) -> tuple[ApplicationAnswerRecord, ...]:
    answers: list[ApplicationAnswerRecord] = []
    for answer in candidate.verified_answers:
        if not answer.verified or answer.review_required or not answer.answer_text:
            continue
        answers.append(
            ApplicationAnswerRecord(
                id=new_id("answer"),
                application_id=application_id,
                question_key=answer.question_key,
                question_text=answer.question_text,
                answer_text=answer.answer_text,
                source="verified_candidate_record",
                verified=True,
                policy_category=answer.category,
                review_required=False,
            )
        )
    return tuple(answers)


def command_demo(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    candidate = load_candidate(config.settings.fixtures.candidate)
    kb = CandidateKnowledgeBase(candidate)
    jobs = load_jobs(config.settings.fixtures.jobs)
    scores = {score.job_id: score for score in load_job_scores(config.settings.fixtures.job_scores)}
    eligibility_engine = EligibilityEngine()
    policy_engine = SubmissionPolicyEngine(config.submission_policy)

    print(
        f"{'job':34} {'market':6} {'score':>5} {'band':12} "
        f"{'eligibility':12} {'policy':16} details"
    )
    print("-" * 140)
    for job in jobs:
        score = scores.get(job.id)
        if score is None:
            continue
        if job.country_code is None:
            print(f"{job.id:34} {'?':6} {score.stage_b_score:5.0f} {score.band:12} {'review':12} {'review':16} no market")
            continue
        market = job.country_code
        eligibility = eligibility_engine.evaluate(
            EligibilityContext(
                candidate=candidate,
                job=job,
                immigration_rules=_immigration_rules(config, market),
            )
        )
        completeness = kb.completeness_for_market(market)
        application_id = new_id("app")
        application = ApplicationRecord(
            id=application_id,
            job_id=job.id,
            candidate_id=candidate.id,
            status=ApplicationStatus.QUALIFIED,
            application_url=job.apply_url,
            ats_platform=job.ats_platform,
        )
        decision = policy_engine.evaluate(
            SubmissionContext(
                application=application,
                job=job,
                job_score=score,
                eligibility=eligibility,
                candidate=candidate,
                documents=_demo_documents(job.id, candidate.id),
                answers=_demo_answers(application_id, candidate),
                candidate_profile_complete=completeness.complete,
                candidate_information_verified=completeness.verified,
                duplicate_exists=False,
                monthly_submissions=0,
                daily_submissions=0,
                employer_submissions_today=0,
                explicit_authorization=False,
            )
        )
        eligibility_label = "pass" if eligibility.passed else (
            "review" if eligibility.review_required else "fail"
        )
        details = []
        if eligibility.failed_checks:
            details.append("eligibility_fail=" + ",".join(c.name for c in eligibility.failed_checks))
        if eligibility.review_checks:
            details.append("eligibility_review=" + ",".join(c.name for c in eligibility.review_checks))
        if decision.required_reviews:
            details.append("policy_reviews=" + ",".join(decision.required_reviews))
        print(
            f"{job.id:34} {market.value:6} {score.stage_b_score:5.0f} {score.band:12} "
            f"{eligibility_label:12} {decision.decision.value:16} {'; '.join(details) or decision.reasons[-1]}"
        )
    print()
    print("Note: placeholder immigration rules intentionally force human review for")
    print("sponsorship/permit cases. A score never authorizes a submission.")
    return 0


def command_dedupe_demo(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    jobs = load_jobs(config.settings.fixtures.jobs)
    result = JobDeduplicator().deduplicate(jobs)
    print(f"loaded: {len(jobs)}")
    print(f"unique: {len(result.jobs)}")
    print(f"duplicates: {result.duplicate_count}")
    print(f"ambiguous: {result.ambiguous_count}")
    for group in result.groups:
        print(
            f"duplicate primary={group.primary_id} duplicates={','.join(group.duplicate_ids)} "
            f"reasons={','.join(group.reasons)}"
        )
    for group in result.ambiguous_groups:
        print(
            f"ambiguous primary={group.primary_id} candidates={','.join(group.candidate_ids)} "
            f"reason={group.reason}"
        )
    return 0


def command_deepseek_check(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    deepseek = config.settings.deepseek
    key_present = bool(os.environ.get(deepseek.api_key_env, "").strip())
    print(f"enabled: {deepseek.enabled}")
    print(f"model: {deepseek.model}")
    print(f"base_url: {deepseek.base_url}")
    print(f"api_key_env: {deepseek.api_key_env}")
    print(f"api_key_present: {key_present}")
    print("submission_authorization: forbidden")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="job-agent", description="Local-first job application agent")
    parser.add_argument(
        "--project-root",
        default=str(Path.cwd()),
        help="Project root containing config/ and data/ (default: current directory)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init-db", help="Create data directories and apply SQLite migrations")
    init.set_defaults(func=command_init_db)

    check = subparsers.add_parser("check-config", help="Validate and print secret-free configuration")
    check.set_defaults(func=command_check_config)

    seed = subparsers.add_parser("seed-synthetic", help="Load synthetic candidate, jobs, and scores into SQLite")
    seed.set_defaults(func=command_seed_synthetic)

    demo = subparsers.add_parser("demo", help="Evaluate synthetic jobs with the deterministic engines")
    demo.set_defaults(func=command_demo)

    dedupe = subparsers.add_parser("dedupe-demo", help="Normalize/deduplicate the synthetic job fixture")
    dedupe.set_defaults(func=command_dedupe_demo)

    deepseek = subparsers.add_parser("deepseek-check", help="Check DeepSeek configuration without network calls")
    deepseek.set_defaults(func=command_deepseek_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
