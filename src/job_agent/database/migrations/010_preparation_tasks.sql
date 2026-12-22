-- Minimal durable preparation queue. Tasks reference existing jobs,
-- candidates and applications by ID; no full candidate/job payloads are copied.

CREATE TABLE IF NOT EXISTS preparation_tasks (
    id TEXT PRIMARY KEY,
    task_type TEXT NOT NULL CHECK (
        task_type IN ('score_job', 'generate_documents', 'prepare_package')
    ),
    job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
    candidate_id TEXT REFERENCES candidate_profile(id) ON DELETE SET NULL,
    application_id TEXT REFERENCES applications(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (
        status IN ('PENDING', 'RUNNING', 'RETRY_WAIT', 'COMPLETED', 'FAILED', 'CANCELLED')
    ),
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    available_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    error_summary TEXT,
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_preparation_tasks_claim
    ON preparation_tasks(status, available_at, created_at);
CREATE INDEX IF NOT EXISTS ix_preparation_tasks_job
    ON preparation_tasks(job_id);
