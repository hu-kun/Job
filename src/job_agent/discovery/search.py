"""Collect a board refresh before passing it to discovery ingestion."""

from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

from ..models import Job, Market
from .http import DiscoveryHttpError


def is_synthetic_job(job: Job) -> bool:
    raw = job.raw if isinstance(job.raw, dict) else {}
    if raw.get("_fixture") == "synthetic":
        return True
    try:
        host = (urlsplit(job.apply_url).hostname or "").lower()
    except ValueError:
        return False
    return host == "test" or host.endswith(".test")


def target_title_match(title: str, target_titles: tuple[str, ...], *, include_families: bool = True) -> bool:
    normalized = title.lower()
    if any(target.lower().strip() in normalized for target in target_titles if target.strip()):
        return True
    families = ("program manager", "product manager", "product operations", "business systems", "data product")
    return include_families and any(family in normalized for family in families)


@dataclass
class DiscoveryCollection:
    selected: list[Job]
    observed_by_board: dict[str, list[Job]]
    fetched: int
    errors: list[str]
    capped: bool
    complete: bool


def collect_boards(adapter, boards: list[str], markets: tuple[Market, ...],
                   title_matches: Callable[[str], bool], limit: int | None = None) -> DiscoveryCollection:
    selected: list[Job] = []
    observed: dict[str, list[Job]] = {}
    errors: list[str] = []
    fetched = 0
    complete = True
    capped = False
    for board in boards:
        try:
            jobs = list(adapter.fetch_board(board))
        except (DiscoveryHttpError, ValueError) as exc:
            errors.append(f"{board}: {exc}")
            complete = False
            continue
        observed[board] = jobs
        board_errors = tuple(getattr(adapter, "last_errors", ()))
        if not getattr(adapter, "last_complete", True) or board_errors:
            complete = False
            errors.extend(f"{board}: {error}" for error in board_errors)
            if not board_errors:
                errors.append(f"{board}: adapter reported an incomplete board result")
        fetched += len(jobs)
        for job in jobs:
            if job.country_code not in markets or not title_matches(job.title):
                continue
            selected.append(job)
            if limit is not None and len(selected) >= limit:
                capped = True
                break
        if capped:
            break
    return DiscoveryCollection(selected, observed, fetched, errors, capped,
                               complete and not capped and len(observed) == len(boards))
