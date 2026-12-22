-- Field-level evidence review. A link with fact_key set identifies one
-- claim-bearing field; reviewed_at/reviewed_by record explicit human review.
-- Existing links with empty fact_key remain record-level legacy links.

ALTER TABLE candidate_evidence_links ADD COLUMN reviewed_at TEXT;
ALTER TABLE candidate_evidence_links ADD COLUMN reviewed_by TEXT;

CREATE INDEX IF NOT EXISTS ix_candidate_evidence_links_field
    ON candidate_evidence_links(candidate_id, record_type, record_id, fact_key);
