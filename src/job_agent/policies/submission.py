"""Deterministic submission authorization.

The engine reads the configured policy and the persisted facts. It never asks
DeepSeek to approve a submission. A high AI score is necessary but never
sufficient: every hard condition must also pass.

Supervised mode is the default. Even an otherwise eligible application requires
human approval. Selective automatic submission can be enabled later only by
changing configuration and supplying explicit authorization.
"""

from __future__ import annotations

from datetime import timedelta, timezone

from ..config import SubmissionPolicyConfig
from ..models import (
    DocumentType,
    DocumentValidationStatus,
    PolicyDecision,
    SubmissionContext,
    SubmissionDecision,
    SubmissionMode,
)


class SubmissionPolicyEngine:
    def __init__(self, config: SubmissionPolicyConfig):
        self.config = config

    def evaluate(self, context: SubmissionContext) -> SubmissionDecision:
        cfg = self.config
        reasons: list[str] = []
        reviews: list[str] = []
        hard_fail = False

        def fail(message: str) -> None:
            nonlocal hard_fail
            hard_fail = True
            reasons.append(message)

        def review(message: str, category: str | None = None) -> None:
            reasons.append(message)
            resolved = category or "ambiguous_question"
            if resolved not in reviews:
                reviews.append(resolved)

        # 1. AI score thresholds. The score is an input, not an authorization.
        score = context.job_score.stage_b_score
        if score < cfg.review_min_score:
            fail(
                f"AI score {score:.1f} is below the review threshold "
                f"{cfg.review_min_score:.1f}."
            )
        elif score < cfg.auto_submit_min_score:
            review(
                f"AI score {score:.1f} is in the human-review band "
                f"({cfg.review_min_score:.1f}-{cfg.auto_submit_min_score:.1f}).",
                "score_review",
            )
        else:
            reasons.append(f"AI score {score:.1f} clears the auto-submit threshold.")

        # 2. Hard eligibility.
        if context.eligibility.failed_checks:
            fail(
                "Hard eligibility failed: "
                + "; ".join(f"{check.name}: {check.reason}" for check in context.eligibility.failed_checks)
            )
        elif context.eligibility.review_required:
            for check in context.eligibility.review_checks:
                category = "immigration_uncertainty" if check.name == "immigration" else "ambiguous_question"
                review(f"Eligibility review required: {check.name}: {check.reason}", category)
        else:
            reasons.append("Hard eligibility passed.")

        # 3. Candidate information completeness and verification.
        if not context.candidate_profile_complete:
            review("Candidate profile is incomplete.", "unverified_information")
        else:
            reasons.append("Candidate profile is complete.")
        if not context.candidate_information_verified:
            review("Candidate information is not fully verified.", "unverified_information")
        else:
            reasons.append("Candidate information is verified.")

        # 4. Generated documents.
        documents = context.documents
        if not documents:
            review("No generated documents are attached.", "unverified_information")
        else:
            resume_docs = [doc for doc in documents if doc.document_type is DocumentType.RESUME]
            if not resume_docs:
                review("No generated resume document is attached.", "unverified_information")
            failed_docs = [
                doc for doc in documents if doc.validation_status is not DocumentValidationStatus.PASSED
            ]
            if failed_docs:
                review(
                    "Document validation did not pass: "
                    + ", ".join(f"{doc.document_type.value} v{doc.version}" for doc in failed_docs),
                    "unverified_information",
                )
            else:
                reasons.append("All attached documents passed factual validation.")

        # 5. Duplicate application.
        if context.duplicate_exists:
            fail("A duplicate application already exists.")
        else:
            reasons.append("No duplicate application detected.")

        # 6. Employer and ATS policy.
        ats = context.job.ats_platform.strip().lower()
        if ats in {item.lower() for item in cfg.denied_ats}:
            review(f"ATS platform '{context.job.ats_platform}' is not permitted for submission.", "unsupported_ats")
        elif ats not in {item.lower() for item in cfg.permitted_ats}:
            review(f"ATS platform '{context.job.ats_platform}' is not in the permitted list.", "unsupported_ats")
        else:
            reasons.append(f"ATS platform '{context.job.ats_platform}' is permitted.")

        # 7. Mandatory verified answers.
        unverified_answers = [
            answer
            for answer in context.answers
            if not answer.verified or answer.review_required or not answer.answer_text
        ]
        if unverified_answers:
            for answer in unverified_answers:
                category = {
                    "criminal_history": "criminal_history",
                    "demographic": "demographic",
                    "immigration": "immigration_uncertainty",
                    "salary": "salary_negotiation",
                }.get(answer.policy_category.value, "unverified_information")
                review(
                    f"Mandatory answer '{answer.question_text}' is not verified.",
                    category,
                )
        else:
            reasons.append("All mandatory answers are verified.")

        # 8. Monthly limit.
        if context.monthly_submissions < 0 or context.daily_submissions < 0 or context.employer_submissions_today < 0:
            fail("Submission counters cannot be negative.")
        elif context.monthly_submissions >= cfg.monthly_limit:
            fail(
                f"Monthly submission limit reached ({context.monthly_submissions}/{cfg.monthly_limit})."
            )
        else:
            reasons.append(
                f"Monthly submission count {context.monthly_submissions}/{cfg.monthly_limit} is within limit."
            )

        # 9. Daily, per-employer, cooldown, and spacing limits.
        if context.daily_submissions >= cfg.daily_limit:
            fail(f"Daily submission limit reached ({context.daily_submissions}/{cfg.daily_limit}).")
        if context.employer_submissions_today >= cfg.per_employer_daily_limit:
            fail(
                "Employer daily submission limit reached "
                f"({context.employer_submissions_today}/{cfg.per_employer_daily_limit})."
            )
        if context.last_employer_submission_at is not None:
            last_employer = context.last_employer_submission_at
            if last_employer.tzinfo is None:
                last_employer = last_employer.replace(tzinfo=timezone.utc)
            elapsed = context.now - last_employer
            if elapsed < timedelta(days=cfg.per_employer_cooldown_days):
                fail(
                    f"Employer cooldown has not elapsed: {elapsed.days} days since the last submission "
                    f"(cooldown {cfg.per_employer_cooldown_days} days)."
                )
        if context.last_submission_at is not None:
            last_submission = context.last_submission_at
            if last_submission.tzinfo is None:
                last_submission = last_submission.replace(tzinfo=timezone.utc)
            elapsed_seconds = (context.now - last_submission).total_seconds()
            if elapsed_seconds < cfg.min_seconds_between_submissions:
                fail(
                    f"Minimum spacing between submissions is {cfg.min_seconds_between_submissions}s; "
                    f"only {elapsed_seconds:.0f}s elapsed."
                )
        reasons.append("Daily, employer, cooldown, and spacing checks evaluated.")

        # 10. Explicit authorization. In supervised mode the human is the
        # authorization; in selective mode an explicit opt-in is still required.
        if cfg.explicit_authorization_required and not context.explicit_authorization:
            review("Explicit authorization for this submission is missing.", "explicit_authorization")
        else:
            reasons.append("Explicit submission authorization is present.")

        if hard_fail:
            decision = PolicyDecision.DENIED
            eligible = False
            auto = False
            human = False
        elif reviews:
            decision = PolicyDecision.REVIEW_REQUIRED
            eligible = False
            auto = False
            human = True
        else:
            decision = PolicyDecision.ALLOWED
            eligible = True
            human = cfg.mode is SubmissionMode.SUPERVISED or not cfg.auto_submit_enabled
            auto = (
                cfg.mode is SubmissionMode.SELECTIVE_AUTO
                and cfg.auto_submit_enabled
                and context.explicit_authorization
            )
            if auto:
                human = False

        return SubmissionDecision(
            eligible=eligible,
            auto_submit_allowed=auto,
            requires_human_approval=human,
            decision=decision,
            reasons=tuple(reasons),
            required_reviews=tuple(reviews),
            policy_version=str(cfg.version),
            mode=cfg.mode,
        )
