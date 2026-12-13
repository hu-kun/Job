-- Candidate fact integrity: allow legitimate concurrent employment records to
-- be marked explicitly. Unmarked overlapping roles are flagged for review.
ALTER TABLE employment_history
    ADD COLUMN allows_concurrent INTEGER NOT NULL DEFAULT 0;
