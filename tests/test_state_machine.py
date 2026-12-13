from __future__ import annotations

import unittest

from job_agent.applications import InvalidTransition, can_transition, require_transition
from job_agent.models import ApplicationStatus


class StateMachineTests(unittest.TestCase):
    def test_valid_transition(self) -> None:
        self.assertTrue(can_transition(ApplicationStatus.DISCOVERED, ApplicationStatus.SCREENED))
        self.assertTrue(can_transition(ApplicationStatus.READY, ApplicationStatus.APPLYING))
        self.assertTrue(can_transition(ApplicationStatus.APPLYING, ApplicationStatus.SUBMITTED))
        self.assertTrue(can_transition(ApplicationStatus.SUBMITTED, ApplicationStatus.ACKNOWLEDGED))
        self.assertTrue(can_transition(ApplicationStatus.ACKNOWLEDGED, ApplicationStatus.INTERVIEWING))
        self.assertTrue(can_transition(ApplicationStatus.INTERVIEWING, ApplicationStatus.OFFERED))

    def test_invalid_transition(self) -> None:
        self.assertFalse(can_transition(ApplicationStatus.DISCOVERED, ApplicationStatus.SUBMITTED))
        with self.assertRaises(InvalidTransition):
            require_transition(ApplicationStatus.DISCOVERED, ApplicationStatus.SUBMITTED)

    def test_terminal_state(self) -> None:
        self.assertFalse(can_transition(ApplicationStatus.CLOSED, ApplicationStatus.SUBMITTED))


if __name__ == "__main__":
    unittest.main()
