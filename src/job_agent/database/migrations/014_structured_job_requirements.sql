-- Cache deterministic job requirement extraction by source hash and policy,
-- and retain the candidate-to-requirement analysis on each assessment.
ALTER TABLE job_assessments
    ADD COLUMN requirement_analysis_json TEXT NOT NULL DEFAULT '{}';

CREATE TABLE job_requirement_extractions (
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    source_hash TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    extraction_status TEXT NOT NULL CHECK (
        extraction_status IN ('EXTRACTED', 'INSUFFICIENT_REQUIREMENT_DATA')
    ),
    requirements_json TEXT NOT NULL DEFAULT '[]',
    extracted_at TEXT NOT NULL,
    PRIMARY KEY (job_id, source_hash, policy_version)
);

CREATE INDEX ix_job_requirement_extractions_job
    ON job_requirement_extractions(job_id, policy_version);
