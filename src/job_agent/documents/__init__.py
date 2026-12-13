"""Document generation interfaces and production claim validation."""

from .generation import (
    DocumentGenerationError,
    DocumentGenerationService,
    GeneratedDocument,
    InsufficientEvidenceError,
)
from .render import render_docx, render_pdf
from .validation import (
    VALIDATOR_VERSION,
    ClaimFinding,
    DocumentClaim,
    DocumentValidationError,
    DocumentValidationReport,
    DocumentValidationService,
)

__all__ = [
    "DocumentGenerationError",
    "DocumentGenerationService",
    "GeneratedDocument",
    "InsufficientEvidenceError",
    "render_docx",
    "render_pdf",
    "VALIDATOR_VERSION",
    "ClaimFinding",
    "DocumentClaim",
    "DocumentValidationError",
    "DocumentValidationReport",
    "DocumentValidationService",
]
