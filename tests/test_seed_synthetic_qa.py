from __future__ import annotations

from dataclasses import replace
import unittest

from job_agent.config import load_project_config
from job_agent.database import CandidateRepository, JobRepository, JobScoreRepository
from job_agent.fixtures import load_jobs
from job_agent.main import seed_synthetic_fixtures
from tests.support import ROOT, temporary_database


class SyntheticSeederTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db_context = temporary_database()
        self.db = self.db_context.__enter__()
        self.config = load_project_config(ROOT)
        self.fixture_job = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")[0]

    def tearDown(self) -> None:
        self.db_context.__exit__(None, None, None)

    def test_first_seed_and_repeated_seed_are_idempotent(self) -> None:
        first = seed_synthetic_fixtures(self.db, self.config)
        self.assertEqual(first["candidate"], "inserted")
        self.assertEqual(first["jobs_inserted"], 12)
        self.assertEqual(first["jobs_updated"], 0)
        self.assertEqual(first["jobs_skipped"], 0)
        self.assertGreater(first["scores_inserted"], 0)
        candidate_before = CandidateRepository(self.db).get("cand_synthetic_001")

        second = seed_synthetic_fixtures(self.db, self.config)
        self.assertEqual(second["candidate"], "skipped")
        self.assertEqual(second["jobs_inserted"], 0)
        self.assertEqual(second["jobs_updated"], 0)
        self.assertEqual(second["jobs_skipped"], 12)
        self.assertEqual(second["scores_inserted"], 0)
        self.assertEqual(second["scores_updated"], 0)
        self.assertGreater(second["scores_skipped"], 0)
        candidate_after = CandidateRepository(self.db).get("cand_synthetic_001")
        self.assertEqual(candidate_after.version, candidate_before.version)

    def test_existing_fixture_job_with_changed_dedupe_fields_is_updated(self) -> None:
        seed_synthetic_fixtures(self.db, self.config)
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE jobs SET source = 'other', source_job_id = 'other-1',
                    apply_url = 'https://unrelated.example.test/job', dedupe_key = 'other:other-1'
                WHERE id = ?
                """,
                (self.fixture_job.id,),
            )
        result = seed_synthetic_fixtures(self.db, self.config)
        self.assertEqual(result["jobs_updated"], 1)
        reloaded = JobRepository(self.db).get(self.fixture_job.id)
        self.assertEqual(reloaded.source, self.fixture_job.source)
        self.assertEqual(reloaded.apply_url, self.fixture_job.apply_url)

    def test_deduplicated_fixture_row_is_recognized_without_duplicate(self) -> None:
        jobs = load_jobs(ROOT / "data/jobs/synthetic_jobs.json")
        canonical = next(job for job in jobs if job.id == "job_sg_data_001")
        duplicate = next(job for job in jobs if job.id == "job_sg_data_dup_001")
        # Reproduce the legacy deduplicated row: canonical ID, duplicate
        # fixture identity, and raw_json.id pointing at the duplicate.
        JobRepository(self.db).upsert(
            replace(duplicate, id=canonical.id, raw=duplicate.raw)
        )
        result = seed_synthetic_fixtures(self.db, self.config)
        self.assertEqual(result["jobs_updated"], 0)
        self.assertEqual(JobRepository(self.db).get(canonical.id).source, "openapply")
        self.assertIsNone(JobRepository(self.db).get(duplicate.id))
        with self.db.connect() as conn:
            self.assertEqual(
                conn.execute("SELECT count(*) FROM jobs WHERE id IN (?, ?)", (canonical.id, duplicate.id)).fetchone()[0],
                1,
            )

    def test_unrelated_job_with_colliding_id_causes_safe_conflict(self) -> None:
        unrelated = replace(
            self.fixture_job,
            id="job_cn_data_001",
            source="real-source",
            source_job_id="real-id",
            apply_url="https://real.example.test/job",
            raw={},
        )
        JobRepository(self.db).upsert(unrelated)
        with self.assertRaises(ValueError):
            seed_synthetic_fixtures(self.db, self.config)
        self.assertIsNone(CandidateRepository(self.db).get("cand_synthetic_001"))
        self.assertEqual(JobRepository(self.db).count(), 1)

    def test_duplicate_score_is_skipped_and_synthetic_score_can_update(self) -> None:
        seed_synthetic_fixtures(self.db, self.config)
        score_repo = JobScoreRepository(self.db)
        job_id = self.fixture_job.id
        score = score_repo.latest_for_job(job_id)
        self.assertIsNotNone(score)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE job_scores SET explanation = 'synthetic updated score' WHERE job_id = ? AND scoring_model = ? AND prompt_version = ?",
                (job_id, score.scoring_model, score.prompt_version),
            )
        result = seed_synthetic_fixtures(self.db, self.config)
        self.assertGreaterEqual(result["scores_updated"], 1)
        with self.db.connect() as conn:
            count = conn.execute("SELECT count(*) FROM job_scores WHERE job_id = ?", (job_id,)).fetchone()[0]
        self.assertEqual(count, 1)

    def test_repeated_seed_preserves_user_modified_candidate(self) -> None:
        seed_synthetic_fixtures(self.db, self.config)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE candidate_profile SET preferred_name = 'User Edited' WHERE id = ?",
                ("cand_synthetic_001",),
            )
            conn.execute(
                "UPDATE education SET institution = 'User Edited School' WHERE id = 'edu_synthetic_001'"
            )
        before = CandidateRepository(self.db).get("cand_synthetic_001")
        seed_synthetic_fixtures(self.db, self.config)
        after = CandidateRepository(self.db).get("cand_synthetic_001")
        self.assertEqual(after.version, before.version)
        self.assertEqual(after.identity.preferred_name, "User Edited")
        self.assertIn("User Edited School", [item.institution for item in after.education])

    def test_unrelated_jobs_remain_unchanged(self) -> None:
        unrelated = replace(
            self.fixture_job,
            id="job_unrelated_001",
            source="real-source",
            source_job_id="real-001",
            apply_url="https://real.example.test/unrelated",
            employer="Real Employer",
            title="Real Job",
            raw={"original": True},
        )
        JobRepository(self.db).upsert(unrelated)
        seed_synthetic_fixtures(self.db, self.config)
        reloaded = JobRepository(self.db).get("job_unrelated_001")
        self.assertEqual(reloaded.employer, "Real Employer")
        self.assertEqual(reloaded.title, "Real Job")
        self.assertEqual(reloaded.apply_url, "https://real.example.test/unrelated")


if __name__ == "__main__":
    unittest.main()
