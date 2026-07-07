from __future__ import annotations

from typing import Any

ALLOWED_COLLECTION_SCHEDULE_TYPES = {"daily", "weekly", "monthly", "cron"}
MAX_COLLECTION_LOOKBACK_DAYS = 31
DEFAULT_COLLECTION_DATE_PARAM = "biz_date"
DEFAULT_COLLECTION_READY_AFTER = "10:30"
DEFAULT_COLLECTION_RETRY_UNTIL = "18:30"
DEFAULT_COLLECTION_WINDOW_MINUTES = 180
DEFAULT_COLLECTION_PRIORITY = 50


def _first_not_none(values: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in values and values[key] is not None:
            return values[key]
    return None


def _safe_text(value: Any) -> str:
    return str(value or "").strip()


def _safe_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return default


def _safe_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _is_hhmm(value: Any) -> bool:
    text = _safe_text(value)
    parts = text.split(":", 1)
    if len(parts) != 2:
        return False
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError:
        return False
    return 0 <= hour <= 23 and 0 <= minute <= 59


def _schedule_from_collection_config(config: dict[str, Any]) -> tuple[str, str]:
    schedule_type = _safe_text(
        config.get("schedule_type") or config.get("scheduleType")
    ).lower()
    schedule_expr = _safe_text(
        config.get("schedule_expr") or config.get("schedule_expression")
    )
    if schedule_type and schedule_expr:
        return schedule_type, schedule_expr

    schedule = config.get("schedule")
    if isinstance(schedule, dict) and _safe_bool(schedule.get("enabled"), default=False):
        frequency = _safe_text(schedule.get("frequency")).lower()
        time_text = _safe_text(schedule.get("time") or schedule.get("time_of_day"))
        if frequency == "daily" and _is_hhmm(time_text):
            return "daily", time_text

    schedule_time = _safe_text(
        config.get("schedule_time")
        or config.get("scheduleTime")
        or config.get("daily_time")
        or config.get("dailyTime")
        or config.get("time")
    )
    if _is_hhmm(schedule_time):
        return "daily", schedule_time

    return "", ""


def _legacy_schedule(
    sync_strategy: dict[str, Any],
    config: dict[str, Any],
) -> tuple[str, str]:
    schedule_type = _safe_text(
        sync_strategy.get("schedule_type") or sync_strategy.get("scheduleType")
    ).lower()
    schedule_expr = _safe_text(
        sync_strategy.get("schedule_expr")
        or sync_strategy.get("schedule_expression")
        or sync_strategy.get("scheduleExpr")
    )
    if schedule_type and schedule_expr:
        return schedule_type, schedule_expr
    return _schedule_from_collection_config(config)


def _normalized_schedule_policy(
    sync_strategy: dict[str, Any],
    config: dict[str, Any],
) -> tuple[dict[str, Any], bool, str, str]:
    raw_policy = sync_strategy.get("schedule_policy")
    has_new_policy = isinstance(raw_policy, dict)
    legacy_type, legacy_expr = _legacy_schedule(sync_strategy, config)
    invalid_legacy_daily_expr = (
        not has_new_policy
        and legacy_type == "daily"
        and bool(legacy_expr)
        and not _is_hhmm(legacy_expr)
    )
    policy = dict(raw_policy) if has_new_policy else {}

    enabled = _safe_bool(
        policy.get("enabled"),
        default=(
            bool(legacy_type and legacy_expr) and not invalid_legacy_daily_expr
            if not has_new_policy
            else False
        ),
    )
    explicit_schedule_type = _safe_text(
        _first_not_none(policy, "schedule_type", "scheduleType")
    ).lower()
    schedule_type = explicit_schedule_type or legacy_type or "daily"
    schedule_type_is_allowed = schedule_type in ALLOWED_COLLECTION_SCHEDULE_TYPES

    ready_after = _safe_text(policy.get("ready_after") or policy.get("readyAfter"))
    if not _is_hhmm(ready_after):
        ready_after = (
            legacy_expr
            if schedule_type == "daily" and _is_hhmm(legacy_expr)
            else DEFAULT_COLLECTION_READY_AFTER
        )

    schedule_expr = _safe_text(
        policy.get("schedule_expr")
        or policy.get("schedule_expression")
        or policy.get("scheduleExpr")
    )
    if schedule_type == "daily":
        if not _is_hhmm(schedule_expr):
            schedule_expr = "" if invalid_legacy_daily_expr else ready_after
    elif not schedule_expr:
        explicit_non_daily_policy = (
            has_new_policy
            and explicit_schedule_type in ALLOWED_COLLECTION_SCHEDULE_TYPES
            and explicit_schedule_type != "daily"
        )
        if not explicit_non_daily_policy:
            schedule_expr = legacy_expr

    retry_until = _safe_text(policy.get("retry_until") or policy.get("retryUntil"))
    if not _is_hhmm(retry_until):
        retry_until = DEFAULT_COLLECTION_RETRY_UNTIL

    has_effective_schedule = enabled and schedule_type_is_allowed and bool(schedule_expr)
    normalized = {
        "enabled": has_effective_schedule,
        "schedule_type": schedule_type,
        "schedule_expr": schedule_expr,
        "ready_after": ready_after,
        "window_minutes": _safe_int(
            _first_not_none(policy, "window_minutes", "windowMinutes"),
            default=DEFAULT_COLLECTION_WINDOW_MINUTES if has_new_policy else 0,
            minimum=0,
            maximum=1440,
        ),
        "retry_until": retry_until,
        "priority": _safe_int(
            policy.get("priority"),
            default=DEFAULT_COLLECTION_PRIORITY,
            minimum=0,
            maximum=100,
        ),
    }
    return normalized, has_effective_schedule, schedule_type, schedule_expr


def resolve_collection_policy(
    sync_strategy: dict[str, Any] | None,
    collection_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve a dataset sync strategy into the policy shape consumed by finance-cron."""
    strategy = dict(sync_strategy or {})
    config = dict(collection_config or {})
    schedule_policy, has_schedule, schedule_type, schedule_expr = _normalized_schedule_policy(
        strategy,
        config,
    )
    date_param = _safe_text(
        strategy.get("date_param")
        or strategy.get("dateParam")
        or strategy.get("date_field")
        or config.get("collection_date_field")
        or config.get("date_field")
        or DEFAULT_COLLECTION_DATE_PARAM
    )
    return {
        "mode": _safe_text(strategy.get("mode")) or "browser_playbook",
        "date_param": date_param,
        "date_field": date_param,
        "lookback_days": _safe_int(
            _first_not_none(strategy, "lookback_days", "lookbackDays"),
            default=1,
            minimum=1,
            maximum=MAX_COLLECTION_LOOKBACK_DAYS,
        ),
        "force_recollect": _safe_bool(
            _first_not_none(strategy, "force_recollect", "forceRecollect"),
            default=False,
        ),
        "schedule_policy": schedule_policy,
        "schedule_type": schedule_type if has_schedule else "",
        "schedule_expr": schedule_expr if has_schedule else "",
        "ready_after": schedule_policy["ready_after"],
        "window_minutes": schedule_policy["window_minutes"],
        "retry_until": schedule_policy["retry_until"],
        "priority": schedule_policy["priority"],
        "has_effective_schedule": has_schedule,
    }


def build_browser_collection_sync_strategy(policy: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize operator input into the persisted browser collection sync_strategy."""
    resolved = resolve_collection_policy(
        {
            "mode": "browser_playbook",
            **dict(policy or {}),
        },
        {},
    )
    schedule_policy = dict(resolved["schedule_policy"])
    if (
        not isinstance((policy or {}).get("schedule_policy"), dict)
        and not schedule_policy["enabled"]
    ):
        schedule_policy["window_minutes"] = DEFAULT_COLLECTION_WINDOW_MINUTES

    return {
        "mode": "browser_playbook",
        "date_param": resolved["date_param"] or DEFAULT_COLLECTION_DATE_PARAM,
        "lookback_days": resolved["lookback_days"],
        "force_recollect": resolved["force_recollect"],
        "schedule_policy": schedule_policy,
    }
