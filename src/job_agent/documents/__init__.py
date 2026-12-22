"""Document generation interfaces and production claim validation."""

from .generation import (
    DocumentGenerationError,
    DocumentGenerationService,
    GENERATION_POLICY_VERSION,
    GeneratedDocument,
    document_is_current,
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
    "GENERATION_POLICY_VERSION",
    "GeneratedDocument",
    "document_is_current",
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
