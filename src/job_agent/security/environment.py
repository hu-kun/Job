"""Subprocess environment isolation.

Only explicitly allowlisted variables are copied to child processes. Explicit
environments are validated against the same allowlist; arbitrary secrets are
rejected rather than silently passed through.
"""

from __future__ import annotations

import os
import platform
import sys
from typing import Mapping


class EnvironmentIsolationError(ValueError):
    pass


_COMMON_ALLOWED = frozenset({
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TMP",
    "TEMP",
    "TZ",
    "NODE_PATH",
    "OPENAPPLY_HOME",
})

_WINDOWS_ALLOWED = frozenset({
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
})


def _platform_name(platform_name: str | None = None) -> str:
    return platform_name or sys.platform


def allowed_environment_names(platform_name: str | None = None) -> frozenset[str]:
    name = _platform_name(platform_name)
    if name == "win32":
        return frozenset({item.upper() for item in _COMMON_ALLOWED | _WINDOWS_ALLOWED})
    return frozenset(item.upper() for item in _COMMON_ALLOWED)


def validate_explicit_environment(
    explicit_env: Mapping[str, str] | None,
    *,
    platform_name: str | None = None,
) -> None:
    if explicit_env is None:
        return
    allowed = allowed_environment_names(platform_name)
    rejected = sorted(key for key in explicit_env if key.upper() not in allowed)
    if rejected:
        raise EnvironmentIsolationError(
            "Explicit subprocess environment contains disallowed variables: "
            + ", ".join(rejected)
        )


def build_subprocess_environment(
    explicit_env: Mapping[str, str] | None = None,
    *,
    parent_env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
) -> dict[str, str]:
    """Return a filtered child environment.

    Parent values are copied only for allowlisted names. Explicit values are
    validated and may only use the same allowlist. ``OPENAPPLY_HOME`` is not
    copied from the parent unless it appears explicitly in ``explicit_env``.
    """
    name = _platform_name(platform_name)
    allowed = allowed_environment_names(name)
    parent = os.environ if parent_env is None else parent_env
    result: dict[str, str] = {}
    for key, value in parent.items():
        if key.upper() in allowed and key.upper() != "OPENAPPLY_HOME":
            result[key] = value
    if explicit_env is not None:
        validate_explicit_environment(explicit_env, platform_name=name)
        for key, value in explicit_env.items():
            if not isinstance(value, str):
                raise EnvironmentIsolationError(
                    f"Explicit environment value for {key} must be a string."
                )
            result[key] = value
    return result
