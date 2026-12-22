-- Normalize legacy self_reported values to the canonical
-- USER_PROVIDED_UNVERIFIED storage value. UNKNOWN and CONFLICTED remain
-- fact-level states in validation reports, not record-level columns.

UPDATE education SET verification_status = 'unverified' WHERE verification_status = 'self_reported';
UPDATE employment_history SET verification_status = 'unverified' WHERE verification_status = 'self_reported';
UPDATE achievements SET verification_status = 'unverified' WHERE verification_status = 'self_reported';
UPDATE candidate_skills SET verification_status = 'unverified' WHERE verification_status = 'self_reported';
UPDATE research_experience SET verification_status = 'unverified' WHERE verification_status = 'self_reported';
UPDATE immigration_profiles SET verification_status = 'unverified' WHERE verification_status = 'self_reported';
UPDATE resumes SET verification_status = 'unverified' WHERE verification_status = 'self_reported';
UPDATE cover_letter_templates SET verification_status = 'unverified' WHERE verification_status = 'self_reported';
