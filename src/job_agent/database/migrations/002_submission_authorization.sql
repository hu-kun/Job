-- QA P0 hardening: application/material versions, required answers, and
-- persistent human authorization metadata.

ALTER TABLE applications ADD COLUMN version INTEGER NOT NULL DEFAULT 1;

ALTER TABLE application_answers ADD COLUMN required INTEGER NOT NULL DEFAULT 1;

ALTER TABLE submission_permissions ADD COLUMN application_version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE submission_permissions ADD COLUMN document_versions_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE submission_permissions ADD COLUMN authorization_fingerprint TEXT;
ALTER TABLE submission_permissions ADD COLUMN human_approved INTEGER NOT NULL DEFAULT 0;
ALTER TABLE submission_permissions ADD COLUMN approved_by TEXT;
ALTER TABLE submission_permissions ADD COLUMN approval_source TEXT;
ALTER TABLE submission_permissions ADD COLUMN approval_at TEXT;
ALTER TABLE submission_permissions ADD COLUMN audit_ref TEXT;

CREATE INDEX IF NOT EXISTS ix_permissions_fingerprint
    ON submission_permissions(authorization_fingerprint);
