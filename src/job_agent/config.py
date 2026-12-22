"""Configuration loading and validation.

Configuration lives in YAML so market rules and submission policy can change
without editing application code. Secrets are never loaded from these files:
only environment-variable names and Keychain service names are stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .models import Market, SubmissionMode, WorkPermitEligibility


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class PathsConfig:
    data_dir: Path
    private_dir: Path
    candidate_dir: Path
    document_dir: Path
    generated_dir: Path
    evidence_dir: Path
    database_path: Path
    log_dir: Path


@dataclass(frozen=True)
class FixturesConfig:
    candidate: Path
    jobs: Path
    job_scores: Path


@dataclass(frozen=True)
class OpenApplyConfig:
    enabled: bool
    mcp_command: str
    mcp_entrypoint: Path
    home: Path
    headless: bool


@dataclass(frozen=True)
class AssessmentConfig:
    technical_weight: float = 0.40
    career_weight: float = 0.35
    readiness_weight: float = 0.25
    strong_threshold: float = 85.0
    good_threshold: float = 75.0
    consider_threshold: float = 60.0
    low_threshold: float = 45.0


@dataclass(frozen=True)
class SecurityConfig:
    credential_backend: str
    allow_memory_backend: bool = False


@dataclass(frozen=True)
class DeepSeekConfig:
    enabled: bool
    base_url: str
    model: str
    api_key_env: str
    timeout_seconds: float
    max_retries: int
    temperature: float
    max_job_description_chars: int
    allow_submission_authorization: bool
    credential_service: str = "job-agent-deepseek"
    credential_account: str = "api_key"


@dataclass(frozen=True)
class GmailConfig:
    enabled: bool
    scopes: tuple[str, ...]
    token_store: str
    keychain_service: str
    access_mode: str
    auto_delete_messages: bool
    auto_send_messages: bool
    verify_sender_domains: bool


@dataclass(frozen=True)
class BrowserConfig:
    engine: str
    headless: bool
    visible_sessions: bool
    profile_dir: Path
    captcha_bypass: bool


@dataclass(frozen=True)
class DashboardConfig:
    host: str
    port: int
    public: bool


@dataclass(frozen=True)
class LimitsConfig:
    monthly_submissions: int
    discovery_capacity_per_month: int


@dataclass(frozen=True)
class FeaturesConfig:
    selective_autonomy: bool
    supervised_mode: bool
    minimum_submissions: int


@dataclass(frozen=True)
class Settings:
    project_root: Path
    config_dir: Path
    app_name: str
    environment: str
    timezone: str
    log_level: str
    paths: PathsConfig
    fixtures: FixturesConfig
    openapply: OpenApplyConfig
    deepseek: DeepSeekConfig
    gmail: GmailConfig
    browser: BrowserConfig
    dashboard: DashboardConfig
    limits: LimitsConfig
    features: FeaturesConfig
    security: SecurityConfig = SecurityConfig("auto", False)
    assessment: AssessmentConfig = AssessmentConfig()


@dataclass(frozen=True)
class ImmigrationRulesConfig:
    version: str
    employer_sponsorship_supported: bool | None
    work_permit_eligibility: WorkPermitEligibility
    human_review_required: bool
    notes: str


@dataclass(frozen=True)
class MarketConfig:
    market: Market
    name: str
    country_code: str
    currency: str
    salary_period_convention: str
    page_size: str
    timezone: str
    languages: tuple[str, ...]
    location_aliases: tuple[str, ...]
    discovery_sources: tuple[str, ...]
    application_ats: tuple[str, ...]
    discovery_only_ats: tuple[str, ...]
    local_platforms: tuple[str, ...]
    immigration_rules: ImmigrationRulesConfig
    human_review_required: bool


@dataclass(frozen=True)
class MarketsConfig:
    version: int
    rules_version: str
    markets: dict[Market, MarketConfig]


@dataclass(frozen=True)
class SubmissionPolicyConfig:
    version: int
    mode: SubmissionMode
    auto_submit_enabled: bool
    explicit_authorization_required: bool
    review_min_score: float
    auto_submit_min_score: float
    high_priority_min_score: float
    monthly_limit: int
    daily_limit: int
    per_employer_daily_limit: int
    per_employer_cooldown_days: int
    min_seconds_between_submissions: int
    permitted_ats: tuple[str, ...]
    denied_ats: tuple[str, ...]
    requirements: dict[str, bool]
    review_categories: tuple[str, ...]


@dataclass(frozen=True)
class ProjectConfig:
    settings: Settings
    markets: MarketsConfig
    submission_policy: SubmissionPolicyConfig


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"configuration file not found: {path}")
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a YAML mapping")
    return data


def _path(project_root: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (project_root / path).resolve()


def _require(data: dict[str, Any], key: str, where: str) -> Any:
    if key not in data:
        raise ConfigError(f"{where}: missing required key '{key}'")
    return data[key]


def _list_of_strings(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{where} must be a list of strings")
    return tuple(value)


def _optional_bool(value: Any, where: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ConfigError(f"{where} must be true, false, or null (unknown)")
    return value


def _status_enum(value: Any, where: str) -> WorkPermitEligibility:
    if not isinstance(value, str):
        raise ConfigError(f"{where} must be eligible, not_eligible, or unknown")
    try:
        return WorkPermitEligibility(value)
    except ValueError as exc:
        raise ConfigError(f"{where}: unknown value {value!r}") from exc


def load_settings(project_root: Path, config_dir: Path | None = None) -> Settings:
    project_root = project_root.resolve()
    config_dir = (config_dir or project_root / "config").resolve()
    raw = _read_yaml(config_dir / "settings.yaml")

    app = _require(raw, "app", "settings.yaml")
    paths_raw = _require(raw, "paths", "settings.yaml")
    fixtures_raw = _require(raw, "fixtures", "settings.yaml")
    openapply_raw = _require(raw, "openapply", "settings.yaml")
    deepseek_raw = _require(raw, "deepseek", "settings.yaml")
    gmail_raw = _require(raw, "gmail", "settings.yaml")
    browser_raw = _require(raw, "browser", "settings.yaml")
    dashboard_raw = _require(raw, "dashboard", "settings.yaml")
    limits_raw = _require(raw, "limits", "settings.yaml")
    features_raw = _require(raw, "features", "settings.yaml")
    security_raw = raw.get("security", {})
    assessment_raw = raw.get("assessment", {})

    private_dir = _path(project_root, paths_raw.get("private_dir", "data/private"))
    evidence_dir = _path(
        project_root, paths_raw.get("evidence_dir", "data/private/evidence")
    )
    if not private_dir.is_relative_to(project_root):
        raise ConfigError("paths.private_dir must stay inside the project root")
    if evidence_dir != private_dir / "evidence":
        raise ConfigError(
            "paths.evidence_dir must be exactly <private_dir>/evidence; "
            "use data/private/evidence as the canonical private evidence root"
        )
    paths = PathsConfig(
        data_dir=_path(project_root, _require(paths_raw, "data_dir", "paths")),
        private_dir=private_dir,
        candidate_dir=_path(project_root, _require(paths_raw, "candidate_dir", "paths")),
        document_dir=_path(project_root, _require(paths_raw, "document_dir", "paths")),
        generated_dir=_path(project_root, _require(paths_raw, "generated_dir", "paths")),
        evidence_dir=evidence_dir,
        database_path=_path(project_root, _require(paths_raw, "database_path", "paths")),
        log_dir=_path(project_root, _require(paths_raw, "log_dir", "paths")),
    )
    fixtures = FixturesConfig(
        candidate=_path(project_root, _require(fixtures_raw, "candidate", "fixtures")),
        jobs=_path(project_root, _require(fixtures_raw, "jobs", "fixtures")),
        job_scores=_path(project_root, _require(fixtures_raw, "job_scores", "fixtures")),
    )

    monthly_limit = int(_require(limits_raw, "monthly_submissions", "limits"))
    if monthly_limit != 300:
        raise ConfigError("limits.monthly_submissions must be 300 for the initial policy")

    gmail_scopes = _list_of_strings(_require(gmail_raw, "scopes", "gmail"), "gmail.scopes")
    if any("googleapis.com/auth/gmail" not in scope for scope in gmail_scopes):
        raise ConfigError("gmail.scopes must contain only Gmail API scopes")
    if any(scope.endswith("/auth/gmail.send") or scope.endswith("/auth/gmail.modify") for scope in gmail_scopes):
        raise ConfigError("Milestone 1 permits read-only Gmail scopes only")

    settings = Settings(
        project_root=project_root,
        config_dir=config_dir,
        app_name=str(_require(app, "name", "app")),
        environment=str(_require(app, "environment", "app")),
        timezone=str(_require(app, "timezone", "app")),
        log_level=str(_require(app, "log_level", "app")),
        paths=paths,
        fixtures=fixtures,
        openapply=OpenApplyConfig(
            enabled=bool(_require(openapply_raw, "enabled", "openapply")),
            mcp_command=str(_require(openapply_raw, "mcp_command", "openapply")),
            mcp_entrypoint=_path(project_root, _require(openapply_raw, "mcp_entrypoint", "openapply")),
            home=_path(project_root, _require(openapply_raw, "home", "openapply")),
            headless=bool(_require(openapply_raw, "headless", "openapply")),
        ),
        deepseek=DeepSeekConfig(
            enabled=bool(_require(deepseek_raw, "enabled", "deepseek")),
            base_url=str(_require(deepseek_raw, "base_url", "deepseek")),
            model=str(_require(deepseek_raw, "model", "deepseek")),
            api_key_env=str(_require(deepseek_raw, "api_key_env", "deepseek")),
            timeout_seconds=float(_require(deepseek_raw, "timeout_seconds", "deepseek")),
            max_retries=int(_require(deepseek_raw, "max_retries", "deepseek")),
            temperature=float(_require(deepseek_raw, "temperature", "deepseek")),
            max_job_description_chars=int(
                _require(deepseek_raw, "max_job_description_chars", "deepseek")
            ),
            allow_submission_authorization=bool(
                _require(deepseek_raw, "allow_submission_authorization", "deepseek")
            ),
            credential_service=str(deepseek_raw.get("credential_service", "job-agent-deepseek")),
            credential_account=str(deepseek_raw.get("credential_account", "api_key")),
        ),
        gmail=GmailConfig(
            enabled=bool(_require(gmail_raw, "enabled", "gmail")),
            scopes=gmail_scopes,
            token_store=str(_require(gmail_raw, "token_store", "gmail")),
            keychain_service=str(_require(gmail_raw, "keychain_service", "gmail")),
            access_mode=str(_require(gmail_raw, "access_mode", "gmail")),
            auto_delete_messages=bool(_require(gmail_raw, "auto_delete_messages", "gmail")),
            auto_send_messages=bool(_require(gmail_raw, "auto_send_messages", "gmail")),
            verify_sender_domains=bool(_require(gmail_raw, "verify_sender_domains", "gmail")),
        ),
        browser=BrowserConfig(
            engine=str(_require(browser_raw, "engine", "browser")),
            headless=bool(_require(browser_raw, "headless", "browser")),
            visible_sessions=bool(_require(browser_raw, "visible_sessions", "browser")),
            profile_dir=_path(project_root, _require(browser_raw, "profile_dir", "browser")),
            captcha_bypass=bool(_require(browser_raw, "captcha_bypass", "browser")),
        ),
        dashboard=DashboardConfig(
            host=str(_require(dashboard_raw, "host", "dashboard")),
            port=int(_require(dashboard_raw, "port", "dashboard")),
            public=bool(_require(dashboard_raw, "public", "dashboard")),
        ),
        limits=LimitsConfig(
            monthly_submissions=monthly_limit,
            discovery_capacity_per_month=int(
                _require(limits_raw, "discovery_capacity_per_month", "limits")
            ),
        ),
        features=FeaturesConfig(
            selective_autonomy=bool(_require(features_raw, "selective_autonomy", "features")),
            supervised_mode=bool(_require(features_raw, "supervised_mode", "features")),
            minimum_submissions=int(_require(features_raw, "minimum_submissions", "features")),
        ),
        security=SecurityConfig(
            credential_backend=str(security_raw.get("credential_backend", "auto")),
            allow_memory_backend=bool(security_raw.get("allow_memory_backend", False)),
        ),
        assessment=AssessmentConfig(
            technical_weight=float(assessment_raw.get("technical_weight", 0.40)),
            career_weight=float(assessment_raw.get("career_weight", 0.35)),
            readiness_weight=float(assessment_raw.get("readiness_weight", 0.25)),
            strong_threshold=float(assessment_raw.get("strong_threshold", 85.0)),
            good_threshold=float(assessment_raw.get("good_threshold", 75.0)),
            consider_threshold=float(assessment_raw.get("consider_threshold", 60.0)),
            low_threshold=float(assessment_raw.get("low_threshold", 45.0)),
        ),
    )

    if settings.deepseek.allow_submission_authorization:
        raise ConfigError("DeepSeek must never authorize submissions")
    if settings.deepseek.timeout_seconds <= 0:
        raise ConfigError("deepseek.timeout_seconds must be positive")
    if settings.deepseek.max_retries < 0:
        raise ConfigError("deepseek.max_retries must be non-negative")
    if settings.deepseek.max_job_description_chars <= 0:
        raise ConfigError("deepseek.max_job_description_chars must be positive")
    if settings.browser.captcha_bypass:
        raise ConfigError("CAPTCHA bypass must remain disabled")
    if settings.gmail.auto_send_messages or settings.gmail.auto_delete_messages:
        raise ConfigError("Milestone 1 Gmail settings must be read-only and non-destructive")
    if not settings.dashboard.host.startswith("127.0.0.1") and settings.dashboard.host != "localhost":
        raise ConfigError("dashboard.host must bind to loopback")
    if settings.dashboard.public:
        raise ConfigError("dashboard.public must be false")
    if settings.features.minimum_submissions != 0:
        raise ConfigError("minimum_submissions must be 0; there is no artificial submission target")
    if settings.security.credential_backend not in {
        "auto", "macos_keychain", "windows_credential_manager", "memory"
    }:
        raise ConfigError("security.credential_backend is not supported")
    if min(
        settings.assessment.technical_weight,
        settings.assessment.career_weight,
        settings.assessment.readiness_weight,
    ) < 0 or not (
        settings.assessment.technical_weight
        + settings.assessment.career_weight
        + settings.assessment.readiness_weight
    ) > 0:
        raise ConfigError("assessment weights must be non-negative and have a positive sum")
    if not (
        settings.assessment.low_threshold
        <= settings.assessment.consider_threshold
        <= settings.assessment.good_threshold
        <= settings.assessment.strong_threshold
        <= 100
    ):
        raise ConfigError("assessment thresholds must be ordered between 0 and 100")
    if settings.security.credential_backend == "memory" and not settings.security.allow_memory_backend:
        raise ConfigError("memory credential backend requires security.allow_memory_backend: true in tests")
    if settings.security.allow_memory_backend and settings.environment != "test":
        raise ConfigError("security.allow_memory_backend is test-only")
    return settings


def load_markets(project_root: Path, config_dir: Path | None = None) -> MarketsConfig:
    project_root = project_root.resolve()
    config_dir = (config_dir or project_root / "config").resolve()
    raw = _read_yaml(config_dir / "markets.yaml")
    version = int(_require(raw, "version", "markets.yaml"))
    rules_version = str(_require(raw, "rules_version", "markets.yaml"))
    raw_markets = _require(raw, "markets", "markets.yaml")
    if not isinstance(raw_markets, dict):
        raise ConfigError("markets must be a mapping")

    expected = {market.value for market in Market}
    actual = set(raw_markets)
    if actual != expected:
        raise ConfigError(
            f"markets must define exactly {sorted(expected)}; got {sorted(actual)}"
        )

    markets: dict[Market, MarketConfig] = {}
    for key, value in raw_markets.items():
        if not isinstance(value, dict):
            raise ConfigError(f"markets.{key} must be a mapping")
        where = f"markets.{key}"
        rules_raw = _require(value, "immigration_rules", where)
        rules = ImmigrationRulesConfig(
            version=str(_require(rules_raw, "version", f"{where}.immigration_rules")),
            employer_sponsorship_supported=_optional_bool(
                _require(rules_raw, "employer_sponsorship_supported", f"{where}.immigration_rules"),
                f"{where}.immigration_rules.employer_sponsorship_supported",
            ),
            work_permit_eligibility=_status_enum(
                _require(rules_raw, "work_permit_eligibility", f"{where}.immigration_rules"),
                f"{where}.immigration_rules.work_permit_eligibility",
            ),
            human_review_required=bool(_require(rules_raw, "human_review_required", f"{where}.immigration_rules")),
            notes=str(_require(rules_raw, "notes", f"{where}.immigration_rules")),
        )
        market = Market(key)
        markets[market] = MarketConfig(
            market=market,
            name=str(_require(value, "name", where)),
            country_code=str(_require(value, "country_code", where)),
            currency=str(_require(value, "currency", where)),
            salary_period_convention=str(_require(value, "salary_period_convention", where)),
            page_size=str(_require(value, "page_size", where)),
            timezone=str(_require(value, "timezone", where)),
            languages=_list_of_strings(_require(value, "languages", where), f"{where}.languages"),
            location_aliases=_list_of_strings(
                _require(value, "location_aliases", where), f"{where}.location_aliases"
            ),
            discovery_sources=_list_of_strings(
                _require(value, "discovery_sources", where), f"{where}.discovery_sources"
            ),
            application_ats=_list_of_strings(
                _require(value, "application_ats", where), f"{where}.application_ats"
            ),
            discovery_only_ats=_list_of_strings(
                _require(value, "discovery_only_ats", where), f"{where}.discovery_only_ats"
            ),
            local_platforms=_list_of_strings(
                _require(value, "local_platforms", where), f"{where}.local_platforms"
            ),
            immigration_rules=rules,
            human_review_required=bool(_require(value, "human_review_required", where)),
        )
        if markets[market].country_code != market.value:
            raise ConfigError(f"{where}.country_code must be {market.value}")
        if markets[market].salary_period_convention not in {"month", "year"}:
            raise ConfigError(f"{where}.salary_period_convention must be month or year")
        if not markets[market].location_aliases:
            raise ConfigError(f"{where}.location_aliases must not be empty")
        overlap = set(markets[market].application_ats) & set(markets[market].discovery_only_ats)
        if overlap:
            raise ConfigError(f"{where}: ATS cannot be both application and discovery-only: {sorted(overlap)}")
    return MarketsConfig(version=version, rules_version=rules_version, markets=markets)


def load_submission_policy(project_root: Path, config_dir: Path | None = None) -> SubmissionPolicyConfig:
    project_root = project_root.resolve()
    config_dir = (config_dir or project_root / "config").resolve()
    raw = _read_yaml(config_dir / "submission_policy.yaml")
    version = int(_require(raw, "version", "submission_policy.yaml"))
    mode_raw = str(_require(raw, "mode", "submission_policy.yaml"))
    try:
        mode = SubmissionMode(mode_raw)
    except ValueError as exc:
        raise ConfigError("submission_policy.mode must be supervised or selective_auto") from exc

    score = _require(raw, "score", "submission_policy.yaml")
    limits = _require(raw, "limits", "submission_policy.yaml")
    ats = _require(raw, "ats", "submission_policy.yaml")
    requirements = _require(raw, "requirements", "submission_policy.yaml")
    if not isinstance(requirements, dict) or not all(isinstance(v, bool) for v in requirements.values()):
        raise ConfigError("submission_policy.requirements must map names to booleans")

    review_min = float(_require(score, "review_min", "score"))
    auto_min = float(_require(score, "auto_submit_min", "score"))
    high_min = float(_require(score, "high_priority_min", "score"))
    if not (0 <= review_min <= auto_min <= high_min <= 100):
        raise ConfigError("score thresholds must satisfy 0 <= review_min <= auto_submit_min <= high_priority_min <= 100")

    monthly = int(_require(limits, "monthly", "limits"))
    if monthly != 300:
        raise ConfigError("submission_policy.limits.monthly must be 300")
    permitted = _list_of_strings(_require(ats, "permitted", "ats"), "ats.permitted")
    denied = _list_of_strings(_require(ats, "denied", "ats"), "ats.denied")
    overlap = set(permitted) & set(denied)
    if overlap:
        raise ConfigError(f"ats.permitted and ats.denied overlap: {sorted(overlap)}")

    policy = SubmissionPolicyConfig(
        version=version,
        mode=mode,
        auto_submit_enabled=bool(_require(raw, "auto_submit_enabled", "submission_policy.yaml")),
        explicit_authorization_required=bool(
            _require(raw, "explicit_authorization_required", "submission_policy.yaml")
        ),
        review_min_score=review_min,
        auto_submit_min_score=auto_min,
        high_priority_min_score=high_min,
        monthly_limit=monthly,
        daily_limit=int(_require(limits, "daily", "limits")),
        per_employer_daily_limit=int(_require(limits, "per_employer_daily", "limits")),
        per_employer_cooldown_days=int(_require(limits, "per_employer_cooldown_days", "limits")),
        min_seconds_between_submissions=int(
            _require(limits, "min_seconds_between_submissions", "limits")
        ),
        permitted_ats=permitted,
        denied_ats=denied,
        requirements=dict(requirements),
        review_categories=_list_of_strings(
            _require(raw, "review_categories", "submission_policy.yaml"),
            "review_categories",
        ),
    )
    if policy.mode is SubmissionMode.SUPERVISED and policy.auto_submit_enabled:
        raise ConfigError("auto_submit_enabled must be false in supervised mode")
    if policy.explicit_authorization_required is not True:
        raise ConfigError("explicit_authorization_required must remain true")
    return policy


def load_project_config(project_root: Path | None = None) -> ProjectConfig:
    root = (project_root or Path.cwd()).resolve()
    settings = load_settings(root)
    markets = load_markets(root)
    policy = load_submission_policy(root)
    if settings.limits.monthly_submissions != policy.monthly_limit:
        raise ConfigError("settings and submission policy disagree on the monthly limit")
    return ProjectConfig(settings=settings, markets=markets, submission_policy=policy)


def config_summary(config: ProjectConfig) -> dict[str, Any]:
    """A secret-free summary for CLI output and tests."""
    return {
        "app": config.settings.app_name,
        "environment": config.settings.environment,
        "markets": [market.value for market in config.markets.markets],
        "monthly_submission_limit": config.submission_policy.monthly_limit,
        "discovery_capacity_per_month": config.settings.limits.discovery_capacity_per_month,
        "submission_mode": config.submission_policy.mode.value,
        "auto_submit_enabled": config.submission_policy.auto_submit_enabled,
        "permitted_ats": list(config.submission_policy.permitted_ats),
        "denied_ats": list(config.submission_policy.denied_ats),
        "credential_backend": config.settings.security.credential_backend,
        "deepseek_enabled": config.settings.deepseek.enabled,
        "gmail_enabled": config.settings.gmail.enabled,
        "openapply_enabled": config.settings.openapply.enabled,
    }
