from __future__ import annotations

import os
from dataclasses import dataclass


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_positive_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


@dataclass(frozen=True)
class AuthoringRuntimeSettings:
    enabled: bool
    runtime: str
    model: str
    max_turns: int
    timeout_seconds: int

    @classmethod
    def from_env(cls) -> "AuthoringRuntimeSettings":
        return cls(
            enabled=_env_bool("BROWSER_TEMPLATE_AUTHORING_ENABLED"),
            runtime=os.getenv("BROWSER_TEMPLATE_AUTHORING_RUNTIME", "claude").strip() or "claude",
            model=os.getenv("BROWSER_TEMPLATE_AUTHORING_MODEL", "deepseek-v4-pro").strip()
            or "deepseek-v4-pro",
            max_turns=_env_positive_int("BROWSER_TEMPLATE_AUTHORING_MAX_TURNS", 80),
            timeout_seconds=_env_positive_int(
                "BROWSER_TEMPLATE_AUTHORING_TIMEOUT_SECONDS", 1800
            ),
        )
