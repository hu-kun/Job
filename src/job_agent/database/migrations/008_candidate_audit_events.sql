-- Extend the existing append-only audit chain with candidate-scoped events.
-- Existing application/job audit hashes remain unchanged because candidate_id
-- gets payload_version 1 and hashes candidate_id. Legacy rows keep version 0.

DROP TRIGGER IF EXISTS audit_logs_no_update;
DROP TRIGGER IF EXISTS audit_logs_no_delete;
DROP INDEX IF EXISTS ix_audit_application;
DROP INDEX IF EXISTS ix_audit_job;

ALTER TABLE audit_logs RENAME TO audit_logs_legacy;

CREATE TABLE audit_logs (
    id TEXT PRIMARY KEY,
    application_id TEXT REFERENCES applications(id) ON DELETE RESTRICT,
    job_id TEXT REFERENCES jobs(id) ON DELETE RESTRICT,
    candidate_id TEXT,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    candidate_profile_version INTEGER NOT NULL,
    document_versions_json TEXT NOT NULL DEFAULT '{}',
    answers_json TEXT NOT NULL DEFAULT '{}',
    policy_decision_json TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL,
    previous_hash TEXT,
    record_hash TEXT NOT NULL UNIQUE,
    confirmation_evidence TEXT,
    payload_version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

INSERT INTO audit_logs (
    id, application_id, job_id, candidate_id, event_type, actor,
    candidate_profile_version, document_versions_json, answers_json,
    policy_decision_json, timestamp, previous_hash, record_hash,
    confirmation_evidence, payload_version, created_at
)
SELECT
    id, application_id, job_id, NULL, event_type, actor,
    candidate_profile_version, document_versions_json, answers_json,
    policy_decision_json, timestamp, previous_hash, record_hash,
    confirmation_evidence, 0, created_at
FROM audit_logs_legacy;

DROP TABLE audit_logs_legacy;

CREATE INDEX IF NOT EXISTS ix_audit_application ON audit_logs(application_id, timestamp);
CREATE INDEX IF NOT EXISTS ix_audit_job ON audit_logs(job_id, timestamp);
CREATE INDEX IF NOT EXISTS ix_audit_candidate ON audit_logs(candidate_id, timestamp);

CREATE TRIGGER IF NOT EXISTS audit_logs_no_update
BEFORE UPDATE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_logs_no_delete
BEFORE DELETE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only');
END;
