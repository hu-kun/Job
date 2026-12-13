"""Salary normalization for SGD, HKD, and USD postings.

OpenApply's parser treats a bare "$" as USD and does not know SGD/HKD. A
posting written "S$8,500 per month" or "HK$45,000/month" is therefore unsafe
to trust. This module keeps the local currency, detects monthly vs annual
pay, and annualizes only for comparison.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from .market_policy import MarketPolicy


_CURRENCY_TOKEN = r"S\$|HK\$|US\$|C\$|A\$|SGD|HKD|USD|CAD|AUD|CHF|EUR|GBP|€|£|\$"
_CURRENCY_CODE = r"SGD|HKD|USD|CAD|AUD|CHF|EUR|GBP"
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_SEPARATOR = re.compile(r"^\s*(?:-|–|—|to|\.\.)\s*$", re.IGNORECASE)

_PREFIX = re.compile(
    rf"(?P<cur>{_CURRENCY_TOKEN})?\s*(?P<num>{_NUMBER})\s*(?P<k>[kK])?"
    rf"(?:\s*(?P<post>{_CURRENCY_CODE}))?",
    re.IGNORECASE,
)
_SUFFIX = re.compile(
    rf"(?P<num>{_NUMBER})\s*(?P<k>[kK])?\s*(?P<cur>{_CURRENCY_CODE})\b",
    re.IGNORECASE,
)

_PERIOD_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("hour", (r"\bper\s+hour\b", r"/\s*hour\b", r"\bhourly\b", r"\ban\s+hour\b")),
    ("month", (r"\bper\s+month\b", r"/\s*month\b", r"\bmonthly\b", r"\bper\s+mth\b", r"\ba\s+month\b", r"\bp\.m\.\b")),
    ("year", (r"\bper\s+annum\b", r"\bper\s+year\b", r"/\s*year\b", r"\bannually\b", r"\bannual\b", r"\byearly\b", r"\bp\.a\.\b")),
)


@dataclass(frozen=True)
class SalaryAmount:
    start: int
    end: int
    value: float
    currency: str | None
    explicit_currency: bool
    raw: str


@dataclass(frozen=True)
class Salary:
    min_amount: float
    max_amount: float
    currency: str
    currency_inferred: bool
    period: str  # "month", "year", "hour", or "unknown"
    annual_min: float
    annual_max: float
    raw: str

    def as_dict(self) -> dict[str, object]:
        return {
            "min": self.min_amount,
            "max": self.max_amount,
            "currency": self.currency,
            "currency_inferred": self.currency_inferred,
            "period": self.period,
            "annual_min": self.annual_min,
            "annual_max": self.annual_max,
            "raw": self.raw,
        }


@dataclass(frozen=True)
class SalaryFloorCheck:
    passes: bool
    base_below_target: bool
    currency_mismatch: bool
    reason: str


def _normalize_currency(token: str | None, default_currency: str) -> tuple[str, bool]:
    """Return (currency, inferred). A bare "$" is market-relative, never assumed USD."""
    if token is None or not token.strip():
        return default_currency, True
    token = token.strip()
    upper = token.upper()
    if token == "$":
        return default_currency, True
    if token == "€":
        return "EUR", False
    if token == "£":
        return "GBP", False
    if upper == "S$":
        return "SGD", False
    if upper == "HK$":
        return "HKD", False
    if upper == "US$":
        return "USD", False
    if upper == "C$":
        return "CAD", False
    if upper == "A$":
        return "AUD", False
    if upper in {"SGD", "HKD", "USD", "CAD", "AUD", "CHF", "EUR", "GBP"}:
        return upper, False
    return default_currency, True


def _amount(match: re.Match[str], text: str, default_currency: str) -> SalaryAmount | None:
    num = match.group("num")
    if not num:
        return None
    value = float(num.replace(",", ""))
    if match.group("k"):
        value *= 1_000
    # Salary figures below 1,000 are overwhelmingly not annual/monthly pay
    # (years, IDs, small allowances). Skip them rather than invent a salary.
    if value < 1_000:
        return None
    cur_token = match.groupdict().get("cur") or match.groupdict().get("post")
    currency, currency_inferred = _normalize_currency(cur_token, default_currency)
    return SalaryAmount(
        start=match.start(),
        end=match.end(),
        value=value,
        currency=currency,
        explicit_currency=not currency_inferred,
        raw=text[match.start():match.end()].strip(),
    )


def _find_amounts(text: str, default_currency: str) -> list[SalaryAmount]:
    found: list[SalaryAmount] = []
    for match in _PREFIX.finditer(text):
        amount = _amount(match, text, default_currency)
        if amount:
            found.append(amount)
    for match in _SUFFIX.finditer(text):
        amount = _amount(match, text, default_currency)
        if amount:
            found.append(amount)

    # Prefer the longer match when prefix/suffix patterns overlap.
    found.sort(key=lambda a: (a.start, -(a.end - a.start)))
    deduped: list[SalaryAmount] = []
    for amount in found:
        if any(amount.start < prior.end and prior.start < amount.end for prior in deduped):
            continue
        deduped.append(amount)
    return deduped


def _period_near(text: str, start: int, end: int, default_period: str) -> str:
    after = text[end:end + 48].lower()
    before = text[max(0, start - 36):start].lower()

    def first_period(window: str) -> str | None:
        candidates: list[tuple[int, str]] = []
        for label, patterns in _PERIOD_PATTERNS:
            for pattern in patterns:
                match = re.search(pattern, window)
                if match:
                    candidates.append((match.start(), label))
        return min(candidates)[1] if candidates else None

    return first_period(after) or first_period(before) or default_period


def parse_salary(
    text: str,
    default_currency: str = "USD",
    default_period: str = "year",
) -> Salary | None:
    """Parse the first plausible salary in `text`.

    `default_currency` should be the market currency (SGD/HKD/USD). It is used
    only when the posting writes a bare "$" or no currency at all.
    `default_period` should be the market convention ("month" for SG/HK,
    "year" for US listings that omit a period).
    """
    if not text or not text.strip():
        return None

    amounts = _find_amounts(text, default_currency)
    if not amounts:
        return None

    first = amounts[0]
    second = amounts[1] if len(amounts) > 1 else None
    is_range = False
    if second and _SEPARATOR.match(text[first.end:second.start]) and (second.start - first.end) <= 16:
        is_range = True

    if is_range and second is not None:
        low, high = first, second
        if high.value < low.value:
            low, high = high, low
        min_amount, max_amount = low.value, high.value
        raw = text[first.start:second.end].strip()
        period = _period_near(text, first.start, second.end, default_period)
        # The explicit currency on either end wins; an explicit code on the
        # first amount is the most reliable.
        currency = low.currency if low.explicit_currency else (high.currency if high.explicit_currency else first.currency)
        inferred = not (low.explicit_currency or high.explicit_currency)
        start, end = first.start, second.end
    else:
        min_amount = max_amount = first.value
        raw = first.raw
        start, end = first.start, first.end
        period = _period_near(text, first.start, first.end, default_period)
        currency = first.currency
        inferred = not first.explicit_currency

    factor = {"month": 12.0, "year": 1.0, "hour": 2_080.0}.get(period)
    if factor is None:
        # Unknown period: use the market's convention for comparison only.
        factor = 12.0 if default_period == "month" else 1.0
        period = default_period

    return Salary(
        min_amount=min_amount,
        max_amount=max_amount,
        currency=currency,
        currency_inferred=inferred,
        period=period,
        annual_min=min_amount * factor,
        annual_max=max_amount * factor,
        raw=raw,
    )


def check_floor(salary: Salary, policy: MarketPolicy) -> SalaryFloorCheck:
    """Whether a posting clears the market's annualized salary target."""
    if salary.currency != policy.currency:
        return SalaryFloorCheck(
            passes=False,
            base_below_target=salary.annual_min < policy.annual_target,
            currency_mismatch=True,
            reason=(
                f"Salary currency {salary.currency} does not match market currency "
                f"{policy.currency}; do not auto-filter without FX conversion."
            ),
        )
    passes = salary.annual_max >= policy.annual_target
    base_below = salary.annual_min < policy.annual_target
    reason = (
        f"Top of range {salary.currency} {salary.annual_max:,.0f}/year "
        f"{'clears' if passes else 'is below'} the {policy.currency} "
        f"{policy.annual_target:,.0f}/year target"
    )
    if base_below and passes:
        reason += "; base is below target"
    return SalaryFloorCheck(passes=passes, base_below_target=base_below, currency_mismatch=False, reason=reason)
