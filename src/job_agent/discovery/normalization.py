"""Normalize raw discovery records into the shared Job model.

Sources may expose different field names. This module owns the boundary:
whitespace, URL normalization, country/market inference, salary parsing,
employment type, work arrangement, and seniority inference. It never invents
facts: missing fields become None/unknown and are reviewed downstream.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import unescape
import hashlib
import re
from typing import Any, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..config import MarketConfig, MarketsConfig
from ..models import (
    EmploymentType,
    Job,
    Market,
    WorkArrangement,
    utc_now,
)


class NormalizationError(ValueError):
    pass


@dataclass(frozen=True)
class SalaryRange:
    min: float | None
    max: float | None
    currency: str
    period: str
    inferred_currency: bool
    raw: str

    @property
    def annual_min(self) -> float | None:
        if self.min is None:
            return None
        return self.min * (12.0 if self.period == "month" else 1.0)

    @property
    def annual_max(self) -> float | None:
        if self.max is None:
            return None
        return self.max * (12.0 if self.period == "month" else 1.0)


_CURRENCY_TOKEN = (
    r"S\$|HK\$|US\$|C\$|A\$|CNY|RMB|SGD|USD|CAD|EUR|GBP|HKD|AUD|CHF|¥|￥|€|£|\$"
)
_CURRENCY_CODE = r"CNY|RMB|SGD|USD|CAD|EUR|GBP|HKD|AUD|CHF"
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
_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "fbclid", "ref"}


def canonical_url(url: str) -> str:
    """A stable URL for deduplication, not necessarily the stored URL."""
    raw = (url or "").strip()
    if not raw:
        return ""
    if not re.match(r"^[a-z][a-z0-9+.-]*://", raw, re.IGNORECASE):
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((
        parts.scheme.lower(),
        parts.netloc.lower(),
        path,
        urlencode(query, doseq=True),
        "",
    ))


def _normalize_currency(token: str | None, default: str) -> tuple[str, bool]:
    """Return (currency, inferred). A bare "$" is market-relative."""
    if token is None or not token.strip():
        return default.upper(), True
    token = token.strip()
    upper = token.upper()
    mapping = {
        "S$": "SGD",
        "HK$": "HKD",
        "US$": "USD",
        "C$": "CAD",
        "A$": "AUD",
        "€": "EUR",
        "£": "GBP",
        "RMB": "CNY",
    }
    if upper in mapping:
        return mapping[upper], False
    if token in {"¥", "￥"}:
        return ("CNY" if default.upper() == "CNY" else "JPY"), False
    if token == "$":
        return default.upper(), True
    if upper in {"CNY", "SGD", "USD", "CAD", "EUR", "GBP", "HKD", "AUD", "CHF"}:
        return upper, False
    return default.upper(), True


def _amount(match: re.Match[str], text: str, default_currency: str) -> tuple[int, int, float, str, bool, str] | None:
    number = match.group("num")
    if not number:
        return None
    value = float(number.replace(",", ""))
    if match.group("k"):
        value *= 1_000
    if value < 1_000:
        return None
    token = match.groupdict().get("cur") or match.groupdict().get("post")
    currency, inferred = _normalize_currency(token, default_currency)
    return (match.start(), match.end(), value, currency, inferred, text[match.start():match.end()].strip())


def _find_amounts(text: str, default_currency: str):
    found = []
    for match in _PREFIX.finditer(text):
        amount = _amount(match, text, default_currency)
        if amount:
            found.append(amount)
    for match in _SUFFIX.finditer(text):
        amount = _amount(match, text, default_currency)
        if amount:
            found.append(amount)
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    deduped = []
    for amount in found:
        if any(amount[0] < prior[1] and prior[0] < amount[1] for prior in deduped):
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
) -> SalaryRange | None:
    """Parse the first plausible salary in text.

    Supports CNY/RMB, SGD, USD, CAD, EUR, GBP, HKD, AUD, CHF; monthly and
    annual periods; ranges; `k` suffixes. Bare "$" follows the market default.
    """
    if not text or not text.strip():
        return None
    amounts = [
        amount for amount in _find_amounts(text, default_currency)
        if not (
            1900 <= amount[2] <= 2100
            and amount[5].strip().isdigit()
        )
    ]
    if not amounts:
        return None
    first = amounts[0]
    second = amounts[1] if len(amounts) > 1 else None
    is_range = bool(
        second
        and _SEPARATOR.match(text[first[1]:second[0]])
        and (second[0] - first[1]) <= 16
    )
    if is_range and second is not None:
        low, high = first, second
        if high[2] < low[2]:
            low, high = high, low
        period = _period_near(text, first[0], second[1], default_period)
        currency = low[3] if not low[4] else (high[3] if not high[4] else first[3])
        inferred = low[4] and high[4]
        return SalaryRange(
            min=low[2],
            max=high[2],
            currency=currency,
            period=period,
            inferred_currency=inferred,
            raw=text[first[0]:second[1]].strip(),
        )
    period = _period_near(text, first[0], first[1], default_period)
    return SalaryRange(
        min=first[2],
        max=first[2],
        currency=first[3],
        period=period,
        inferred_currency=first[4],
        raw=first[5],
    )


def _market_from_code(value: Any) -> Market | None:
    if value is None:
        return None
    try:
        return Market(str(value).strip().upper())
    except ValueError:
        return None


def _alias_pattern(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias.strip()).replace(r"\ ", r"\s+")
    return re.compile(rf"(?<![\w]){escaped}(?![\w])", re.IGNORECASE)


class JobNormalizer:
    def __init__(self, markets: MarketsConfig):
        self.markets = markets
        self._aliases: list[tuple[Market, re.Pattern[str]]] = [
            (market, _alias_pattern(alias))
            for market, config in markets.markets.items()
            for alias in config.location_aliases
        ]

    def infer_market(self, location: str, explicit: Any = None) -> Market | None:
        market = _market_from_code(explicit)
        if market is not None:
            return market
        text = (location or "").strip()
        if not text:
            return None
        matches = {
            market
            for market, pattern in self._aliases
            if pattern.search(text)
        }
        return next(iter(matches)) if len(matches) == 1 else None

    def market_config(self, market: Market | None) -> MarketConfig | None:
        return self.markets.markets.get(market) if market is not None else None

    def normalize_job(
        self,
        raw: Mapping[str, Any],
        source: str,
        ats_platform: str | None = None,
    ) -> Job:
        employer = _text(raw.get("employer") or raw.get("company") or raw.get("company_name"))
        title = _text(raw.get("title") or raw.get("position"))
        description = _description(raw.get("description") or raw.get("job_description"))
        apply_url = _text(
            raw.get("apply_url")
            or raw.get("application_url")
            or raw.get("url")
        )
        if not employer:
            raise NormalizationError("job employer/company is required")
        if not title:
            raise NormalizationError("job title is required")
        if not apply_url:
            raise NormalizationError("job apply URL is required")

        location_text = _text(
            raw.get("location_text")
            or raw.get("location")
            or ", ".join(
                str(part).strip()
                for part in (raw.get("city"), raw.get("country_code"))
                if part
            )
        )
        market = self.infer_market(location_text, raw.get("country_code"))
        market_config = self.market_config(market)
        default_currency = market_config.currency if market_config else "USD"
        default_period = market_config.salary_period_convention if market_config else "year"

        salary = self._salary_from_raw(raw, description, default_currency, default_period)
        source_job_id = _text(
            raw.get("source_job_id")
            or raw.get("job_id")
            or raw.get("id")
        ) or hashlib.sha1(canonical_url(apply_url).encode("utf-8")).hexdigest()[:16]

        employment_type = _employment_type(raw.get("employment_type"))
        work_arrangement = _work_arrangement(raw.get("work_arrangement")) or _infer_work_arrangement(
            location_text, description
        )
        seniority = _text(raw.get("seniority")) or infer_seniority(title)
        discovered_at = _text(raw.get("discovered_at")) or utc_now()
        last_seen_at = _text(raw.get("last_seen_at")) or discovered_at

        return Job(
            id=_text(raw.get("id")) or f"{source}:{source_job_id}",
            source=source,
            source_job_id=source_job_id,
            employer=employer,
            title=title,
            description=description,
            location_text=location_text,
            city=_text(raw.get("city")) or None,
            country_code=market,
            employment_type=employment_type,
            work_arrangement=work_arrangement,
            seniority=seniority,
            salary_min=salary.min if salary else _number(raw.get("salary_min")),
            salary_max=salary.max if salary else _number(raw.get("salary_max")),
            salary_currency=salary.currency if salary else _text(raw.get("salary_currency")) or None,
            salary_period=salary.period if salary else _text(raw.get("salary_period")) or None,
            apply_url=apply_url,
            posting_url=_text(raw.get("posting_url")) or None,
            ats_platform=ats_platform or _text(raw.get("ats_platform")) or source,
            required_qualifications=_string_list(raw.get("required_qualifications")),
            posted_at=_text(raw.get("posted_at")) or None,
            discovered_at=discovered_at,
            last_seen_at=last_seen_at,
            is_open=bool(raw.get("is_open", True)),
            employer_sponsors_visa=_bool_or_none(raw.get("employer_sponsors_visa")),
            raw=dict(raw),
        )

    def _salary_from_raw(
        self,
        raw: Mapping[str, Any],
        description: str,
        default_currency: str,
        default_period: str,
    ) -> SalaryRange | None:
        min_value = _number(raw.get("salary_min"))
        max_value = _number(raw.get("salary_max"))
        if min_value is not None or max_value is not None:
            currency, inferred = _normalize_currency(
                _text(raw.get("salary_currency")) or None,
                default_currency,
            )
            period = _salary_period(raw.get("salary_period"), default_period)
            return SalaryRange(
                min=min_value,
                max=max_value,
                currency=currency,
                period=period,
                inferred_currency=inferred,
                raw="",
            )
        salary_text = _text(raw.get("salary_text"))
        if salary_text:
            return parse_salary(salary_text, default_currency, default_period)
        # Do not scan arbitrary description numbers: years and IDs would
        # become false salaries. Scan a bounded window around an explicit
        # salary/compensation phrase, not the entire posting.
        salary_text = re.sub(
            r"<(script|style)\b[^>]*>[\s\S]*?</\1>", " ", description,
            flags=re.IGNORECASE,
        )
        salary_text = re.sub(r"<[^>]+>", " ", salary_text)
        salary_text = unescape(salary_text)
        keyword = re.search(
            r"\b(base\s+salary|salary(?:\s+range)?|compensation)\b",
            salary_text,
            re.IGNORECASE,
        )
        if keyword is not None:
            start = max(0, keyword.start() - 100)
            window = salary_text[start:start + 1_500]
            return parse_salary(window, default_currency, default_period)
        return None


def _text(value: Any) -> str:
    return " ".join(str(value).strip().split()) if value is not None else ""


def _description(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _salary_period(value: Any, default: str) -> str:
    if value is None:
        return default
    key = str(value).strip().lower()
    if key in {"month", "monthly", "per month", "m"}:
        return "month"
    if key in {"year", "annual", "annually", "per year", "per annum", "y"}:
        return "year"
    if key in {"hour", "hourly", "per hour"}:
        return "hour"
    return default


def _string_list(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return tuple(item.strip() for item in value.split(",") if item.strip())
    if isinstance(value, (list, tuple)):
        return tuple(str(item).strip() for item in value if str(item).strip())
    return ()


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bool_or_none(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
    return None


def _employment_type(value: Any) -> EmploymentType:
    if value is None:
        return EmploymentType.UNKNOWN
    key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "full_time": EmploymentType.FULL_TIME,
        "fulltime": EmploymentType.FULL_TIME,
        "part_time": EmploymentType.PART_TIME,
        "parttime": EmploymentType.PART_TIME,
        "contract": EmploymentType.CONTRACT,
        "contractor": EmploymentType.CONTRACT,
        "temporary": EmploymentType.TEMPORARY,
        "intern": EmploymentType.INTERNSHIP,
        "internship": EmploymentType.INTERNSHIP,
    }
    return mapping.get(key, EmploymentType.UNKNOWN)


def _work_arrangement(value: Any) -> WorkArrangement | None:
    if value is None:
        return None
    key = str(value).strip().lower()
    if key in {"remote", "fully remote"}:
        return WorkArrangement.REMOTE
    if key == "hybrid":
        return WorkArrangement.HYBRID
    if key in {"onsite", "on-site", "office"}:
        return WorkArrangement.ONSITE
    if key in {"unknown", ""}:
        return WorkArrangement.UNKNOWN
    return None


def _infer_work_arrangement(location: str, description: str) -> WorkArrangement:
    text = f"{location} {description[:500]}".lower()
    if "hybrid" in text:
        return WorkArrangement.HYBRID
    if "remote" in text or "work from home" in text or "distributed" in text:
        return WorkArrangement.REMOTE
    if "on-site" in text or "onsite" in text or "in office" in text:
        return WorkArrangement.ONSITE
    return WorkArrangement.UNKNOWN


def infer_seniority(title: str) -> str:
    text = title.lower()
    if re.search(r"\b(intern|internship|trainee|apprentice)\b", text):
        return "intern"
    if re.search(r"\b(junior|jr|entry|graduate|new grad|associate)\b", text):
        return "junior"
    if re.search(r"\b(director|head|vp|vice president|chief|cto|ceo|coo)\b", text):
        return "director"
    if re.search(r"\b(staff|principal|distinguished|fellow)\b", text):
        return "staff"
    if re.search(r"\b(manager|engineering manager)\b", text):
        return "manager"
    if re.search(r"\b(lead)\b", text):
        return "lead"
    if re.search(r"\b(senior|sr\.?)\b", text):
        return "senior"
    if re.search(r"\b(mid|mid-level|intermediate)\b", text):
        return "mid"
    return "unknown"
