from __future__ import annotations

import copy
import re
from typing import Any

from tools.collection_policy import build_browser_collection_sync_strategy


_SPACE_RE = re.compile(r"\s+")


def normalize_shop_name(value: Any) -> str:
    """Normalize a user-entered shop name used for titles and duplicate detection."""
    name = _SPACE_RE.sub(" ", str(value or "").strip())
    if not name:
        raise ValueError("店铺名称不能为空")
    if len(name) > 120:
        raise ValueError("店铺名称不能超过 120 个字符")
    return name


def shop_key(value: Any) -> str:
    return normalize_shop_name(value).casefold()


def build_task_name(shop_name: Any, template: dict[str, Any]) -> str:
    suffix = str(template.get("task_name_suffix") or "").strip()
    if not suffix:
        raise ValueError("系统模板缺少任务名称后缀")
    return f"{normalize_shop_name(shop_name)}{suffix}"


def normalize_policy_override(
    template: dict[str, Any],
    override: dict[str, Any] | None,
) -> dict[str, Any]:
    defaults = copy.deepcopy(template.get("recommended_policy") or {})
    raw = dict(override or {})
    schedule = dict(defaults.get("schedule_policy") or {})
    ready_after = raw.get("ready_after", schedule.get("ready_after"))
    schedule.update(
        {
            "enabled": raw.get("enabled", schedule.get("enabled", False)),
            "schedule_type": "daily",
            "ready_after": ready_after,
            "schedule_expr": ready_after,
            "window_minutes": raw.get(
                "window_minutes", schedule.get("window_minutes", 180)
            ),
            "retry_until": raw.get(
                "retry_until", schedule.get("retry_until", "18:30")
            ),
            "priority": raw.get("priority", schedule.get("priority", 50)),
        }
    )
    return build_browser_collection_sync_strategy(
        {
            **defaults,
            "lookback_days": raw.get(
                "lookback_days", defaults.get("lookback_days", 1)
            ),
            "force_recollect": raw.get(
                "force_recollect", defaults.get("force_recollect", False)
            ),
            "schedule_policy": schedule,
        }
    )


def safe_template_list_item(template: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "template_key",
        "version",
        "platform_code",
        "business_type",
        "display_name",
        "task_name_suffix",
        "description",
        "status",
        "change_summary",
        "verified_at",
    )
    return {key: template.get(key) for key in keys}


def safe_template_configuration(template: dict[str, Any]) -> dict[str, Any]:
    return {
        **safe_template_list_item(template),
        "credential_schema": copy.deepcopy(template.get("credential_schema") or {}),
        "recommended_policy": copy.deepcopy(
            template.get("recommended_policy") or {}
        ),
    }


def instantiate_template(
    *,
    template: dict[str, Any],
    shop_name: Any,
    policy_override: dict[str, Any] | None,
    handoff: dict[str, Any],
) -> dict[str, Any]:
    normalized_shop = normalize_shop_name(shop_name)
    playbook = copy.deepcopy(template.get("playbook_body") or {})
    if not playbook:
        raise ValueError("系统模板缺少 Playbook 内容")
    template_key = str(template.get("template_key") or "").strip()
    version = int(template.get("version") or 0)
    if not template_key or version <= 0:
        raise ValueError("系统模板标识或版本无效")

    return {
        "shop_name": normalized_shop,
        "shop_key": shop_key(normalized_shop),
        "title": build_task_name(normalized_shop, template),
        "template_key": template_key,
        "template_version": version,
        "template_snapshot": safe_template_configuration(template),
        "playbook_snapshot": playbook,
        "policy_snapshot": normalize_policy_override(template, policy_override),
        "handoff_channel_config_id": str(
            handoff.get("channel_config_id") or ""
        ).strip(),
        "handoff_owner": copy.deepcopy(handoff.get("owner") or {}),
        "runtime_params": {"shop_name": normalized_shop},
    }
