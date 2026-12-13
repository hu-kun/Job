from __future__ import annotations

from pathlib import Path
import unittest

from job_agent.applications import (
    SubmissionOutcome,
    can_transition,
    is_confirmed_submission,
    status_for_submission_outcome,
)
from job_agent.fixtures import load_jobs
from job_agent.models import ApplicationStatus
from tests.fakes import CaptchaBrowser, FailingBrowser


ROOT = Path(__file__).resolve().parents[1]


class ApplicationSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.job = next(job for job in load_jobs(ROOT / "data/jobs/synthetic_jobs.json") if job.id == "job_sg_data_001")

    def test_only_confirmed_outcome_is_submitted(self) -> None:
        self.assertEqual(
            status_for_submission_outcome(SubmissionOutcome.SUBMITTED),
            ApplicationStatus.SUBMITTED,
        )
        self.assertTrue(is_confirmed_submission(SubmissionOutcome.SUBMITTED))
        for outcome in (
            SubmissionOutcome.FAILED,
            SubmissionOutcome.CAPTCHA,
            SubmissionOutcome.LOGIN_REQUIRED,
            SubmissionOutcome.OTP_REQUIRED,
            SubmissionOutcome.VERIFICATION_FAILED,
            SubmissionOutcome.TIMEOUT,
        ):
            self.assertNotEqual(status_for_submission_outcome(outcome), ApplicationStatus.SUBMITTED)
            self.assertFalse(is_confirmed_submission(outcome))

    def test_captcha_maps_to_human_review(self) -> None:
        browser = CaptchaBrowser()
        result = browser.prepare_submission(self.job)
        self.assertFalse(result["submitted"])
        self.assertEqual(
            status_for_submission_outcome(SubmissionOutcome(result["outcome"])),
            ApplicationStatus.REVIEW_REQUIRED,
        )
        self.assertFalse(browser.detect_confirmation(self.job))

    def test_failed_browser_interaction_does_not_produce_success(self) -> None:
        browser = FailingBrowser()
        result = browser.prepare_submission(self.job)
        self.assertFalse(result["submitted"])
        self.assertEqual(
            status_for_submission_outcome(SubmissionOutcome(result["outcome"])),
            ApplicationStatus.FAILED,
        )
        self.assertFalse(browser.detect_confirmation(self.job))

    def test_submitted_state_cannot_be_reentered_for_retry(self) -> None:
        self.assertFalse(can_transition(ApplicationStatus.SUBMITTED, ApplicationStatus.APPLYING))
        self.assertFalse(can_transition(ApplicationStatus.SUBMITTED, ApplicationStatus.READY))
        self.assertFalse(can_transition(ApplicationStatus.SUBMITTED, ApplicationStatus.SUBMITTED))
        self.assertTrue(can_transition(ApplicationStatus.SUBMITTED, ApplicationStatus.ACKNOWLEDGED))

    def test_review_required_can_resume_after_human_fix(self) -> None:
        self.assertTrue(can_transition(ApplicationStatus.REVIEW_REQUIRED, ApplicationStatus.READY))
        self.assertTrue(can_transition(ApplicationStatus.REVIEW_REQUIRED, ApplicationStatus.APPLYING))
        self.assertFalse(can_transition(ApplicationStatus.REVIEW_REQUIRED, ApplicationStatus.SUBMITTED))


if __name__ == "__main__":
    unittest.main()
