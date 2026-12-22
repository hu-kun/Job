ALTER TABLE jobs ADD COLUMN source_board TEXT;
ALTER TABLE jobs ADD COLUMN stale_at TEXT;
CREATE INDEX IF NOT EXISTS ix_jobs_reconciliation_scope
    ON jobs(source, source_board, country_code, is_open);
