"""Browser automation interface.

Only Greenhouse, Lever, and Ashby are represented as fully supported
application adapters. Workday and LinkedIn are discovery/manual platforms and
must not be presented as fully supported application adapters. CAPTCHA and OTP
handoffs always stop for a human.
"""

from __future__ import annotations

from typing import Protocol

from ...models import Job


class BrowserAutomation(Protocol):
    def login(self, employer_domain: str) -> bool:
        ...

    def inspect_application_form(self, job: Job) -> dict:
        ...

    def fill_application_form(self, job: Job, answers: dict[str, str], documents: dict[str, str]) -> dict:
        ...

    def capture_screenshot(self, job: Job, path: str) -> str:
        ...

    def prepare_submission(self, job: Job) -> dict:
        """Fill and validate the form but do not click the final submit button."""
        ...

    def detect_confirmation(self, job: Job) -> bool:
        ...
