-- Persisted job assessments and application preparation packages. Large
-- document contents remain in files/documents; packages store references.

CREATE TABLE IF NOT EXISTS job_assessments (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    candidate_version INTEGER NOT NULL,
    job_content_hash TEXT NOT NULL,
    technical_score REAL NOT NULL CHECK (technical_score >= 0 AND technical_score <= 100),
    career_score REAL NOT NULL CHECK (career_score >= 0 AND career_score <= 100),
    readiness_score REAL NOT NULL CHECK (readiness_score >= 0 AND readiness_score <= 100),
    overall_score REAL NOT NULL CHECK (overall_score >= 0 AND overall_score <= 100),
    immigration_status TEXT NOT NULL,
    recommendation TEXT NOT NULL,
    technical_explanation TEXT NOT NULL,
    career_explanation TEXT NOT NULL,
    readiness_explanation TEXT NOT NULL,
    immigration_explanation TEXT NOT NULL,
    supported_json TEXT NOT NULL DEFAULT '[]',
    missing_json TEXT NOT NULL DEFAULT '[]',
    missing_info_json TEXT NOT NULL DEFAULT '[]',
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    evaluation_source TEXT NOT NULL,
    model_name TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    cache_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_job_assessments_job ON job_assessments(job_id, candidate_id);

CREATE TABLE IF NOT EXISTS application_packages (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    application_id TEXT REFERENCES applications(id) ON DELETE SET NULL,
    assessment_id TEXT REFERENCES job_assessments(id) ON DELETE SET NULL,
    candidate_version INTEGER NOT NULL,
    job_content_hash TEXT NOT NULL,
    resume_document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    cover_document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('PREPARED', 'NEEDS_INFORMATION', 'FAILED')),
    missing_info_json TEXT NOT NULL DEFAULT '[]',
    policy_decision_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (job_id, candidate_id)
);
CREATE INDEX IF NOT EXISTS ix_application_packages_candidate ON application_packages(candidate_id);
