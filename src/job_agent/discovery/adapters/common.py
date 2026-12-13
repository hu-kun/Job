"""Shared helpers for discovery adapters."""

from __future__ import annotations

from html import unescape
import re
from typing import Any


class DiscoveryAdapterError(ValueError):
    pass


def required_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DiscoveryAdapterError(f"missing or invalid {field}")
    return value.strip()


def optional_string(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    text = re.sub(r"<(script|style)\b[^>]*>[\s\S]*?</\1>", " ", html, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<li\b[^>]*>", "\n- ", text, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|h[1-6]|ul|ol|tr|table|section|blockquote)>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = unescape(text)
    text = re.sub(r"[ \t\f\v\r]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def title_case_slug(slug: str) -> str:
    return " ".join(part.capitalize() for part in re.split(r"[-_]+", slug) if part)


def first(*values: Any) -> Any:
    for value in values:
        if value is not None and value != "":
            return value
    return None
