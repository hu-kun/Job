-- Milestone 1 initial schema.
-- SQLite. All timestamps are ISO-8601 UTC strings.
-- Unknown immigration values are NULL, never 0/false.

CREATE TABLE IF NOT EXISTS candidate_profile (
    id TEXT PRIMARY KEY,
    version INTEGER NOT NULL CHECK (version >= 1),
    full_name TEXT NOT NULL,
    preferred_name TEXT,
    email TEXT NOT NULL,
    phone TEXT,
    current_country TEXT,
    current_city TEXT,
    linkedin_url TEXT,
    github_url TEXT,
    website_url TEXT,
    summary TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_candidate_profile_email
    ON candidate_profile (lower(email));

CREATE TABLE IF NOT EXISTS education (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    institution TEXT NOT NULL,
    degree TEXT,
    discipline TEXT,
    start_date TEXT,
    end_date TEXT,
    location TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'self_reported', 'verified')),
    evidence TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_education_candidate ON education(candidate_id);

CREATE TABLE IF NOT EXISTS employment_history (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    employer TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    start_date TEXT,
    end_date TEXT,
    is_current INTEGER NOT NULL DEFAULT 0 CHECK (is_current IN (0, 1)),
    summary TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'self_reported', 'verified')),
    evidence TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_employment_candidate ON employment_history(candidate_id);

CREATE TABLE IF NOT EXISTS achievements (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    employment_id TEXT REFERENCES employment_history(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    metric_value REAL,
    metric_unit TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'self_reported', 'verified')),
    evidence TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_achievements_candidate ON achievements(candidate_id);
CREATE INDEX IF NOT EXISTS ix_achievements_employment ON achievements(employment_id);

CREATE TABLE IF NOT EXISTS candidate_skills (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    category TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'self_reported', 'verified')),
    evidence TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (candidate_id, name)
);
CREATE INDEX IF NOT EXISTS ix_skills_candidate ON candidate_skills(candidate_id);

CREATE TABLE IF NOT EXISTS research_experience (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    institution TEXT NOT NULL,
    role TEXT NOT NULL,
    topic TEXT,
    start_date TEXT,
    end_date TEXT,
    description TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'self_reported', 'verified')),
    evidence TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_research_candidate ON research_experience(candidate_id);

CREATE TABLE IF NOT EXISTS career_preferences (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL UNIQUE REFERENCES candidate_profile(id) ON DELETE CASCADE,
    target_titles_json TEXT NOT NULL DEFAULT '[]',
    job_families_json TEXT NOT NULL DEFAULT '[]',
    preferred_countries_json TEXT NOT NULL DEFAULT '[]',
    preferred_cities_json TEXT NOT NULL DEFAULT '[]',
    work_arrangements_json TEXT NOT NULL DEFAULT '[]',
    employment_types_json TEXT NOT NULL DEFAULT '[]',
    seniority_targets_json TEXT NOT NULL DEFAULT '[]',
    industries_json TEXT NOT NULL DEFAULT '[]',
    excluded_employers_json TEXT NOT NULL DEFAULT '[]',
    salary_expectations_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS immigration_profiles (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    country_code TEXT NOT NULL CHECK (country_code IN ('CN', 'SG', 'US', 'CA', 'NL')),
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
CREATE INDEX IF NOT EXISTS ix_immigration_candidate ON immigration_profiles(candidate_id);

CREATE TABLE IF NOT EXISTS resumes (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_format TEXT NOT NULL CHECK (file_format IN ('pdf', 'docx', 'txt', 'md')),
    is_master INTEGER NOT NULL DEFAULT 0 CHECK (is_master IN (0, 1)),
    target_family TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'self_reported', 'verified')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_resumes_candidate ON resumes(candidate_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_resumes_master
    ON resumes(candidate_id) WHERE is_master = 1;

CREATE TABLE IF NOT EXISTS cover_letter_templates (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_format TEXT NOT NULL CHECK (file_format IN ('pdf', 'docx', 'txt', 'md')),
    target_family TEXT,
    verification_status TEXT NOT NULL DEFAULT 'unverified'
        CHECK (verification_status IN ('unverified', 'self_reported', 'verified')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_cover_templates_candidate
    ON cover_letter_templates(candidate_id);

CREATE TABLE IF NOT EXISTS verified_application_answers (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    question_key TEXT NOT NULL,
    question_text TEXT NOT NULL,
    answer_text TEXT,
    category TEXT NOT NULL CHECK (
        category IN ('identity', 'immigration', 'salary', 'criminal_history', 'demographic', 'other')
    ),
    verified INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0, 1)),
    review_required INTEGER NOT NULL DEFAULT 0 CHECK (review_required IN (0, 1)),
    evidence TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (candidate_id, question_key)
);
CREATE INDEX IF NOT EXISTS ix_answers_candidate ON verified_application_answers(candidate_id);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_job_id TEXT NOT NULL,
    employer TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    location_text TEXT NOT NULL,
    city TEXT,
    country_code TEXT CHECK (
        country_code IS NULL OR country_code IN ('CN', 'SG', 'US', 'CA', 'NL')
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
CREATE INDEX IF NOT EXISTS ix_jobs_employer ON jobs(employer);
CREATE INDEX IF NOT EXISTS ix_jobs_country ON jobs(country_code);
CREATE INDEX IF NOT EXISTS ix_jobs_open ON jobs(is_open, discovered_at);
CREATE INDEX IF NOT EXISTS ix_jobs_ats ON jobs(ats_platform);

CREATE TABLE IF NOT EXISTS job_scores (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    stage_a_passed INTEGER CHECK (stage_a_passed IS NULL OR stage_a_passed IN (0, 1)),
    stage_b_score REAL NOT NULL CHECK (stage_b_score >= 0 AND stage_b_score <= 100),
    subscores_json TEXT NOT NULL DEFAULT '{}',
    explanation TEXT NOT NULL,
    scoring_model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    scored_at TEXT NOT NULL,
    job_description_snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (job_id, scoring_model, prompt_version)
);
CREATE INDEX IF NOT EXISTS ix_job_scores_job ON job_scores(job_id);
CREATE INDEX IF NOT EXISTS ix_job_scores_score ON job_scores(stage_b_score);

CREATE TABLE IF NOT EXISTS employer_accounts (
    id TEXT PRIMARY KEY,
    employer_name TEXT NOT NULL,
    employer_domain TEXT NOT NULL,
    ats_platform TEXT NOT NULL,
    registration_status TEXT NOT NULL,
    account_email TEXT,
    verification_status TEXT,
    login_status TEXT,
    existing_account_detected INTEGER CHECK (
        existing_account_detected IS NULL OR existing_account_detected IN (0, 1)
    ),
    last_successful_login_at TEXT,
    -- A reference such as "macos-keychain:job-agent-gmail"; never a password.
    credential_reference TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (employer_domain, account_email)
);
CREATE INDEX IF NOT EXISTS ix_employer_accounts_ats ON employer_accounts(ats_platform);

CREATE TABLE IF NOT EXISTS applications (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (
        status IN (
            'discovered', 'screened', 'qualified', 'tailored', 'ready',
            'review_required', 'applying', 'submitted', 'acknowledged',
            'interviewing', 'offered', 'rejected', 'failed', 'withdrawn', 'closed'
        )
    ),
    application_url TEXT NOT NULL,
    ats_platform TEXT NOT NULL,
    resume_id TEXT REFERENCES resumes(id) ON DELETE SET NULL,
    submitted_at TEXT,
    confirmation_reference TEXT,
    confirmation_evidence_path TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (job_id, candidate_id)
);
CREATE INDEX IF NOT EXISTS ix_applications_status ON applications(status);
CREATE INDEX IF NOT EXISTS ix_applications_submitted ON applications(submitted_at);
CREATE INDEX IF NOT EXISTS ix_applications_job ON applications(job_id);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    application_id TEXT REFERENCES applications(id) ON DELETE CASCADE,
    job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
    candidate_id TEXT NOT NULL REFERENCES candidate_profile(id) ON DELETE CASCADE,
    resume_id TEXT REFERENCES resumes(id) ON DELETE SET NULL,
    document_type TEXT NOT NULL CHECK (document_type IN ('resume', 'cover_letter', 'answer', 'other')),
    version INTEGER NOT NULL CHECK (version >= 1),
    file_path TEXT NOT NULL,
    file_format TEXT NOT NULL CHECK (file_format IN ('pdf', 'docx', 'txt', 'md')),
    content_hash TEXT NOT NULL,
    validation_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (validation_status IN ('pending', 'passed', 'failed')),
    validation_report_json TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (application_id, document_type, version)
);
CREATE INDEX IF NOT EXISTS ix_documents_application ON documents(application_id);
CREATE INDEX IF NOT EXISTS ix_documents_job ON documents(job_id);

CREATE TABLE IF NOT EXISTS application_answers (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    question_key TEXT NOT NULL,
    question_text TEXT NOT NULL,
    answer_text TEXT,
    source TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0, 1)),
    policy_category TEXT NOT NULL DEFAULT 'other'
        CHECK (policy_category IN ('identity', 'immigration', 'salary', 'criminal_history', 'demographic', 'other')),
    review_required INTEGER NOT NULL DEFAULT 0 CHECK (review_required IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (application_id, question_key)
);
CREATE INDEX IF NOT EXISTS ix_answers_application ON application_answers(application_id);

CREATE TABLE IF NOT EXISTS emails (
    id TEXT PRIMARY KEY,
    gmail_message_id TEXT NOT NULL UNIQUE,
    thread_id TEXT,
    from_address TEXT NOT NULL,
    subject TEXT NOT NULL,
    received_at TEXT NOT NULL,
    snippet TEXT NOT NULL,
    category TEXT,
    application_id TEXT REFERENCES applications(id) ON DELETE SET NULL,
    employer_domain TEXT,
    processed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_emails_received ON emails(received_at);
CREATE INDEX IF NOT EXISTS ix_emails_application ON emails(application_id);

CREATE TABLE IF NOT EXISTS workflow_events (
    id TEXT PRIMARY KEY,
    application_id TEXT REFERENCES applications(id) ON DELETE CASCADE,
    job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    from_state TEXT,
    to_state TEXT,
    message TEXT,
    metadata_json TEXT,
    idempotency_key TEXT UNIQUE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_workflow_application ON workflow_events(application_id, created_at);
CREATE INDEX IF NOT EXISTS ix_workflow_job ON workflow_events(job_id, created_at);

CREATE TABLE IF NOT EXISTS submission_permissions (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    policy_version TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('allowed', 'denied', 'review_required')),
    mode TEXT NOT NULL CHECK (mode IN ('supervised', 'selective_auto')),
    reasons_json TEXT NOT NULL DEFAULT '[]',
    conditions_json TEXT NOT NULL DEFAULT '{}',
    decided_at TEXT NOT NULL,
    expires_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (application_id, policy_version)
);
CREATE INDEX IF NOT EXISTS ix_permissions_application ON submission_permissions(application_id);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE RESTRICT,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE RESTRICT,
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
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS ix_audit_application ON audit_logs(application_id, timestamp);
CREATE INDEX IF NOT EXISTS ix_audit_job ON audit_logs(job_id, timestamp);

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
