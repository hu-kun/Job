-- Dedup policy correction:
-- dedupe_key is now source:source_job_id, so separate sources that describe
-- the same employer/title/location remain traceable as distinct records.
-- Employer/title/location ambiguity is handled in Python (review flag), not
-- by a database merge.

UPDATE jobs
SET dedupe_key = source || ':' || source_job_id;
