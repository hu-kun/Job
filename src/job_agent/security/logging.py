"""Central redacting logging.

Redaction happens in a logging filter before formatting and again in the final
formatter so exception text and interpolated arguments cannot bypass it.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
from typing import Any, Mapping

from .permissions import ensure_private_directory, ensure_private_file

REDACTED = "[REDACTED]"
_REDACTED_EMAIL = "[REDACTED_EMAIL]"
_REDACTED_PHONE = "[REDACTED_PHONE]"

_SECRET_KEY = (
    r"[A-Za-z0-9_.-]*(?:api[_-]?key|token|secret|password|passwd|client[_-]?secret|authorization)[A-Za-z0-9_.-]*"
)
_SECRET_PATTERNS = (
    # Authorization: Bearer and Bearer forms must be handled before key=value.
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s,;]+"),
    re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]+"),
    # key=value, "key": "value", API_KEY=value, DEEPSEEK_API_KEY=value
    re.compile(rf"(?i)(\b{_SECRET_KEY}\b[\"']?\s*[:=]\s*[\"']?)([^\s,;\"'}}]+)"),
    # token <space> value
    re.compile(r"(?i)(\btoken\b\s+)([A-Za-z0-9._~+/=-]{6,})"),
    # URL query parameters
    re.compile(r"(?i)([?&](?:api[_-]?key|token|secret|password|client[_-]?secret|access_token)=)([^&\s]+)"),
    # Common provider prefixes
    re.compile(r"\b(?:sk-|ghp_|github_pat_|xox[baprs]-|AIza|AKIA|ASIA|eyJ)[A-Za-z0-9._~+/=-]{6,}\b"),
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\w)\+?\d[\d().\-\s]{6,}\d(?!\w)")


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return any(
        token in normalized
        for token in (
            "api_key", "apikey", "token", "secret", "password", "passwd",
            "authorization", "credential", "client_secret",
        )
    )


def redact_text(value: Any) -> str:
    text = str(value)
    text = _EMAIL_RE.sub(_REDACTED_EMAIL, text)
    text = _PHONE_RE.sub(_REDACTED_PHONE, text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(lambda match: f"{match.group(1) if match.groups() else ''}{REDACTED}", text)
    return text


def redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, dict):
        return {
            key: REDACTED if _is_sensitive_key(str(key)) else redact_value(item)
            for key, item in value.items()
        }
    return value


def redact_headers(headers: Mapping[str, Any]) -> dict[str, Any]:
    sensitive = {"authorization", "proxy-authorization", "x-api-key", "cookie", "set-cookie"}
    return {
        key: REDACTED if key.lower() in sensitive else redact_value(value)
        for key, value in headers.items()
    }


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            # Preserve printf placeholders; redact the values, then let the
            # formatter redact the final rendered message as a second layer.
            record.args = redact_value(record.args)
        else:
            record.msg = redact_value(record.msg)
        return True


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


class SecureRotatingFileHandler(RotatingFileHandler):
    """Rotating handler that creates the active log file with 0600 permissions."""

    def _open(self):
        if not self.baseFilename:
            return super()._open()
        path = Path(self.baseFilename)
        ensure_private_file(path, create=True)
        return open(self.baseFilename, self.mode, encoding=self.encoding)


def configure_redacting_logging(
    log_dir: str | Path,
    *,
    level: str = "INFO",
    logger_name: str = "job_agent",
    max_bytes: int = 5_000_000,
    backup_count: int = 3,
) -> logging.Logger:
    directory = ensure_private_directory(Path(log_dir))
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger = logging.getLogger(logger_name)
    logger.setLevel(numeric_level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    formatter = RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    path = directory / "job-agent.log"
    handler = SecureRotatingFileHandler(
        path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    handler.addFilter(RedactionFilter())
    handler.setFormatter(formatter)
    logger.addHandler(handler)

    # Third-party libraries log through the root logger. Configure a dedicated
    # redacting root handler so they cannot bypass the application handler.
    root = logging.getLogger()
    root.setLevel(numeric_level)
    for existing in list(root.handlers):
        if getattr(existing, "_job_agent_redacting_handler", False):
            root.removeHandler(existing)
            existing.close()
        else:
            # Existing handlers are not replaced, but receive the record filter
            # so interpolated values are redacted before their formatters run.
            existing.addFilter(RedactionFilter())
    root_path = directory / "job-agent-root.log"
    root_handler = SecureRotatingFileHandler(
        root_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    root_handler._job_agent_redacting_handler = True
    root_handler.addFilter(RedactionFilter())
    root_handler.setFormatter(formatter)
    root.addHandler(root_handler)
    return logger
