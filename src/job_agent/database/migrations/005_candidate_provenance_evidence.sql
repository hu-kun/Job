-- Candidate provenance, evidence artifacts, immutable profile versions and
-- persisted validation reports. Evidence payloads live outside SQLite; this
-- schema stores only content-addressed references and metadata.

CREATE TABLE IF NOT EXISTS candidate_profile_versions (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    version INTEGER NOT NULL CHECK (version >= 1),
    snapshot_json TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL,
    reason TEXT,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (candidate_id, version)
);
CREATE INDEX IF NOT EXISTS ix_candidate_profile_versions_candidate
    ON candidate_profile_versions(candidate_id, version);

CREATE TABLE IF NOT EXISTS candidate_evidence (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    evidence_type TEXT NOT NULL CHECK (
        evidence_type IN ('stored_artifact', 'external_url', 'free_text_reference')
    ),
    source_label TEXT,
    relative_path TEXT,
    content_hash TEXT NOT NULL,
    mime_type TEXT,
    size_bytes INTEGER,
    reference_value TEXT,
    captured_at TEXT NOT NULL,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (candidate_id, content_hash, evidence_type)
);
CREATE INDEX IF NOT EXISTS ix_candidate_evidence_candidate
    ON candidate_evidence(candidate_id, created_at);
CREATE INDEX IF NOT EXISTS ix_candidate_evidence_hash
    ON candidate_evidence(content_hash);

CREATE TABLE IF NOT EXISTS candidate_evidence_links (
    id TEXT PRIMARY KEY,
    evidence_id TEXT NOT NULL REFERENCES candidate_evidence(id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    record_type TEXT NOT NULL,
    record_id TEXT NOT NULL,
    fact_key TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (evidence_id, record_type, record_id, fact_key)
);
CREATE INDEX IF NOT EXISTS ix_candidate_evidence_links_candidate
    ON candidate_evidence_links(candidate_id, record_type, record_id);

CREATE TABLE IF NOT EXISTS candidate_validation_reports (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    candidate_version INTEGER NOT NULL,
    validator_version TEXT NOT NULL,
    report_json TEXT NOT NULL,
    passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
    invalidated_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_candidate_validation_reports_candidate
    ON candidate_validation_reports(candidate_id, candidate_version);
