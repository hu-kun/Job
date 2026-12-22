-- Add Hong Kong (HK) to the constrained market columns.
--
-- SQLite cannot alter a CHECK constraint in place. Rebuild the two affected
-- tables while preserving all rows, constraints, and indexes. This migration is
-- intentionally not applied to the user's database by the onboarding scripts.

PRAGMA foreign_keys = OFF;

CREATE TABLE immigration_profiles_new (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    country_code TEXT NOT NULL CHECK (country_code IN ('CN', 'SG', 'HK', 'US', 'CA', 'NL')),
    citizenship_country TEXT,
    current_residence_country TEXT,
    residence_status TEXT,
    work_authorization_status TEXT CHECK (
        work_authorization_status IS NULL OR work_authorization_status IN (
            'citizen', 'permanent_resident', 'temporary_work_authorized',
            'requires_sponsorship', 'not_authorized', 'unknown'
        )
    ),
    work_permit_eligibility TEXT CHECK (
        work_permit_eligibility IS NULL OR work_permit_eligibility IN (
            'eligible', 'not_eligible', 'unknown'
        )
    ),
    requires_employer_sponsorship INTEGER CHECK (
        requires_employer_sponsorship IS NULL OR requires_employer_sponsorship IN (0, 1)
    ),
    existing_work_permit_type TEXT,
    existing_work_permit_expiry TEXT,
    employer_sponsorship_available INTEGER CHECK (
        employer_sponsorship_available IS NULL OR employer_sponsorship_available IN (0, 1)
    ),
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'self_reported', 'verified')),
    evidence TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (candidate_id, country_code)
);
INSERT INTO immigration_profiles_new
    SELECT * FROM immigration_profiles;
DROP TABLE immigration_profiles;
ALTER TABLE immigration_profiles_new RENAME TO immigration_profiles;
CREATE INDEX IF NOT EXISTS ix_immigration_candidate ON immigration_profiles(candidate_id);

CREATE TABLE jobs_new (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_job_id TEXT NOT NULL,
    employer TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    location_text TEXT NOT NULL,
    city TEXT,
    country_code TEXT CHECK (
        country_code IS NULL OR country_code IN ('CN', 'SG', 'HK', 'US', 'CA', 'NL')
    ),
    employment_type TEXT NOT NULL DEFAULT 'unknown' CHECK (
        employment_type IN ('full_time', 'part_time', 'contract', 'temporary', 'internship', 'unknown')
    ),
    work_arrangement TEXT NOT NULL DEFAULT 'unknown' CHECK (
        work_arrangement IN ('onsite', 'hybrid', 'remote', 'unknown')
    ),
    seniority TEXT,
    salary_min REAL,
    salary_max REAL,
    salary_currency TEXT,
    salary_period TEXT CHECK (
        salary_period IS NULL OR salary_period IN ('month', 'year', 'hour', 'unknown')
    ),
    apply_url TEXT NOT NULL,
    posting_url TEXT,
    ats_platform TEXT NOT NULL,
    required_qualifications_json TEXT NOT NULL DEFAULT '[]',
    posted_at TEXT,
    discovered_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    is_open INTEGER NOT NULL DEFAULT 1 CHECK (is_open IN (0, 1)),
    employer_sponsors_visa INTEGER CHECK (
        employer_sponsors_visa IS NULL OR employer_sponsors_visa IN (0, 1)
    ),
    dedupe_key TEXT NOT NULL,
    raw_json TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (source, source_job_id),
    UNIQUE (apply_url),
    UNIQUE (dedupe_key)
);
INSERT INTO jobs_new
    SELECT * FROM jobs;
DROP TABLE jobs;
ALTER TABLE jobs_new RENAME TO jobs;
CREATE INDEX IF NOT EXISTS ix_jobs_employer ON jobs(employer);
CREATE INDEX IF NOT EXISTS ix_jobs_country ON jobs(country_code);
CREATE INDEX IF NOT EXISTS ix_jobs_open ON jobs(is_open, discovered_at);
CREATE INDEX IF NOT EXISTS ix_jobs_ats ON jobs(ats_platform);

PRAGMA foreign_keys = ON;
