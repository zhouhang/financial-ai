from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class ValidationReadiness:
    required_samples: int
    replay_ok: bool
    sample_profiles: tuple[str, ...]
    ready: bool


def required_sample_count() -> int:
    raw = os.getenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT")
    if raw is None:
        return 0
    value = raw.strip()
    if not re.fullmatch(r"\d+", value):
        raise ValueError("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT 必须是非负整数")
    return int(value)


def _draft_revision(row: dict[str, Any]) -> int:
    try:
        return int((row.get("result_summary") or {}).get("draft_revision") or 0)
    except (AttributeError, TypeError, ValueError):
        return 0


def evaluate_validation_readiness(
    validations: Iterable[dict[str, Any]],
    *,
    draft_revision: int,
    replay_profile: str,
    required_samples: int | None = None,
) -> ValidationReadiness:
    """Evaluate newest-first validation rows for one draft revision."""
    threshold = required_sample_count() if required_samples is None else required_samples
    if threshold < 0:
        raise ValueError("required_samples 必须是非负整数")
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for row in validations:
        if _draft_revision(row) != draft_revision:
            continue
        key = (
            str(row.get("validation_type") or ""),
            str(row.get("browser_profile_reference") or "").strip(),
        )
        latest.setdefault(key, row)
    replay = latest.get(("replay", replay_profile))
    replay_ok = bool(replay and replay.get("status") == "success")
    sample_profiles = tuple(sorted(
        profile
        for (validation_type, profile), row in latest.items()
        if validation_type == "sample"
        and profile
        and profile != replay_profile
        and row.get("status") == "success"
    ))
    return ValidationReadiness(
        required_samples=threshold,
        replay_ok=replay_ok,
        sample_profiles=sample_profiles,
        ready=replay_ok and len(sample_profiles) >= threshold,
    )
