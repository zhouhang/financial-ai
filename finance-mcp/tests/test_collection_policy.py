from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

from tools.collection_policy import (
    MAX_COLLECTION_LOOKBACK_DAYS,
    build_browser_collection_sync_strategy,
    resolve_collection_policy,
)


def test_missing_policy_defaults_to_t_minus_one_without_schedule() -> None:
    policy = resolve_collection_policy({}, {})

    assert policy["lookback_days"] == 1
    assert policy["force_recollect"] is False
    assert policy["has_effective_schedule"] is False
    assert policy["schedule_policy"]["enabled"] is False


def test_legacy_schedule_keeps_t_minus_one_defaults() -> None:
    policy = resolve_collection_policy(
        {"schedule_type": "daily", "schedule_expr": "09:30"},
        {"date_field": "biz_date"},
    )

    assert policy["has_effective_schedule"] is True
    assert policy["schedule_type"] == "daily"
    assert policy["schedule_expr"] == "09:30"
    assert policy["date_param"] == "biz_date"
    assert policy["lookback_days"] == 1
    assert policy["force_recollect"] is False
    assert policy["schedule_policy"]["enabled"] is True
    assert policy["schedule_policy"]["ready_after"] == "09:30"
    assert policy["schedule_policy"]["window_minutes"] == 0


def test_invalid_legacy_daily_expression_is_ineffective() -> None:
    policy = resolve_collection_policy(
        {"schedule_type": "daily", "schedule_expr": "not-a-time"},
        {},
    )

    assert policy["has_effective_schedule"] is False
    assert policy["schedule_type"] == ""
    assert policy["schedule_expr"] == ""
    assert policy["schedule_policy"]["enabled"] is False


def test_invalid_legacy_schedule_type_is_ineffective() -> None:
    policy = resolve_collection_policy(
        {"schedule_type": "hourly", "schedule_expr": "0 * * * *"},
        {},
    )

    assert policy["has_effective_schedule"] is False
    assert policy["schedule_type"] == ""
    assert policy["schedule_expr"] == ""
    assert policy["schedule_policy"]["enabled"] is False
    assert policy["schedule_policy"]["schedule_type"] == "hourly"


def test_schedule_policy_overrides_legacy_schedule_and_clamps_values() -> None:
    policy = resolve_collection_policy(
        {
            "mode": "browser_playbook",
            "schedule_type": "daily",
            "schedule_expr": "08:00",
            "lookback_days": 999,
            "force_recollect": True,
            "schedule_policy": {
                "enabled": True,
                "schedule_type": "daily",
                "ready_after": "10:30",
                "window_minutes": 180,
                "retry_until": "19:15",
                "priority": 88,
            },
        },
        {},
    )

    assert policy["has_effective_schedule"] is True
    assert policy["schedule_type"] == "daily"
    assert policy["schedule_expr"] == "10:30"
    assert policy["lookback_days"] == MAX_COLLECTION_LOOKBACK_DAYS
    assert policy["force_recollect"] is True
    assert policy["schedule_policy"] == {
        "enabled": True,
        "schedule_type": "daily",
        "schedule_expr": "10:30",
        "ready_after": "10:30",
        "window_minutes": 180,
        "retry_until": "19:15",
        "priority": 88,
    }


def test_schedule_policy_preserves_explicit_zero_window_minutes() -> None:
    policy = resolve_collection_policy(
        {
            "schedule_policy": {
                "enabled": True,
                "schedule_type": "daily",
                "ready_after": "10:30",
                "window_minutes": 0,
            },
        },
        {},
    )

    assert policy["schedule_policy"]["window_minutes"] == 0
    assert policy["window_minutes"] == 0


def test_invalid_schedule_policy_type_is_ineffective() -> None:
    policy = resolve_collection_policy(
        {
            "schedule_policy": {
                "enabled": True,
                "schedule_type": "hourly",
            },
        },
        {},
    )

    assert policy["has_effective_schedule"] is False
    assert policy["schedule_type"] == ""
    assert policy["schedule_expr"] == ""
    assert policy["schedule_policy"]["enabled"] is False
    assert policy["schedule_policy"]["schedule_type"] == "hourly"


def test_enabled_cron_schedule_policy_without_expr_is_disabled() -> None:
    policy = resolve_collection_policy(
        {
            "schedule_policy": {
                "enabled": True,
                "schedule_type": "cron",
            },
        },
        {},
    )

    assert policy["has_effective_schedule"] is False
    assert policy["schedule_policy"]["enabled"] is False
    assert policy["schedule_type"] == ""
    assert policy["schedule_expr"] == ""


def test_explicit_cron_policy_without_expr_does_not_inherit_legacy_expr() -> None:
    policy = resolve_collection_policy(
        {
            "schedule_type": "daily",
            "schedule_expr": "08:00",
            "schedule_policy": {
                "enabled": True,
                "schedule_type": "cron",
            },
        },
        {},
    )

    assert policy["has_effective_schedule"] is False
    assert policy["schedule_policy"]["enabled"] is False
    assert policy["schedule_type"] == ""
    assert policy["schedule_expr"] == ""


def test_enabled_cron_schedule_policy_with_expr_stays_enabled() -> None:
    policy = resolve_collection_policy(
        {
            "schedule_policy": {
                "enabled": True,
                "schedule_type": "cron",
                "schedule_expr": "0 10 * * *",
            },
        },
        {},
    )

    assert policy["has_effective_schedule"] is True
    assert policy["schedule_policy"]["enabled"] is True
    assert policy["schedule_type"] == "cron"
    assert policy["schedule_expr"] == "0 10 * * *"


def test_legacy_collection_config_schedule_time_of_day_alias() -> None:
    policy = resolve_collection_policy(
        {},
        {"schedule": {"enabled": True, "frequency": "daily", "time_of_day": "09:45"}},
    )

    assert policy["has_effective_schedule"] is True
    assert policy["schedule_type"] == "daily"
    assert policy["schedule_expr"] == "09:45"


def test_legacy_collection_config_top_level_time_alias() -> None:
    policy = resolve_collection_policy({}, {"time": "07:30"})

    assert policy["has_effective_schedule"] is True
    assert policy["schedule_type"] == "daily"
    assert policy["schedule_expr"] == "07:30"


def test_malformed_schedule_policy_resolves_to_safe_defaults() -> None:
    policy = resolve_collection_policy({"schedule_policy": "not-a-dict"}, {})

    assert policy["lookback_days"] == 1
    assert policy["force_recollect"] is False
    assert policy["has_effective_schedule"] is False
    assert policy["schedule_policy"] == {
        "enabled": False,
        "schedule_type": "daily",
        "schedule_expr": "10:30",
        "ready_after": "10:30",
        "window_minutes": 0,
        "retry_until": "18:30",
        "priority": 50,
    }


def test_build_browser_collection_sync_strategy_preserves_blank_as_safe_default() -> None:
    strategy = build_browser_collection_sync_strategy({})

    assert strategy == {
        "mode": "browser_playbook",
        "date_param": "biz_date",
        "lookback_days": 1,
        "force_recollect": False,
        "schedule_policy": {
            "enabled": False,
            "schedule_type": "daily",
            "schedule_expr": "10:30",
            "ready_after": "10:30",
            "window_minutes": 180,
            "retry_until": "18:30",
            "priority": 50,
        },
    }
