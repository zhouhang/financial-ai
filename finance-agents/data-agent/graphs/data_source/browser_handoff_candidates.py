"""Company-scoped captcha handoff directory lookup helpers."""

from __future__ import annotations

from typing import Any

from services.notifications import get_notification_adapter
from services.notifications.repository import load_company_channel_config_by_id


def _text(value: Any) -> str:
    return str(value or "").strip()


def _organization_label(channel_config: Any) -> str:
    return (
        _text(getattr(channel_config, "name", ""))
        or _text(getattr(channel_config, "channel_code", ""))
        or "当前组织"
    )


def _mask_mobile(value: Any) -> str:
    digits = "".join(char for char in _text(value) if char.isdigit())
    if len(digits) >= 7:
        return f"{digits[:3]}****{digits[-4:]}"
    if len(digits) >= 4:
        return f"****{digits[-4:]}"
    return ""


def _format_candidate(user: Any, *, fallback_name: str = "") -> dict[str, Any]:
    identifier = _text(getattr(user, "user_id", ""))
    display_name = (
        _text(getattr(user, "display_name", ""))
        or _text(fallback_name)
        or identifier
    )
    organization = _text(getattr(user, "organization", ""))
    departments = [
        _text(item)
        for item in list(getattr(user, "departments", []) or [])
        if _text(item)
    ]
    mobile_masked = _mask_mobile(getattr(user, "mobile", ""))
    label_parts = [display_name]
    if departments:
        label_parts.append(" / ".join(departments))
    if organization:
        label_parts.append(organization)
    if mobile_masked:
        label_parts.append(mobile_masked)
    if identifier:
        short_identifier = identifier[-6:]
        label_parts.append(f"ID后{len(short_identifier)}位 {short_identifier}")
    return {
        "display_name": display_name,
        "identifier": identifier,
        "organization": organization,
        "departments": departments,
        "mobile_masked": mobile_masked,
        "disambiguation_label": " · ".join(label_parts),
    }


def load_enabled_company_channel(*, company_id: str, channel_config_id: str):
    """Load an enabled channel only when it belongs to the current company."""
    normalized_company_id = _text(company_id)
    normalized_channel_id = _text(channel_config_id)
    if not normalized_company_id or not normalized_channel_id:
        return None
    channel = load_company_channel_config_by_id(channel_id=normalized_channel_id)
    if channel is None:
        return None
    if _text(getattr(channel, "company_id", "")) != normalized_company_id:
        return None
    if not bool(getattr(channel, "is_enabled", False)):
        return None
    return channel


def search_candidates(
    *,
    company_id: str,
    channel_config_id: str,
    query: str,
    mobile: str,
) -> dict[str, Any]:
    channel = load_enabled_company_channel(
        company_id=company_id,
        channel_config_id=channel_config_id,
    )
    if channel is None:
        raise ValueError("所选协作通道不存在或不可用")

    normalized_query = _text(query)
    normalized_mobile = _text(mobile)
    if not (normalized_query or normalized_mobile):
        raise ValueError("请输入验证码协助人姓名或手机号")

    adapter = get_notification_adapter(
        provider=_text(getattr(channel, "provider", "")),
        company_id=_text(company_id),
        channel_config=channel,
    )
    resolved = (
        adapter.resolve_user(mobile=normalized_mobile)
        if normalized_mobile
        else adapter.resolve_user(keyword=normalized_query)
    )
    organization = _organization_label(channel)
    if not resolved.success:
        return {
            "success": True,
            "organization": organization,
            "candidates": [],
            "message": resolved.message or f"未找到匹配的验证码协助人: {normalized_mobile or normalized_query}",
        }

    candidates = [
        _format_candidate(user, fallback_name=normalized_query or normalized_mobile)
        for user in list(resolved.users or [])
        if _text(getattr(user, "user_id", ""))
    ]
    return {
        "success": True,
        "organization": organization,
        "candidates": candidates,
        "message": "ok" if candidates else f"未找到匹配的验证码协助人: {normalized_mobile or normalized_query}",
    }


def resolve_stable_owner(
    *,
    company_id: str,
    channel_config_id: str,
    owner: dict[str, Any],
) -> dict[str, Any]:
    """Re-resolve a selected stable user id immediately before registration."""
    channel = load_enabled_company_channel(
        company_id=company_id,
        channel_config_id=channel_config_id,
    )
    if channel is None:
        raise ValueError("所选协作通道不存在或不可用")

    identifier = _text((owner or {}).get("identifier"))
    if not identifier:
        raise ValueError("请选择验证码协助人")

    adapter = get_notification_adapter(
        provider=_text(getattr(channel, "provider", "")),
        company_id=_text(company_id),
        channel_config=channel,
    )
    resolved = adapter.resolve_user(user_id=identifier)
    resolved_user = resolved.resolved_user
    if resolved_user is None and len(resolved.users or []) == 1:
        resolved_user = resolved.users[0]
    if not resolved.success or resolved_user is None:
        raise ValueError("所选验证码协助人已不在当前协作通道组织中")
    if _text(getattr(resolved_user, "user_id", "")) != identifier:
        raise ValueError("所选验证码协助人身份校验失败")

    return {
        "identifier": identifier,
        "display_name": (
            _text(getattr(resolved_user, "display_name", ""))
            or _text((owner or {}).get("display_name"))
            or identifier
        ),
        "provider": _text(getattr(channel, "provider", "")),
        "organization": _text(getattr(resolved_user, "organization", ""))
        or _organization_label(channel),
        "departments": [
            _text(item)
            for item in list(getattr(resolved_user, "departments", []) or [])
            if _text(item)
        ],
    }

