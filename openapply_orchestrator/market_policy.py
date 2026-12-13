"""Market policy for the Singapore, Hong Kong, and USA launch markets.

This module is deliberately independent of OpenApply. It encodes the answers
that must override OpenApply's US-centric profile fields when filling forms in
another country.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re


class Market(str, Enum):
    SG = "SG"
    HK = "HK"
    US = "US"


@dataclass(frozen=True)
class MarketPolicy:
    market: Market
    country_name: str
    location_aliases: tuple[str, ...]
    currency: str
    target_salary: int
    salary_period: str  # "month" or "year"
    page_size: str  # "A4" or "Letter"
    work_authorized: bool
    requires_sponsorship: bool
    work_authorization_answer: str
    work_authorization_without_sponsorship_answer: str
    sponsorship_answer: str
    visa_status_answer: str
    salary_answer: str
    local_portals: tuple[str, ...]
    submission_requires_human: bool = True

    @property
    def annual_target(self) -> int:
        """Target salary annualized for comparison across monthly/annual postings."""
        factor = 12 if self.salary_period == "month" else 1
        return self.target_salary * factor


POLICIES: dict[Market, MarketPolicy] = {
    Market.SG: MarketPolicy(
        market=Market.SG,
        country_name="Singapore",
        location_aliases=("singapore", "sg", "republic of singapore"),
        currency="SGD",
        target_salary=8_500,
        salary_period="month",
        page_size="A4",
        work_authorized=False,
        requires_sponsorship=True,
        work_authorization_answer="No",
        work_authorization_without_sponsorship_answer="No",
        sponsorship_answer="Yes",
        visa_status_answer="Require Employment Pass (EP) sponsorship.",
        salary_answer="SGD 8,500 per month",
        local_portals=("MyCareersFuture", "JobStreet", "Glints", "LinkedIn", "Indeed SG"),
    ),
    Market.HK: MarketPolicy(
        market=Market.HK,
        country_name="Hong Kong",
        location_aliases=("hong kong", "hong kong sar", "hk", "kowloon", "new territories"),
        currency="HKD",
        target_salary=45_000,
        salary_period="month",
        page_size="A4",
        work_authorized=False,
        requires_sponsorship=True,
        work_authorization_answer="No",
        work_authorization_without_sponsorship_answer="No",
        sponsorship_answer="Yes",
        visa_status_answer="Require employer-sponsored employment visa support.",
        salary_answer="HKD 45,000 per month",
        local_portals=("JobsDB", "CTgoodjobs", "eFinancialCareers", "LinkedIn"),
    ),
    Market.US: MarketPolicy(
        market=Market.US,
        country_name="United States",
        location_aliases=("united states", "usa", "u.s.", "us", "remote (us)", "remote - us", "north america"),
        currency="USD",
        target_salary=8_000,
        salary_period="month",
        page_size="Letter",
        work_authorized=True,
        requires_sponsorship=True,
        work_authorization_answer="Yes",
        work_authorization_without_sponsorship_answer="No",
        sponsorship_answer="Yes",
        visa_status_answer="H-1B, approximately 5 years remaining.",
        salary_answer="USD 8,000 per month",
        local_portals=("LinkedIn", "Indeed"),
    ),
}


def policy_for(market: Market) -> MarketPolicy:
    return POLICIES[Market(market)]


def all_policies() -> tuple[MarketPolicy, ...]:
    return tuple(POLICIES[m] for m in (Market.SG, Market.HK, Market.US))


def _alias_regex(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias).replace(r"\ ", r"\s+")
    return re.compile(rf"(?<![\w]){escaped}(?![\w])", re.IGNORECASE)


def detect_market(location: str) -> Market | None:
    """Best-effort market from a free-text location.

    Returns None when no market matches, or when more than one market matches
    (for example "Remote - APAC"). Callers must ask a human to classify
    ambiguous remote roles.
    """
    text = (location or "").strip()
    if not text:
        return None
    matches = {
        policy.market
        for policy in all_policies()
        if any(_alias_regex(alias).search(text) for alias in policy.location_aliases)
    }
    return next(iter(matches)) if len(matches) == 1 else None
