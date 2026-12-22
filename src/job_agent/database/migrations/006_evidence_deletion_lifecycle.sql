-- Durable evidence deletion intent and recovery state. The physical artifact
-- is deleted only after dependent facts/reports/documents are invalidated, and
-- never while another active evidence record references the same object.

CREATE TABLE IF NOT EXISTS evidence_deletions (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    evidence_id TEXT NOT NULL REFERENCES candidate_evidence(id) ON DELETE CASCADE,
    relative_path TEXT,
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('requested', 'invalidated', 'artifact_deleted', 'completed', 'failed')
    ),
    reason TEXT,
    actor TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    invalidated_at TEXT,
    artifact_deleted_at TEXT,
    completed_at TEXT,
    last_error TEXT,
    UNIQUE (candidate_id, evidence_id)
);
CREATE INDEX IF NOT EXISTS ix_evidence_deletions_status
    ON evidence_deletions(status, requested_at);
