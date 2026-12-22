"""Minimal SQLite-backed local preparation queue.

This is intentionally a single-process, sequential queue. It stores only task
metadata and result references, reuses existing preparation services, and does
not implement submission, browser, email or employer operations.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import hashlib
import json
import time
from typing import Any, Callable

from ..config import ProjectConfig
from ..database.connection import Database
from ..database.repositories import (
    ApplicationRepository,
    CandidateRepository,
    DocumentRepository,
    JobRepository,
    JobScoreRepository,
)
from ..applications.package import ApplicationPackageService
from ..candidate.provenance import EvidenceService
from ..documents import DocumentGenerationService, document_is_current
from ..evaluation.assessment import JobAssessmentService
from ..evaluation.interfaces import JobEvaluator
from ..models import (
    DocumentType,
    DocumentValidationStatus,
    Job,
    new_id,
)


class TaskType(str, Enum):
    SCORE_JOB = "score_job"
    GENERATE_DOCUMENTS = "generate_documents"
    PREPARE_PACKAGE = "prepare_package"


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    RETRY_WAIT = "RETRY_WAIT"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class PreparationError(RuntimeError):
    pass


class PreparationFatalError(PreparationError):
    """A task that cannot succeed without user/configuration intervention."""


class PreparationNotReady(PreparationFatalError):
    pass


class PreparationLimitReached(PreparationFatalError):
    pass


class PreparationIdempotencyConflict(PreparationError):
    pass


@dataclass(frozen=True)
class PreparationTask:
    id: str
    task_type: TaskType
    job_id: str | None
    candidate_id: str | None
    application_id: str | None
    status: TaskStatus
    idempotency_key: str
    payload_json: str
    payload_hash: str
    attempts: int
    max_attempts: int
    available_at: str
    started_at: str | None
    completed_at: str | None
    error_summary: str | None
    result_json: str | None
    created_at: str
    updated_at: str

    @property
    def payload(self) -> dict[str, Any]:
        value = json.loads(self.payload_json)
        return value if isinstance(value, dict) else {}

    @property
    def result(self) -> dict[str, Any] | None:
        return json.loads(self.result_json) if self.result_json else None


class PreparationTaskRepository:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _row_to_task(self, row) -> PreparationTask:
        return PreparationTask(
            id=row["id"],
            task_type=TaskType(row["task_type"]),
            job_id=row["job_id"],
            candidate_id=row["candidate_id"],
            application_id=row["application_id"],
            status=TaskStatus(row["status"]),
            idempotency_key=row["idempotency_key"],
            payload_json=row["payload_json"],
            payload_hash=row["payload_hash"],
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
            available_at=row["available_at"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            error_summary=row["error_summary"],
            result_json=row["result_json"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get(self, task_id: str) -> PreparationTask | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM preparation_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    def list(self, *, status: TaskStatus | None = None, limit: int = 100) -> list[PreparationTask]:
        with self.db.connect() as conn:
            if status is None:
                rows = conn.execute(
                    "SELECT * FROM preparation_tasks ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM preparation_tasks WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status.value, limit),
                ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def enqueue(
        self,
        *,
        task_type: TaskType,
        job_id: str | None,
        candidate_id: str | None,
        application_id: str | None,
        idempotency_key: str,
        payload: dict[str, Any],
        payload_hash: str,
        max_attempts: int = 3,
    ) -> PreparationTask:
        if not idempotency_key.strip():
            raise ValueError("A non-empty idempotency key is required.")
        if task_type not in {TaskType.SCORE_JOB, TaskType.GENERATE_DOCUMENTS, TaskType.PREPARE_PACKAGE}:
            raise ValueError("Unsupported preparation task type.")
        now = self._now()
        payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        with self.db.transaction(immediate=True) as conn:
            existing = conn.execute(
                "SELECT * FROM preparation_tasks WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                task = self._row_to_task(existing)
                if task.payload_hash != payload_hash:
                    raise PreparationIdempotencyConflict(
                        "The idempotency key is already used with different task input."
                    )
                return task
            task_id = new_id("prep_task")
            conn.execute(
                """
                INSERT INTO preparation_tasks (
                    id, task_type, job_id, candidate_id, application_id, status,
                    idempotency_key, payload_json, payload_hash, attempts,
                    max_attempts, available_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    task_id, task_type.value, job_id, candidate_id, application_id,
                    idempotency_key, payload_json, payload_hash, max(1, max_attempts),
                    now, now, now,
                ),
            )
            row = conn.execute("SELECT * FROM preparation_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_task(row)

    def promote_retries(self) -> int:
        now = self._now()
        with self.db.transaction(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE preparation_tasks
                SET status = 'PENDING', updated_at = ?
                WHERE status = 'RETRY_WAIT' AND available_at <= ?
                """,
                (now, now),
            )
            return int(cursor.rowcount)

    def claim_next(self) -> PreparationTask | None:
        now = self._now()
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                UPDATE preparation_tasks
                SET status = 'PENDING', updated_at = ?
                WHERE status = 'RETRY_WAIT' AND available_at <= ?
                """,
                (now, now),
            )
            row = conn.execute(
                """
                SELECT * FROM preparation_tasks
                WHERE status = 'PENDING' AND available_at <= ?
                ORDER BY created_at, rowid
                LIMIT 1
                """,
                (now,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE preparation_tasks
                SET status = 'RUNNING', attempts = attempts + 1,
                    started_at = ?, updated_at = ?
                WHERE id = ? AND status = 'PENDING'
                """,
                (now, now, row["id"]),
            )
            claimed = conn.execute(
                "SELECT * FROM preparation_tasks WHERE id = ?", (row["id"],)
            ).fetchone()
        return self._row_to_task(claimed)

    def complete(self, task_id: str, result: dict[str, Any]) -> None:
        now = self._now()
        with self.db.transaction(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE preparation_tasks
                SET status = 'COMPLETED', result_json = ?, error_summary = NULL,
                    completed_at = ?, updated_at = ?
                WHERE id = ? AND status = 'RUNNING'
                """,
                (json.dumps(result, sort_keys=True, ensure_ascii=False), now, now, task_id),
            )
            if cursor.rowcount != 1:
                raise PreparationError("Task is not RUNNING and cannot be completed.")

    def fail(self, task_id: str, error_summary: str, *, permanent: bool = False) -> None:
        error_summary = (error_summary or "Task failed")[:500]
        now = self._now()
        with self.db.transaction(immediate=True) as conn:
            row = conn.execute(
                "SELECT attempts, max_attempts FROM preparation_tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                raise PreparationError("Unknown preparation task.")
            if permanent or int(row["attempts"]) >= int(row["max_attempts"]):
                conn.execute(
                    "UPDATE preparation_tasks SET status = 'FAILED', error_summary = ?, updated_at = ? WHERE id = ?",
                    (error_summary, now, task_id),
                )
                return
            delay = min(300, 30 * (2 ** max(0, int(row["attempts"]) - 1)))
            available = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            conn.execute(
                """
                UPDATE preparation_tasks
                SET status = 'RETRY_WAIT', error_summary = ?, available_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (error_summary, available, now, task_id),
            )

    def recover_running(self) -> int:
        now = self._now()
        with self.db.transaction(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE preparation_tasks
                SET status = 'PENDING', started_at = NULL,
                    error_summary = 'Recovered after worker interruption', updated_at = ?
                WHERE status = 'RUNNING'
                """,
                (now,),
            )
            return int(cursor.rowcount)

    def cancel(self, task_id: str) -> PreparationTask:
        now = self._now()
        with self.db.transaction(immediate=True) as conn:
            row = conn.execute(
                "SELECT * FROM preparation_tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise PreparationError("Unknown preparation task.")
            if TaskStatus(row["status"]) not in {TaskStatus.PENDING, TaskStatus.RETRY_WAIT}:
                raise PreparationError("Only pending or retry-wait tasks can be cancelled.")
            conn.execute(
                "UPDATE preparation_tasks SET status = 'CANCELLED', updated_at = ? WHERE id = ?",
                (now, task_id),
            )
            updated = conn.execute(
                "SELECT * FROM preparation_tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return self._row_to_task(updated)


class PreparationService:
    def __init__(
        self,
        db: Database,
        config: ProjectConfig,
        *,
        evaluator: JobEvaluator | None = None,
        output_dir: str | None = None,
    ):
        self.db = db
        self.config = config
        self.evaluator = evaluator
        self.jobs = JobRepository(db)
        self.candidates = CandidateRepository(db)
        self.applications = ApplicationRepository(db)
        self.scores = JobScoreRepository(db)
        self.documents = DocumentRepository(db)
        self.output_dir = output_dir or str(config.settings.paths.generated_dir)
        self.repository = PreparationTaskRepository(db)

    def enqueue(
        self,
        task_type: TaskType | str,
        *,
        job_id: str,
        candidate_id: str,
        application_id: str | None = None,
        max_attempts: int = 3,
    ) -> PreparationTask:
        try:
            task_type = TaskType(task_type)
        except ValueError:
            raise ValueError("Task type must be score_job, generate_documents or prepare_package.") from None
        if task_type not in {TaskType.SCORE_JOB, TaskType.GENERATE_DOCUMENTS, TaskType.PREPARE_PACKAGE}:
            raise ValueError("Submission task types are not permitted.")
        job = self.jobs.get(job_id)
        candidate = self.candidates.get(candidate_id)
        if job is None:
            raise PreparationError(f"Unknown job: {job_id}")
        if candidate is None:
            raise PreparationError(f"Unknown candidate: {candidate_id}")
        if task_type is TaskType.GENERATE_DOCUMENTS:
            if not application_id:
                raise PreparationError("generate_documents requires an application_id.")
            application = self.applications.get(application_id)
            if application is None or application.candidate_id != candidate_id or application.job_id != job_id:
                raise PreparationError("Application does not belong to the requested job/candidate.")
        payload = {
            "task_type": task_type.value,
            "job_id": job.id,
            "candidate_id": candidate.id,
            "candidate_version": candidate.version,
            "job_content_hash": _job_content_hash(job),
            "application_id": application_id,
            "policy_version": self.config.submission_policy.version,
            "generation_version": "docgen-v1",
        }
        payload_hash = _payload_hash(payload)
        key = hashlib.sha256(f"prep|{payload_hash}".encode("utf-8")).hexdigest()
        return self.repository.enqueue(
            task_type=task_type,
            job_id=job.id,
            candidate_id=candidate.id,
            application_id=application_id,
            idempotency_key=key,
            payload=payload,
            payload_hash=payload_hash,
            max_attempts=max_attempts,
        )

    def dispatch(self, task: PreparationTask) -> dict[str, Any]:
        if task.task_type is TaskType.SCORE_JOB:
            return self._score_job(task)
        if task.task_type is TaskType.GENERATE_DOCUMENTS:
            return self._generate_documents(task)
        if task.task_type is TaskType.PREPARE_PACKAGE:
            return self._prepare_package(task)
        raise PreparationFatalError("Unsupported preparation task type.")

    def _score_job(self, task: PreparationTask) -> dict[str, Any]:
        assessment = JobAssessmentService(
            self.db, self.config, evaluator=self.evaluator
        ).assess(task.candidate_id or "", task.job_id or "")
        return {"status": "assessed", "assessment": assessment.as_dict()}

    def _generate_documents(self, task: PreparationTask) -> dict[str, Any]:
        application = self.applications.get(task.application_id or "")
        candidate = self.candidates.get(task.candidate_id or "")
        job = self.jobs.get(task.job_id or "")
        if application is None or candidate is None or job is None:
            raise PreparationFatalError("Application, job or candidate no longer exists.")
        existing = self.documents.list_for_application(application.id)
        latest: dict[DocumentType, Any] = {}
        for document in existing:
            current = latest.get(document.document_type)
            if current is None or document.version > current.version:
                latest[document.document_type] = document
        evidence_service = EvidenceService(self.db, self.config.settings.paths.evidence_dir, private_root=self.config.settings.paths.private_dir)
        valid = {
            document_type: document
            for document_type, document in latest.items()
            if document_is_current(document, candidate, job, evidence_service)
        }
        generated: list[dict[str, Any]] = []
        generator = DocumentGenerationService(
            self.output_dir,
            self.documents,
            evidence_service=evidence_service,
        )
        for document_type in (DocumentType.RESUME, DocumentType.COVER_LETTER):
            if document_type in valid:
                generated.append({
                    "document_type": document_type.value,
                    "id": valid[document_type].id,
                    "version": valid[document_type].version,
                    "reused": True,
                })
                continue
            try:
                if document_type is DocumentType.RESUME:
                    result = generator.generate_resume(candidate, job, application_id=application.id)
                else:
                    result = generator.generate_cover_letter(candidate, job, application_id=application.id)
            except Exception as exc:
                raise PreparationFatalError(f"Document generation failed: {type(exc).__name__}") from None
            generated.append({
                "document_type": document_type.value,
                "version": result.version,
                "pdf_path": result.pdf_path,
                "docx_path": result.docx_path,
                "reused": False,
            })
        return {"status": "completed", "documents": generated}

    def _prepare_package(self, task: PreparationTask) -> dict[str, Any]:
        self._check_monthly_limit()
        service = ApplicationPackageService(
            self.db, self.config, evaluator=self.evaluator, output_dir=self.output_dir
        )
        try:
            package = service.prepare(task.candidate_id or "", task.job_id or "")
        except Exception as exc:
            raise PreparationFatalError(f"Package preparation failed: {type(exc).__name__}") from None
        assessment = JobAssessmentService(
            self.db, self.config, evaluator=self.evaluator
        ).assess(task.candidate_id or "", task.job_id or "")
        job = self.jobs.get(task.job_id or "")
        return {"status": package.status.lower(), "package": package.as_dict(assessment, job)}

    def _check_monthly_limit(self) -> None:
        now = datetime.now(timezone.utc)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
        submitted = self.applications.count_submitted_between(
            month_start.isoformat(), next_month.isoformat()
        )
        if submitted >= self.config.submission_policy.monthly_limit:
            raise PreparationLimitReached(
                f"Monthly submission maximum ({self.config.submission_policy.monthly_limit}) is reached; "
                "no further application package preparation is performed."
            )


class PreparationWorker:
    def __init__(
        self,
        service: PreparationService,
        *,
        poll_interval: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.service = service
        self.repository = service.repository
        self.poll_interval = max(0.05, poll_interval)
        self.sleep = sleep
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run_once(self) -> bool:
        task = self.repository.claim_next()
        if task is None:
            return False
        try:
            result = self.service.dispatch(task)
        except PreparationFatalError as exc:
            self.repository.fail(task.id, str(exc), permanent=True)
        except Exception as exc:
            self.repository.fail(task.id, f"{type(exc).__name__}: {exc}")
        else:
            self.repository.complete(task.id, result)
        return True

    def run(self) -> int:
        self.repository.recover_running()
        processed = 0
        while not self._stop:
            if self.run_once():
                processed += 1
            else:
                self.sleep(self.poll_interval)
        return processed


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _job_content_hash(job: Job) -> str:
    return hashlib.sha256(_canonical({
        "id": job.id,
        "employer": job.employer,
        "title": job.title,
        "description": job.description,
        "location_text": job.location_text,
        "country_code": job.country_code.value if job.country_code else None,
        "employment_type": job.employment_type.value,
        "work_arrangement": job.work_arrangement.value,
        "seniority": job.seniority,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "salary_period": job.salary_period,
        "required_qualifications": list(job.required_qualifications),
        "apply_url": job.apply_url,
        "ats_platform": job.ats_platform,
        "is_open": job.is_open,
    }).encode("utf-8")).hexdigest()
