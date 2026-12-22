-- Stable operation identifiers make repeated evidence-deletion recovery
-- idempotent and prevent duplicate logical audit events.

ALTER TABLE candidate_profile_versions ADD COLUMN operation_id TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_candidate_profile_versions_operation
    ON candidate_profile_versions(candidate_id, operation_id)
    WHERE operation_id IS NOT NULL;

ALTER TABLE evidence_deletions ADD COLUMN invalidation_version INTEGER;

ALTER TABLE audit_logs ADD COLUMN operation_id TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_audit_operation
    ON audit_logs(operation_id)
    WHERE operation_id IS NOT NULL;
