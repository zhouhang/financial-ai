from __future__ import annotations

from typing import Any


ALLOWED_STATUSES = {
    "clarifying",
    "connecting_agent",
    "exploring",
    "waiting_agent",
    "paused",
    "human_control",
    "result_review",
    "compiling",
    "draft_ready",
    "validating",
    "ready_to_publish",
    "published",
    "failed",
    "cancelled",
}


def normalize_create_command(value: dict[str, Any]) -> dict[str, Any]:
    goal = str(value.get("natural_language_goal") or "").strip()
    if not goal:
        raise ValueError("自然语言目标不能为空")

    mode = str(value.get("mode") or "create").strip().lower()
    if mode not in {"create", "regenerate"}:
        raise ValueError("mode 必须是 create 或 regenerate")

    base_template_version = value.get("base_template_version") or None
    if base_template_version is not None:
        try:
            base_template_version = int(base_template_version)
        except (TypeError, ValueError) as exc:
            raise ValueError("base_template_version 必须是正整数") from exc
        if base_template_version <= 0:
            raise ValueError("base_template_version 必须是正整数")

    template_key = str(value.get("template_key") or "").strip() or None
    if mode == "regenerate" and (not template_key or base_template_version is None):
        raise ValueError("重新生成模板时必须提供 template_key 和 base_template_version")

    return {
        "mode": mode,
        "template_key": template_key,
        "base_template_version": base_template_version,
        "natural_language_goal": goal,
        "browser_profile_reference": str(
            value.get("browser_profile_reference") or ""
        ).strip()
        or None,
        "created_by": str(value.get("created_by") or "").strip() or None,
    }


def safe_session(row: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "id",
        "mode",
        "template_key",
        "base_template_version",
        "status",
        "natural_language_goal",
        "extracted_business_spec",
        "browser_agent_id",
        "browser_profile_reference",
        "provider_session_id",
        "control_actor",
        "current_error",
        "created_by",
        "created_at",
        "updated_at",
        "expires_at",
        "result_contract",
        "result_confirmed_at",
        "published_template_version",
        "instruction_revision",
        "agent_cleanup_confirmed",
    }
    return {key: row.get(key) for key in allowed if key in row}
