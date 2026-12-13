"""Test doubles for external services and missing production adapters.

These fakes are intentionally test-only. They do not represent implemented
production integrations. Contract tests use them to verify the repository's
interfaces and safety boundaries.
"""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
from typing import Any

from job_agent.config import MarketsConfig
from job_agent.discovery import JobNormalizer
from job_agent.documents import DocumentClaim, DocumentValidationService
from job_agent.models import (
    CandidateProfile,
    DocumentFormat,
    DocumentRecord,
    DocumentType,
    DocumentValidationStatus,
    EmailRecord,
    Job,
    JobScore,
    Market,
    VerificationStatus,
    new_id,
    utc_now,
)


class FakeDeepSeekTransport:
    """Mock DeepSeek HTTP transport with a fixed JSON content response."""

    def __init__(self, content: str):
        self.content = content
        self.calls: list[dict[str, Any]] = []

    def post_json(self, url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.calls.append({"url": url, "headers": headers, "payload": payload, "timeout": timeout})
        return {"choices": [{"message": {"content": self.content}}]}


class MockOpenApplyClient:
    """Mock implementation of the OpenApply MCP contract."""

    def __init__(self, jobs: list[Job]):
        self.jobs = list(jobs)
        self.saved_packs: list[tuple[str, dict[str, Any]]] = []
        self.closed = False

    def search_jobs(self, query: str, location: str | None = None, limit: int = 50) -> list[Job]:
        query_lower = query.lower()
        results = []
        for job in self.jobs:
            haystack = f"{job.title} {job.employer} {job.description} {job.location_text}".lower()
            if query_lower and query_lower not in haystack:
                continue
            if location and location.lower() not in job.location_text.lower():
                continue
            results.append(job)
        return results[:limit]

    def get_job(self, job_id: str) -> Job | None:
        return next((job for job in self.jobs if job.id == job_id), None)

    def save_application_pack(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.saved_packs.append((job_id, payload))
        return {"saved": True, "job_id": job_id, "warnings": []}

    def close(self) -> None:
        self.closed = True


class MockGmailClient:
    """Read-only Gmail contract mock; no send/delete methods exist."""

    def __init__(self, messages: list[EmailRecord]):
        self.messages = list(messages)

    def list_recent_messages(self, query: str, max_results: int = 50) -> list[EmailRecord]:
        return self.messages[:max_results]

    def classify_message(self, message: EmailRecord) -> EmailRecord:
        subject = message.subject.lower()
        snippet = message.snippet.lower()
        text = f"{subject} {snippet}"
        if "verify" in text or "verification" in text:
            category = "verification"
        elif "code" in text or "otp" in text:
            category = "otp"
        elif "interview" in text:
            category = "interview"
        elif "unfortunately" in text or "not moving forward" in text or "reject" in text:
            category = "rejection"
        elif "offer" in text:
            category = "offer"
        elif "received" in text or "confirmation" in text or "application" in text:
            category = "confirmation"
        else:
            category = "unknown"
        return replace(message, category=category, processed_at=utc_now())

    def verify_sender(self, message: EmailRecord, expected_domain: str) -> bool:
        domain = message.from_address.split("@")[-1].lower()
        return domain == expected_domain.lower()


class CaptchaBrowser:
    """Browser contract double representing a CAPTCHA wall."""

    def login(self, employer_domain: str) -> bool:
        return True

    def inspect_application_form(self, job: Job) -> dict[str, Any]:
        return {"job_id": job.id, "fields": [], "captcha": True}

    def fill_application_form(self, job: Job, answers: dict[str, str], documents: dict[str, str]) -> dict[str, Any]:
        return {"job_id": job.id, "filled": 0, "captcha": True, "submitted": False}

    def capture_screenshot(self, job: Job, path: str) -> str:
        return path

    def prepare_submission(self, job: Job) -> dict[str, Any]:
        return {"outcome": "captcha", "submitted": False}

    def detect_confirmation(self, job: Job) -> bool:
        return False


class FailingBrowser(CaptchaBrowser):
    """Browser contract double representing a failed/broken form."""

    def prepare_submission(self, job: Job) -> dict[str, Any]:
        return {"outcome": "failed", "submitted": False}


class DeterministicEvaluator:
    """Fake evaluator for integration tests. Never calls an external model."""

    model_name = "qa-deterministic-evaluator"
    prompt_version = "qa-evaluator-v1"

    def __init__(self, scores: dict[str, float] | None = None, default_score: float = 88.0):
        self.scores = scores or {}
        self.default_score = default_score
        self.calls: list[str] = []

    def evaluate(self, job: Job, candidate: CandidateProfile) -> JobScore:
        self.calls.append(job.id)
        score = self.scores.get(job.id, self.default_score)
        subscores = {
            "technical_skills": score,
            "role_responsibilities": score,
            "seniority_career": score,
            "compensation": score,
            "location_work_arrangement": score,
            "industry_company": score,
        }
        return JobScore(
            job_id=job.id,
            stage_b_score=score,
            subscores=subscores,
            explanation=f"QA deterministic score for {job.title} at {job.employer}.",
            scoring_model=self.model_name,
            prompt_version=self.prompt_version,
            scored_at=utc_now(),
            job_description_snapshot=job.description,
        )


class SyntheticDocumentGenerator:
    """Test-only document generator.

    This exists to exercise the application-preparation pipeline while the
    production document generator (Milestone 4) is unimplemented. It writes a
    deterministic markdown file from verified candidate facts.
    """

    def generate_resume(self, candidate: CandidateProfile, job: Job, output_dir: Path) -> DocumentRecord:
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / f"qa-resume-{job.id.replace(':', '_')}.md"
        lines = [
            f"# {candidate.identity.full_name} (synthetic QA document)",
            "",
            f"Target role: {job.title} at {job.employer}",
            "",
            "## Verified experience",
        ]
        claims: list[DocumentClaim] = []
        for item in candidate.employment:
            if item.verification_status is VerificationStatus.VERIFIED:
                lines.append(f"- {item.title} at {item.employer} ({item.start_date} to {item.end_date or 'Present'})")
                claims.extend([
                    DocumentClaim(f"{item.id}-employer", "employer", item.employer, item.id),
                    DocumentClaim(f"{item.id}-title", "title", item.title, item.id),
                    DocumentClaim(
                        f"{item.id}-dates",
                        "date_range",
                        f"{item.start_date} to {item.end_date or 'Present'}",
                        item.id,
                    ),
                ])
        lines.append("")
        lines.append("## Verified achievements")
        for item in candidate.achievements:
            if item.verification_status is VerificationStatus.VERIFIED:
                lines.append(f"- {item.description} [{item.evidence}]")
                claims.append(
                    DocumentClaim(f"{item.id}-achievement", "achievement", item.description, item.id)
                )
        text = "\n".join(lines) + "\n"
        path.write_text(text, encoding="utf-8")
        return self._record(candidate, job, path, text, DocumentType.RESUME, claims)

    def generate_cover_letter(self, candidate: CandidateProfile, job: Job, output_dir: Path) -> DocumentRecord:
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir / f"qa-cover-{job.id.replace(':', '_')}.md"
        achievement = next(
            (
                item for item in candidate.achievements
                if item.verification_status is VerificationStatus.VERIFIED
            ),
            None,
        )
        proof = achievement.description if achievement else "Verified experience is listed in the attached resume."
        text = (
            f"Dear {job.employer} Hiring Team,\n\n"
            f"I am applying for the {job.title} role. {proof}\n\n"
            "Sincerely,\n"
            f"{candidate.identity.full_name}\n"
        )
        path.write_text(text, encoding="utf-8")
        claims = (
            [DocumentClaim(f"{achievement.id}-achievement", "achievement", achievement.description, achievement.id)]
            if achievement
            else []
        )
        return self._record(candidate, job, path, text, DocumentType.COVER_LETTER, claims)

    def generate_answers(
        self, candidate: CandidateProfile, job: Job, questions: dict[str, str]
    ) -> dict[str, str]:
        return {
            key: answer.answer_text
            for key, answer in (
                (answer.question_text, answer) for answer in candidate.verified_answers
            )
            if answer.verified and not answer.review_required and answer.answer_text
        }

    def _record(
        self,
        candidate: CandidateProfile,
        job: Job,
        path: Path,
        text: str,
        document_type: DocumentType,
        claims: list[DocumentClaim],
    ) -> DocumentRecord:
        content = path.read_bytes()
        validation = DocumentValidationService()
        report = validation.validate(
            text,
            claims,
            candidate,
            candidate_version=candidate.version,
            job_id=job.id,
        )
        return DocumentRecord(
            id=new_id("doc"),
            candidate_id=candidate.id,
            job_id=job.id,
            document_type=document_type,
            version=1,
            file_path=str(path),
            file_format=DocumentFormat.MD,
            content_hash=hashlib.sha256(content).hexdigest(),
            validation_status=(
                DocumentValidationStatus.PASSED
                if report.passed
                else DocumentValidationStatus.FAILED
            ),
            validation_report=report.as_dict(),
        )

class RawDiscoverySource:
    """Test-only raw discovery source used to exercise normalization."""

    def __init__(self, name: str, raw_jobs: list[dict[str, Any]], markets: MarketsConfig):
        self.name = name
        self.raw_jobs = raw_jobs
        self.normalizer = JobNormalizer(markets)

    def discover(self) -> list[Job]:
        return [
            self.normalizer.normalize_job(
                raw,
                source=self.name,
                ats_platform=raw.get("ats_platform"),
            )
            for raw in self.raw_jobs
        ]
