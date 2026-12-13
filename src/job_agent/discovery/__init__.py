"""Discovery normalization, deduplication, and source interfaces."""

from .deduplication import DedupeResult, DuplicateGroup, JobDeduplicator
from .normalization import (
    JobNormalizer,
    NormalizationError,
    SalaryRange,
    canonical_url,
    infer_seniority,
    parse_salary,
)

__all__ = [
    "DedupeResult",
    "DuplicateGroup",
    "JobDeduplicator",
    "JobNormalizer",
    "NormalizationError",
    "SalaryRange",
    "canonical_url",
    "infer_seniority",
    "parse_salary",
]
