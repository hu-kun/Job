"""Discovery normalization, deduplication, and source interfaces."""

from .deduplication import AmbiguousGroup, DedupeResult, DuplicateGroup, JobDeduplicator
from .ingestion import DiscoveryIngestionService, IngestionResult
from .normalization import (
    JobNormalizer,
    NormalizationError,
    SalaryRange,
    canonical_url,
    infer_seniority,
    parse_salary,
)

__all__ = [
    "AmbiguousGroup",
    "DedupeResult",
    "DuplicateGroup",
    "JobDeduplicator",
    "DiscoveryIngestionService",
    "IngestionResult",
    "JobNormalizer",
    "NormalizationError",
    "SalaryRange",
    "canonical_url",
    "infer_seniority",
    "parse_salary",
]
