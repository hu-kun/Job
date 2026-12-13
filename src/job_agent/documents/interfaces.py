"""Document generation interface."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from ..models import CandidateProfile, DocumentRecord, Job


class DocumentGenerator(Protocol):
    def generate_resume(self, candidate: CandidateProfile, job: Job, output_dir: Path) -> DocumentRecord:
        """Generate a role-specific resume and return its persisted record."""
        ...

    def generate_cover_letter(self, candidate: CandidateProfile, job: Job, output_dir: Path) -> DocumentRecord:
        """Generate a cover letter and return its persisted record."""
        ...

    def generate_answers(
        self, candidate: CandidateProfile, job: Job, questions: dict[str, str]
    ) -> dict[str, str]:
        """Generate answers only from verified candidate facts."""
        ...
