"""Command-line entry point for Milestone 1."""

from __future__ import annotations

import argparse
from dataclasses import replace
import getpass
import json
from pathlib import Path
import sys
from typing import Any

from .candidate.knowledge_base import CandidateKnowledgeBase
from .config import ConfigError, config_summary, load_project_config
from .database import (
    CandidateRepository,
    Database,
    DocumentRepository,
    JobRepository,
    JobScoreRepository,
)
from .discovery import DiscoveryIngestionService, JobDeduplicator, JobNormalizer, canonical_url
from .discovery.adapters import AshbyAdapter, GreenhouseAdapter, LeverAdapter, WorkdayAdapter
from .discovery.http import DiscoveryHttpError, UrllibHttpClient
from .discovery.search import (
    collect_boards, is_synthetic_job as _is_synthetic_job, target_title_match as _target_title_match,
)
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
    JobScore,
    Market,
    SubmissionContext,
    new_id,
)
from .policies import SubmissionPolicyEngine
from .security.credentials import (
    CredentialError,
    CredentialReference,
    create_credential_store,
)
from .security.logging import configure_redacting_logging
from .security.permissions import FilesystemSecurityError
from .applications.package import ApplicationPackageRepository, ApplicationPackageService
from .batch import JobBatchService
from .evaluation.assessment import (
    ASSESSMENT_VERSION,
    AssessmentRepository,
    JobAssessmentService,
    job_content_hash,
)
from .evaluation.ranking import rank_scores
from .queue import (
    PreparationError,
    PreparationService,
    PreparationTaskRepository,
    PreparationWorker,
    TaskStatus,
    TaskType,
)


def _project_root(value: str) -> Path:
    return Path(value).expanduser().resolve()


def _summary(config) -> dict:
    return config_summary(config)


def command_init_db(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    paths = config.settings.paths
    for directory in (
        paths.data_dir,
        paths.private_dir,
        paths.candidate_dir,
        paths.document_dir,
        paths.generated_dir,
        paths.evidence_dir,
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


def _fixture_job(job):
    raw = dict(job.raw or {})
    raw["_fixture"] = "synthetic"
    return replace(job, raw=raw)


def _job_payload(job) -> dict:
    return {
        "source": job.source,
        "source_job_id": job.source_job_id,
        "employer": job.employer,
        "title": job.title,
        "description": job.description,
        "location_text": job.location_text,
        "city": job.city,
        "country_code": job.country_code.value if job.country_code else None,
        "employment_type": job.employment_type.value,
        "work_arrangement": job.work_arrangement.value,
        "seniority": job.seniority,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "salary_period": job.salary_period,
        "apply_url": job.apply_url,
        "posting_url": job.posting_url,
        "ats_platform": job.ats_platform,
        "required_qualifications": list(job.required_qualifications),
        "posted_at": job.posted_at,
        "is_open": job.is_open,
        "employer_sponsors_visa": job.employer_sponsors_visa,
    }


def _fixture_ownership(existing, fixture, all_fixtures) -> str | None:
    """Return canonical, deduplicated, or None for an existing fixture row.

    A duplicate fixture may have been merged into a different canonical ID.
    That is safe only when the raw fixture ID and the source identity fields,
    employer/title and dedupe key all identify another known fixture.
    """
    raw = existing.raw if isinstance(existing.raw, dict) else {}
    raw_id = raw.get("id")
    if isinstance(raw_id, str) and raw_id != fixture.id:
        duplicate = next((item for item in all_fixtures if item.id == raw_id), None)
        if duplicate is None:
            return None
        if (
            existing.source == duplicate.source
            and existing.source_job_id == duplicate.source_job_id
            and existing.employer == duplicate.employer
            and existing.title == duplicate.title
            and existing.dedupe_key == duplicate.dedupe_key
            and existing.apply_url == duplicate.apply_url
        ):
            return "deduplicated"
    if raw.get("_fixture") == "synthetic":
        return "canonical"
    if _job_payload(existing) == _job_payload(fixture):
        return "canonical"
    return None


def _job_is_owned_fixture(existing, fixture, all_fixtures=None) -> bool:
    return _fixture_ownership(existing, fixture, all_fixtures or [fixture]) is not None


def _score_payload(score) -> dict:
    return {
        "stage_b_score": score.stage_b_score,
        "subscores": score.subscores,
        "explanation": score.explanation,
        "scored_at": score.scored_at,
        "job_description_snapshot": score.job_description_snapshot,
        "stage_a_passed": score.stage_a_passed,
    }


def seed_synthetic_fixtures(db, config) -> dict[str, int | str]:
    """Seed synthetic fixtures without resetting or overwriting unrelated data."""
    candidate = load_candidate(config.settings.fixtures.candidate)
    jobs = [_fixture_job(job) for job in load_jobs(config.settings.fixtures.jobs)]
    scores = load_job_scores(config.settings.fixtures.job_scores)
    candidate_repo = CandidateRepository(db)
    job_repo = JobRepository(db)
    score_repo = JobScoreRepository(db)

    # Preflight job ownership before writing anything.
    job_actions: dict[str, str] = {}
    target_ids: dict[str, str] = {}
    job_plan: dict[str, Any] = {}
    for job in jobs:
        by_id = job_repo.get(job.id)
        if by_id is not None:
            ownership = _fixture_ownership(by_id, job, jobs)
            if ownership is None:
                raise ValueError(
                    f"Job ID collision: {job.id} exists but does not belong to the synthetic fixture."
                )
            if ownership == "deduplicated":
                # The canonical row contains a merged duplicate fixture. Keep
                # the canonical database ID and do not overwrite it here; the
                # duplicate fixture is handled below by dedupe identity.
                job_actions[job.id] = "skipped"
            else:
                job_actions[job.id] = "skipped" if _job_payload(by_id) == _job_payload(job) else "updated"
            target_ids[job.id] = by_id.id
            job_plan[job.id] = "by_id"
            continue
        by_identity = job_repo.find_by_dedupe(job)
        if by_identity is not None:
            ownership = _fixture_ownership(by_identity, job, jobs)
            if ownership is None:
                raise ValueError(
                    f"Job identity collision for {job.id} is not owned by the synthetic fixture."
                )
            job_actions[job.id] = "skipped" if _job_payload(by_identity) == _job_payload(job) else "updated"
            target_ids[job.id] = by_identity.id
            job_plan[job.id] = "upsert"
        else:
            job_actions[job.id] = "inserted"
            target_ids[job.id] = job.id
            job_plan[job.id] = "upsert"

    # Candidate collision preflight. Existing candidate content is never
    # overwritten; a same-ID/email candidate is treated as already seeded.
    existing_candidate = candidate_repo.get(candidate.id)
    candidate_action = "inserted"
    if existing_candidate is not None:
        if (
            existing_candidate.identity.email.lower() != candidate.identity.email.lower()
            or existing_candidate.identity.full_name != candidate.identity.full_name
        ):
            raise ValueError(
                f"Candidate ID collision: {candidate.id} exists but does not match the synthetic fixture."
            )
        candidate_action = "skipped"

    # Score preflight; fixture scores may update only synthetic score records.
    seen: set[tuple[str, str, str]] = set()
    score_actions: dict[tuple[str, str, str], str] = {}
    score_plan = []
    for score in scores:
        target = target_ids.get(score.job_id, score.job_id)
        mapped = replace(score, job_id=target)
        key = (mapped.job_id, mapped.scoring_model, mapped.prompt_version)
        if key in seen:
            continue
        seen.add(key)
        existing = score_repo.get(*key)
        if existing is not None:
            if not (
                existing.scoring_model.startswith("synthetic-")
                and existing.prompt_version.startswith("synthetic-")
            ):
                raise ValueError(
                    f"Job-score collision for {mapped.job_id} is not owned by the synthetic fixture."
                )
            score_actions[key] = "skipped" if _score_payload(existing) == _score_payload(mapped) else "updated"
        else:
            score_actions[key] = "inserted"
        score_plan.append(mapped)

    # Apply after all conflict checks succeeded.
    if candidate_action == "inserted":
        candidate_repo.save(candidate)
    for job in jobs:
        action = job_actions[job.id]
        if action == "skipped":
            continue
        if job_plan[job.id] == "by_id":
            job_repo.update_by_id(job)
        else:
            job_repo.upsert(job)
    for mapped in score_plan:
        key = (mapped.job_id, mapped.scoring_model, mapped.prompt_version)
        if score_actions[key] != "skipped":
            score_repo.create(mapped)

    job_counts = {name: sum(1 for value in job_actions.values() if value == name) for name in ("inserted", "updated", "skipped")}
    score_counts = {name: sum(1 for value in score_actions.values() if value == name) for name in ("inserted", "updated", "skipped")}
    return {
        "candidate": candidate_action,
        "jobs_loaded": len(jobs),
        "stored_jobs": job_repo.count(),
        **{f"jobs_{key}": value for key, value in job_counts.items()},
        **{f"scores_{key}": value for key, value in score_counts.items()},
        "scores_total": len(score_actions),
    }


def command_seed_synthetic(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    paths = config.settings.paths
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(paths.database_path)
    db.initialize()
    try:
        result = seed_synthetic_fixtures(db, config)
    except ValueError as exc:
        print(f"seed conflict: {exc}", file=sys.stderr)
        return 2
    print(f"candidate: {result['candidate']}")
    print(f"jobs loaded: {result['jobs_loaded']}; stored jobs: {result['stored_jobs']}")
    print(f"jobs inserted: {result['jobs_inserted']}; updated: {result['jobs_updated']}; skipped: {result['jobs_skipped']}")
    print(f"job scores inserted: {result['scores_inserted']}; updated: {result['scores_updated']}; skipped: {result['scores_skipped']}")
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


def _credential_store(config):
    security = config.settings.security
    return create_credential_store(
        security.credential_backend,
        allow_memory=security.allow_memory_backend,
        test_environment=config.settings.environment == "test",
    )


def command_deepseek_check(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    deepseek = config.settings.deepseek
    print(f"enabled: {deepseek.enabled}")
    print(f"model: {deepseek.model}")
    print(f"base_url: {deepseek.base_url}")
    print(f"credential_service: {deepseek.credential_service}")
    print(f"credential_account: {deepseek.credential_account}")
    print("credential_source: os_credential_store")
    print("legacy_env_fallback: disabled")
    try:
        health = _credential_store(config).health()
        print(f"credential_store_available: {health.available}")
        print(f"credential_backend: {health.backend}")
    except CredentialError as exc:
        print("credential_store_available: False")
        print(f"credential_store_error: {type(exc).__name__}")
    print("submission_authorization: forbidden")
    return 0


def command_credential_status(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    try:
        store = _credential_store(config)
        health = store.health()
    except CredentialError as exc:
        print(f"available: False")
        print(f"error: {type(exc).__name__}")
        return 1
    print(f"available: {health.available}")
    print(f"backend: {health.backend}")
    print(f"detail: {health.detail}")
    print(f"operational: {health.operational}")
    return 0 if health.available else 1


def command_credential_set(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    deepseek = config.settings.deepseek
    service = args.service or deepseek.credential_service
    account = args.account or deepseek.credential_account
    reference = CredentialReference(service, account)
    first = getpass.getpass("Credential value: ")
    second = getpass.getpass("Confirm credential value: ")
    if not first or first != second:
        print("credential error: values are empty or do not match", file=sys.stderr)
        return 2
    try:
        _credential_store(config).set_secret(reference, first)
    except CredentialError as exc:
        print(f"credential error: {type(exc).__name__}", file=sys.stderr)
        return 2
    except PreparationError as exc:
        print(f"preparation error: {exc}", file=sys.stderr)
        return 2
    print(f"stored: {reference}")
    return 0


def command_credential_delete(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    deepseek = config.settings.deepseek
    reference = CredentialReference(
        args.service or deepseek.credential_service,
        args.account or deepseek.credential_account,
    )
    try:
        _credential_store(config).delete_secret(reference)
    except CredentialError as exc:
        print(f"credential error: {type(exc).__name__}", file=sys.stderr)
        return 2
    except PreparationError as exc:
        print(f"preparation error: {exc}", file=sys.stderr)
        return 2
    print(f"deleted: {reference}")
    return 0


def _preparation_evaluator(config):
    if not config.settings.deepseek.enabled:
        return None
    from .integrations.deepseek import DeepSeekClient
    from .security.credentials import create_credential_store

    security = config.settings.security
    store = create_credential_store(
        security.credential_backend,
        allow_memory=security.allow_memory_backend,
        test_environment=config.settings.environment == "test",
    )
    return DeepSeekClient.from_credential_store(config.settings.deepseek, store)


def _preparation_service(config):
    db = Database(config.settings.paths.database_path)
    db.initialize()
    return PreparationService(db, config, evaluator=_preparation_evaluator(config))


def command_jobs_list(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    repository = JobRepository(db)
    if args.all_statuses:
        rows = repository.list_with_status()
    else:
        rows = [(job, "open") for job in repository.list_open()]
    if args.market:
        rows = [
            (job, status) for job, status in rows
            if job.country_code is not None and job.country_code.value == args.market
        ]
    if not args.include_synthetic:
        rows = [(job, status) for job, status in rows if not _is_synthetic_job(job)]
    for job, status in rows:
        print(
            f"{status} | {job.id} | {job.country_code.value if job.country_code else '?'} | "
            f"{job.employer} | {job.title} | {job.source} | {job.apply_url}"
        )
    return 0


def _manual_review_flags(candidate, assessment) -> dict[str, Any]:
    validation = CandidateKnowledgeBase(candidate).validate_facts()
    matches = assessment.requirement_analysis.get("matches", [])
    fact_by_id = {fact.fact_id: fact for fact in validation.facts}
    unverified_categories: dict[str, int] = {}
    for fact_id in validation.unverified_fact_ids:
        fact = fact_by_id.get(fact_id)
        category = fact.category if fact else "other"
        unverified_categories[category] = unverified_categories.get(category, 0) + 1
    def requirement_items(status: str) -> list[str]:
        return [
            item.get("text", "") for item in matches
            if item.get("importance") == "required" and item.get("match_status") == status
        ]
    return {
        "immigration_work_authorization": {
            "status": assessment.immigration_status,
            "explanation": assessment.immigration_explanation,
        },
        "unsupported_required_qualifications": requirement_items("UNSUPPORTED"),
        "unknown_required_qualifications": requirement_items("UNKNOWN"),
        "partially_supported_required_qualifications": requirement_items("PARTIALLY_SUPPORTED"),
        "unverified_candidate_fact_count": len(validation.unverified_fact_ids),
        "unverified_candidate_fact_categories": unverified_categories,
        "unverified_candidate_fact_ids": list(validation.unverified_fact_ids),
        "unknown_candidate_fact_count": len(validation.unknown_fact_ids),
        "unknown_candidate_fact_ids": list(validation.unknown_fact_ids),
        "conflicted_candidate_fact_ids": list(validation.conflicted_fact_ids),
        "other_review_items": list(assessment.missing_information),
    }


def _assessment_score(assessment) -> JobScore:
    return JobScore(
        job_id=assessment.job_id,
        stage_b_score=assessment.overall_score,
        subscores={
            "technical_fit": assessment.technical_score,
            "career_fit": assessment.career_score,
            "readiness": assessment.readiness_score,
        },
        explanation=assessment.technical_explanation,
        scoring_model=assessment.model_name,
        prompt_version=assessment.prompt_version,
        scored_at=assessment.created_at,
        job_description_snapshot="",
    )


def command_jobs_rank(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    candidate = CandidateRepository(db).get(args.candidate_id)
    if candidate is None:
        raise ValueError(f"unknown candidate: {args.candidate_id}")
    job_repo = JobRepository(db)
    jobs = job_repo.list_open()
    if args.market:
        jobs = [job for job in jobs if job.country_code and job.country_code.value == args.market]
    if not args.include_synthetic:
        jobs = [job for job in jobs if not _is_synthetic_job(job)]

    assessments = {
        assessment.job_id: assessment
        for assessment in AssessmentRepository(db).list_for_candidate(
            candidate.id, candidate_version=candidate.version,
            prompt_version=ASSESSMENT_VERSION,
        )
    }
    current = {
        job.id: assessments[job.id]
        for job in jobs
        if (
            job.id in assessments
            and assessments[job.id].evaluation_source == "deterministic"
            and assessments[job.id].job_content_hash == job_content_hash(job)
        )
    }
    if args.evaluate_missing:
        service = JobAssessmentService(db, config, evaluator=None)
        for job in jobs:
            if job.id not in current:
                current[job.id] = service.assess(candidate.id, job.id)
    scores = [_assessment_score(assessment) for assessment in current.values()]
    ranked = rank_scores(scores, min_score=args.min_score, limit=args.limit)
    jobs_by_id = {job.id: job for job in jobs}
    print(f"candidate: {candidate.id} (profile version {candidate.version})")
    print(f"assessment_version: {ASSESSMENT_VERSION}; ranking: deterministic")
    print(f"open_jobs: {len(jobs)}; assessed: {len(current)}; unassessed: {len(jobs) - len(current)}")
    print(f"ranked: {len(ranked)}")
    for index, score in enumerate(ranked, 1):
        job = jobs_by_id[score.job_id]
        print(
            f"{index}. {score.stage_b_score:.2f} | {job.country_code.value if job.country_code else '?'} | "
            f"{job.employer} | {job.title} | {job.id} | {job.apply_url}"
        )
    return 0


def command_job_show(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    jobs = JobRepository(db)
    job = jobs.get(args.job_id)
    if job is None:
        print("job not found", file=sys.stderr)
        return 2
    candidate = CandidateRepository(db).get(args.candidate_id)
    if candidate is None:
        raise ValueError(f"unknown candidate: {args.candidate_id}")
    status = next(
        (state for item, state in jobs.list_with_status() if item.id == job.id),
        "unknown",
    )
    assessment = AssessmentRepository(db).latest_for_job(
        candidate.id, job.id, candidate_version=candidate.version,
        prompt_version=ASSESSMENT_VERSION,
    )
    payload: dict[str, Any] = {
        "job": {
            "id": job.id,
            "status": status,
            "source": job.source,
            "source_board": (job.raw or {}).get("source_board") if isinstance(job.raw, dict) else None,
            "source_job_id": job.source_job_id,
            "employer": job.employer,
            "title": job.title,
            "market": job.country_code.value if job.country_code else None,
            "location": job.location_text,
            "source_url": job.posting_url or job.apply_url,
            "apply_url": job.apply_url,
            "last_seen_at": job.last_seen_at,
            "description": job.description,
            "required_qualifications": list(job.required_qualifications),
        },
        "candidate_id": candidate.id,
        "assessment": assessment.as_dict() if assessment else None,
        "manual_review": _manual_review_flags(candidate, assessment) if assessment else {
            "assessment_missing": True,
            "next_command": f"job-evaluate --candidate-id {candidate.id} --job-id {job.id}",
        },
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def command_jobs_import(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    jobs = load_jobs(args.file)
    repository = JobRepository(db)
    for job in jobs:
        repository.upsert(job)
    print(f"imported: {len(jobs)}; stored jobs: {repository.count()}")
    return 0


def _parse_markets(value: str) -> tuple[Market, ...]:
    markets = []
    for part in value.split(","):
        part = part.strip().upper()
        if not part:
            continue
        try:
            markets.append(Market(part))
        except ValueError:
            raise ValueError(f"unsupported market: {part}") from None
    if not markets:
        raise ValueError("at least one market is required")
    return tuple(dict.fromkeys(markets))


def _discovery_adapter(source: str, config):
    adapters = {
        "greenhouse": GreenhouseAdapter, "lever": LeverAdapter,
        "ashby": AshbyAdapter, "workday": WorkdayAdapter,
    }
    if source not in adapters:
        raise ValueError(f"unsupported discovery source: {source}")
    return adapters[source](UrllibHttpClient(), config.markets)


def command_discover(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    markets = _parse_markets(args.markets)
    candidate = CandidateRepository(Database(config.settings.paths.database_path)).get(args.candidate_id)
    if candidate is None:
        raise ValueError(f"unknown candidate: {args.candidate_id}")
    target_titles = candidate.preferences.target_titles
    boards = [part.strip() for part in args.boards.split(",") if part.strip()]
    if not boards:
        raise ValueError("at least one board/slug is required")
    if args.limit < 1:
        raise ValueError("--limit must be greater than zero")
    adapter = _discovery_adapter(args.source, config)
    collection = collect_boards(
        adapter, boards, markets,
        lambda title: args.all_titles or _target_title_match(title, target_titles),
        args.limit,
    )
    selected = collection.selected
    observed_by_board = collection.observed_by_board
    errors = collection.errors
    fetched = collection.fetched
    matched = len(selected)
    capped = collection.capped
    complete_run = collection.complete
    if args.dry_run:
        print(f"source: {args.source}")
        print(f"boards: {','.join(boards)}")
        print(f"fetched: {fetched}")
        print(f"market_and_title_matched: {matched}")
        print(f"would_import: {len(selected)}")
        print(f"run_complete: {str(complete_run).lower()}")
        for job in selected:
            print(f"{job.id} | {job.country_code.value if job.country_code else '?'} | {job.employer} | {job.title} | {job.apply_url}")
        if errors:
            print("source_errors: " + "; ".join(errors[:5]), file=sys.stderr)
        return 0
    db = Database(config.settings.paths.database_path)
    db.initialize()
    result = DiscoveryIngestionService(db).ingest(
        selected,
        observed_by_board=observed_by_board,
        source=args.source,
        markets={market.value for market in markets},
        complete_run=complete_run,
    )
    print(f"source: {args.source}")
    print(f"boards: {','.join(boards)}")
    print(f"fetched: {fetched}")
    print(f"market_and_title_matched: {matched}")
    print(f"unique: {result.unique}")
    print(f"persisted: {result.persisted}")
    print(f"new: {result.new}")
    print(f"refreshed: {result.refreshed}")
    print(f"unchanged: {result.unchanged}")
    print(f"newly_stale: {result.newly_stale}")
    print(f"complete_source_run: {str(complete_run).lower()}")
    print(f"reconciliation: {'complete' if result.reconciliation_complete else 'skipped'}")
    if not result.reconciliation_complete:
        reason = (
            "result cap reached" if capped
            else "source run failed or was incomplete" if not complete_run
            else "one or more jobs failed to persist" if result.errors
            else "no complete board scope was supplied"
        )
        print(f"reconciliation_reason: {reason}")
    print(f"duplicates: {result.duplicate_count}")
    print(f"stored_jobs: {JobRepository(db).count()}")
    by_market: dict[str, int] = {}
    for job in selected:
        key = job.country_code.value if job.country_code else "?"
        by_market[key] = by_market.get(key, 0) + 1
    print("by_market: " + ", ".join(f"{key}={value}" for key, value in sorted(by_market.items())))
    if errors or result.errors:
        print("source_errors: " + "; ".join((errors + list(result.errors))[:5]), file=sys.stderr)
        return 1
    return 0


def command_prepare_jobs(args: argparse.Namespace) -> int:
    """Refresh known boards, rank matching jobs and export resumes for review."""
    try:
        if args.number_of_jobs < 1:
            raise ValueError("number-of-jobs must be greater than zero")
        if args.min_score is not None and not 0 <= args.min_score <= 100:
            raise ValueError("min-score must be between 0 and 100")
        if bool(args.source) != bool(args.boards):
            raise ValueError("provide --source and --boards together")
        if args.stored_only and (args.source or args.boards):
            raise ValueError("--stored-only cannot be combined with --source or --boards")
        config = load_project_config(_project_root(args.project_root))
        db = Database(config.settings.paths.database_path)
        db.initialize()
        candidate = CandidateRepository(db).get(args.candidate_id)
        if candidate is None:
            raise ValueError(f"unknown candidate: {args.candidate_id}")
        if not candidate.preferences.target_titles:
            raise ValueError("candidate has no target titles")
        markets = (_parse_markets(args.markets) if args.markets else
                   candidate.preferences.preferred_countries or (Market.SG, Market.HK, Market.US))
        observed = None
        discovery_errors = []
        if not args.stored_only:
            if args.boards:
                boards = list(dict.fromkeys(part.strip() for part in args.boards.split(",") if part.strip()))
                if not boards:
                    raise ValueError("at least one board is required")
                sources = {args.source: boards}
            else:
                sources = {}
                for job, _status in JobRepository(db).list_with_status():
                    board = (job.raw or {}).get("source_board") if isinstance(job.raw, dict) else None
                    if (job.source in {"greenhouse", "lever", "ashby", "workday"}
                            and isinstance(board, str) and board.strip() and not _is_synthetic_job(job)):
                        sources.setdefault(job.source, set()).add(board)
                if not sources:
                    raise ValueError("no known boards; provide --source and --boards, or use --stored-only")
                sources = {source: sorted(boards) for source, boards in sorted(sources.items())}
            observed = set()
            for source, boards in sources.items():
                collection = collect_boards(
                    _discovery_adapter(source, config), boards, markets,
                    lambda title: _target_title_match(title, candidate.preferences.target_titles, include_families=False),
                )
                result = DiscoveryIngestionService(db).ingest(
                    collection.selected, observed_by_board=collection.observed_by_board,
                    source=source, markets={market.value for market in markets},
                    complete_run=collection.complete,
                )
                if not result.errors:
                    for job in collection.selected:
                        observed.add((job.source, job.source_job_id))
                        observed.add(("url", job.apply_url))
                discovery_errors.extend(collection.errors)
                discovery_errors.extend(result.errors)
                print(f"{source}: {len(boards)} boards, {len(collection.selected)} matches, "
                      f"{result.new} new, {result.refreshed} refreshed")
        result = JobBatchService(db, config).prepare(
            candidate.id, args.number_of_jobs, markets, observed=observed, min_score=args.min_score,
        )
        print(f"eligible: {result.eligible}; prepared: {result.prepared}/{args.number_of_jobs}")
        print(f"csv: {result.csv_path}")
        for error in (*discovery_errors, *result.errors):
            print(f"warning: {error}", file=sys.stderr)
        return 1 if discovery_errors or result.errors or result.prepared < args.number_of_jobs else 0
    except ValueError as exc:
        print(f"batch error: {exc}", file=sys.stderr)
        return 2


def command_jobs_import_manual(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    raw = {
        "id": args.job_id,
        "source_job_id": args.source_job_id or canonical_url(args.url),
        "company": args.company,
        "title": args.title,
        "description": args.description,
        "location": args.location,
        "country_code": args.market,
        "apply_url": args.url,
        "posting_url": args.url,
        "ats_platform": args.ats_platform,
        "posted_at": args.posted_at,
        "salary_min": args.salary_min,
        "salary_max": args.salary_max,
        "salary_currency": args.salary_currency,
        "salary_period": args.salary_period,
        "source": args.source,
    }
    job = JobNormalizer(config.markets).normalize_job(
        raw, source=args.source, ats_platform=args.ats_platform
    )
    JobRepository(db).upsert(job)
    print(f"job_id: {job.id}")
    print(f"market: {job.country_code.value if job.country_code else 'unknown'}")
    print(f"source: {job.source}")
    print(f"apply_url: {job.apply_url}")
    return 0


def command_job_evaluate(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    assessment = JobAssessmentService(db, config, evaluator=None).assess(args.candidate_id, args.job_id)
    print(json.dumps(assessment.as_dict(), indent=2, ensure_ascii=False))
    return 0


def _package_cli_payload(db, package, assessment, job, candidate) -> dict[str, Any]:
    payload = package.as_dict(assessment, job)
    docs = DocumentRepository(db)
    generated: dict[str, Any] = {}
    for label, document_id in (
        ("resume", package.resume_document_id),
        ("cover_letter", package.cover_document_id),
    ):
        document = docs.get(document_id) if document_id else None
        generated[label] = ({
            "document_id": document.id,
            "path": document.file_path,
            "format": document.file_format.value,
            "validation_status": document.validation_status.value,
        } if document else None)
    payload["generated_documents"] = generated
    payload["manual_review"] = _manual_review_flags(candidate, assessment)
    return payload


def command_package_prepare(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    service = ApplicationPackageService(
        db, config, evaluator=None
    )
    package = service.prepare(
        args.candidate_id, args.job_id,
        regenerate_documents=args.regenerate_documents,
    )
    assessment = AssessmentRepository(db).get(package.assessment_id)
    job = JobRepository(db).get(args.job_id)
    candidate = CandidateRepository(db).get(args.candidate_id)
    print(json.dumps(_package_cli_payload(db, package, assessment, job, candidate), indent=2, ensure_ascii=False))
    return 0


def command_package_show(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    package = ApplicationPackageRepository(db).get(args.package_id)
    if package is None:
        print("package not found", file=sys.stderr)
        return 2
    assessment = AssessmentRepository(db).get(package.assessment_id)
    job = JobRepository(db).get(package.job_id)
    candidate = CandidateRepository(db).get(package.candidate_id)
    print(json.dumps(_package_cli_payload(db, package, assessment, job, candidate), indent=2, ensure_ascii=False))
    return 0


def command_queue_add(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    service = PreparationService(db, config, evaluator=None)
    task = service.enqueue(
        args.task_type,
        job_id=args.job_id,
        candidate_id=args.candidate_id,
        application_id=args.application_id,
        max_attempts=args.max_attempts,
    )
    print(f"task: {task.id}")
    print(f"status: {task.status.value}")
    print(f"idempotency_key: {task.idempotency_key}")
    return 0


def command_queue_list(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    repo = PreparationTaskRepository(db)
    status = TaskStatus(args.status) if args.status else None
    for task in repo.list(status=status, limit=args.limit):
        print(f"{task.id} {task.task_type.value} {task.status.value} attempts={task.attempts}/{task.max_attempts} job={task.job_id} app={task.application_id}")
    return 0


def command_queue_show(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    task = PreparationTaskRepository(db).get(args.task_id)
    if task is None:
        print("task not found", file=sys.stderr)
        return 2
    print(f"id: {task.id}")
    print(f"type: {task.task_type.value}")
    print(f"status: {task.status.value}")
    print(f"job_id: {task.job_id}")
    print(f"candidate_id: {task.candidate_id}")
    print(f"application_id: {task.application_id}")
    print(f"attempts: {task.attempts}/{task.max_attempts}")
    print(f"available_at: {task.available_at}")
    print(f"started_at: {task.started_at}")
    print(f"completed_at: {task.completed_at}")
    print(f"error: {task.error_summary}")
    print(f"result: {json.dumps(task.result, ensure_ascii=False) if task.result else '-'}")
    return 0


def command_queue_cancel(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    task = PreparationTaskRepository(db).cancel(args.task_id)
    print(f"cancelled: {task.id}")
    return 0


def command_queue_worker(args: argparse.Namespace) -> int:
    config = load_project_config(_project_root(args.project_root))
    db = Database(config.settings.paths.database_path)
    db.initialize()
    service = _preparation_service(config)
    worker = PreparationWorker(service, poll_interval=args.poll_seconds)
    try:
        if args.once:
            service.repository.recover_running()
            processed = worker.run_once()
        else:
            processed = worker.run()
    except KeyboardInterrupt:
        worker.stop()
        print("worker stopped", file=sys.stderr)
        return 0
    print(f"processed: {int(processed)}")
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

    credential_status = subparsers.add_parser(
        "credential-status", help="Report credential-store availability without reading a secret"
    )
    credential_status.set_defaults(func=command_credential_status)

    credential_set = subparsers.add_parser(
        "credential-set", help="Store a secret interactively in the OS credential store"
    )
    credential_set.add_argument("--service", default=None)
    credential_set.add_argument("--account", default=None)
    credential_set.set_defaults(func=command_credential_set)

    credential_delete = subparsers.add_parser(
        "credential-delete", help="Delete a secret from the OS credential store"
    )
    credential_delete.add_argument("--service", default=None)
    credential_delete.add_argument("--account", default=None)
    credential_delete.set_defaults(func=command_credential_delete)

    queue_add = subparsers.add_parser("queue-add", help="Add a local preparation task")
    queue_add.add_argument("--job-id", required=True)
    queue_add.add_argument("--candidate-id", required=True)
    queue_add.add_argument("--type", dest="task_type", required=True, choices=[item.value for item in TaskType])
    queue_add.add_argument("--application-id", default=None)
    queue_add.add_argument("--max-attempts", type=int, default=3)
    queue_add.set_defaults(func=command_queue_add)

    queue_list = subparsers.add_parser("queue-list", help="List local preparation tasks")
    queue_list.add_argument("--status", choices=[item.value for item in TaskStatus], default=None)
    queue_list.add_argument("--limit", type=int, default=100)
    queue_list.set_defaults(func=command_queue_list)

    queue_show = subparsers.add_parser("queue-show", help="Show a local preparation task")
    queue_show.add_argument("--task-id", required=True)
    queue_show.set_defaults(func=command_queue_show)

    queue_cancel = subparsers.add_parser("queue-cancel", help="Cancel a pending preparation task")
    queue_cancel.add_argument("--task-id", required=True)
    queue_cancel.set_defaults(func=command_queue_cancel)

    queue_worker = subparsers.add_parser("queue-worker", help="Run the local preparation worker")
    queue_worker.add_argument("--once", action="store_true")
    queue_worker.add_argument("--poll-seconds", type=float, default=1.0)
    queue_worker.set_defaults(func=command_queue_worker)

    jobs_list = subparsers.add_parser("jobs-list", help="List stored open jobs")
    jobs_list.add_argument("--market", choices=[item.value for item in Market], default=None)
    jobs_list.add_argument("--include-synthetic", action="store_true", help="Include synthetic fixture jobs")
    jobs_list.add_argument("--all-statuses", action="store_true", help="Include stale and closed jobs with status")
    jobs_list.set_defaults(func=command_jobs_list)

    jobs_rank = subparsers.add_parser("jobs-rank", help="Rank open jobs with current deterministic assessments")
    jobs_rank.add_argument("--candidate-id", default="cand_real_001")
    jobs_rank.add_argument("--market", choices=[item.value for item in Market], default=None)
    jobs_rank.add_argument("--limit", type=int, default=20)
    jobs_rank.add_argument("--min-score", type=float, default=0.0)
    jobs_rank.add_argument("--include-synthetic", action="store_true")
    jobs_rank.add_argument(
        "--evaluate-missing", action="store_true",
        help="Create deterministic assessments for open jobs not yet assessed for the current profile version",
    )
    jobs_rank.set_defaults(func=command_jobs_rank)

    batch = subparsers.add_parser("prepare-jobs", help="Find ranked jobs and export tailored resumes for manual submission")
    batch.add_argument("--number-of-jobs", "--number_of_jobs", type=int, default=10,
                       help="Maximum number of resumes to prepare")
    batch.add_argument("--candidate-id", default="cand_real_001")
    batch.add_argument("--markets", default=None, help="Comma-separated markets; defaults to candidate preferences")
    batch.add_argument("--min-score", type=float, default=None, help="Minimum fit score; defaults to the consider threshold")
    batch.add_argument("--source", choices=["greenhouse", "lever", "ashby", "workday"], default=None)
    batch.add_argument("--boards", default=None, help="Comma-separated boards; defaults to previously known boards")
    batch.add_argument("--stored-only", action="store_true", help="Use stored open jobs without network discovery")
    batch.set_defaults(func=command_prepare_jobs)

    discover = subparsers.add_parser("discover", help="Import jobs from a public ATS board")
    discover.add_argument("--source", choices=["greenhouse", "lever", "ashby", "workday"], default="greenhouse")
    discover.add_argument("--boards", required=True, help="Comma-separated ATS board slugs, e.g. binance,gitlab")
    discover.add_argument("--markets", default="SG,HK,US")
    discover.add_argument("--limit", type=int, default=100)
    discover.add_argument("--candidate-id", default="cand_real_001")
    discover.add_argument("--all-titles", action="store_true")
    discover.add_argument("--dry-run", action="store_true")
    discover.set_defaults(func=command_discover)

    manual = subparsers.add_parser("jobs-import-manual", help="Import one manually supplied job URL and description")
    manual.add_argument("--url", required=True)
    manual.add_argument("--company", required=True)
    manual.add_argument("--title", required=True)
    manual.add_argument("--description", required=True)
    manual.add_argument("--location", required=True)
    manual.add_argument("--market", choices=[item.value for item in Market], default=None)
    manual.add_argument("--source", default="manual")
    manual.add_argument("--ats-platform", default="manual")
    manual.add_argument("--source-job-id", default=None)
    manual.add_argument("--job-id", default=None)
    manual.add_argument("--posted-at", default=None)
    manual.add_argument("--salary-min", type=float, default=None)
    manual.add_argument("--salary-max", type=float, default=None)
    manual.add_argument("--salary-currency", default=None)
    manual.add_argument("--salary-period", choices=["month", "year", "hour", "unknown"], default=None)
    manual.set_defaults(func=command_jobs_import_manual)

    jobs_import = subparsers.add_parser("jobs-import", help="Import normalized jobs from a local JSON file")
    jobs_import.add_argument("--file", required=True)
    jobs_import.set_defaults(func=command_jobs_import)

    job_evaluate = subparsers.add_parser("job-evaluate", help="Evaluate and cache one stored job")
    job_evaluate.add_argument("--job-id", required=True)
    job_evaluate.add_argument("--candidate-id", required=True)
    job_evaluate.set_defaults(func=command_job_evaluate)

    job_show = subparsers.add_parser("job-show", help="Show one job, its assessment, and manual-review flags")
    job_show.add_argument("--job-id", required=True)
    job_show.add_argument("--candidate-id", default="cand_real_001")
    job_show.set_defaults(func=command_job_show)

    package_prepare = subparsers.add_parser("package-prepare", help="Prepare a review package for one job")
    package_prepare.add_argument("--job-id", required=True)
    package_prepare.add_argument("--candidate-id", required=True)
    package_prepare.add_argument("--regenerate-documents", action="store_true")
    package_prepare.set_defaults(func=command_package_prepare)

    package_show = subparsers.add_parser("package-show", help="Show a prepared review package")
    package_show.add_argument("--package-id", required=True)
    package_show.set_defaults(func=command_package_show)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        # Configure redacting logging before any command can emit logs.
        config = load_project_config(_project_root(args.project_root))
        configure_redacting_logging(
            config.settings.paths.log_dir,
            level=config.settings.log_level,
        )
    except ConfigError:
        pass  # The command reports configuration errors.
    except FilesystemSecurityError as exc:
        print(f"logging configuration error: {type(exc).__name__}", file=sys.stderr)
        return 2
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except CredentialError as exc:
        print(f"credential error: {type(exc).__name__}", file=sys.stderr)
        return 2
    except PreparationError as exc:
        print(f"preparation error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
