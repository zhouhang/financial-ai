from __future__ import annotations

from typing import Any

from mcp import Tool

from auth.jwt_utils import get_user_from_token
from browser_playbook import authoring_repository as repository
from browser_playbook.authoring_models import ALLOWED_STATUSES, normalize_create_command


AUTHORING_TOOL_NAMES = {
    "browser_template_authoring_session_create",
    "browser_template_authoring_session_get",
    "browser_template_authoring_session_update",
    "browser_template_authoring_event_append",
    "browser_template_authoring_session_cancel",
}

UPDATABLE_SESSION_FIELDS = {
    "status",
    "browser_agent_id",
    "provider_session_id",
    "control_actor",
    "current_error",
    "extracted_business_spec",
}
ALLOWED_CONTROL_ACTORS = {"agent", "none"}
ALLOWED_EVENT_ACTORS = {"admin", "agent", "browser_agent", "system"}
FORBIDDEN_SUMMARY_KEYS = {"password", "cookie", "token", "authorization", "api_key"}


def create_tools() -> list[Tool]:
    auth_token = {"type": "string", "description": "登录或系统访问 token"}
    session_id = {"type": "string", "description": "模板制作会话 ID"}
    return [
        Tool(
            name="browser_template_authoring_session_create",
            description="创建浏览器系统模板制作会话，仅平台管理员可用。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "natural_language_goal": {"type": "string", "maxLength": 12000},
                    "mode": {"type": "string", "enum": ["create", "regenerate"]},
                    "template_key": {"type": "string"},
                    "base_template_version": {"type": "integer", "minimum": 1},
                    "browser_profile_reference": {"type": "string"},
                },
                "required": ["auth_token", "natural_language_goal"],
            },
        ),
        Tool(
            name="browser_template_authoring_session_get",
            description="读取模板制作会话及其持久化事件摘要。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "session_id": session_id,
                    "after_sequence_no": {"type": "integer", "minimum": 0},
                },
                "required": ["auth_token", "session_id"],
            },
        ),
        Tool(
            name="browser_template_authoring_session_update",
            description="更新模板制作会话的运行状态或业务规格。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "session_id": session_id,
                    "patch": {"type": "object"},
                },
                "required": ["auth_token", "session_id", "patch"],
            },
        ),
        Tool(
            name="browser_template_authoring_event_append",
            description="追加不含凭证、Cookie 或 token 的模板制作事件摘要。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": auth_token,
                    "session_id": session_id,
                    "event_type": {"type": "string"},
                    "actor": {"type": "string", "enum": sorted(ALLOWED_EVENT_ACTORS)},
                    "summary": {"type": "object"},
                },
                "required": ["auth_token", "session_id", "event_type", "actor", "summary"],
            },
        ),
        Tool(
            name="browser_template_authoring_session_cancel",
            description="取消模板制作会话，仅平台管理员可用。",
            inputSchema={
                "type": "object",
                "properties": {"auth_token": auth_token, "session_id": session_id},
                "required": ["auth_token", "session_id"],
            },
        ),
    ]


def _require_super_admin(auth_token: str) -> dict[str, Any]:
    user = get_user_from_token(str(auth_token or ""))
    if not user or str(user.get("role") or "").lower() != "super_admin":
        raise PermissionError("仅平台管理员可以制作系统模板")
    return user


def _require_authoring_actor(auth_token: str) -> dict[str, Any]:
    user = get_user_from_token(str(auth_token or ""))
    role = str((user or {}).get("role") or "").lower()
    if role not in {"super_admin", "system"}:
        raise PermissionError("无权更新模板制作会话")
    return user or {}


def _contains_forbidden_summary_key(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).strip().lower() in FORBIDDEN_SUMMARY_KEYS:
                return True
            if _contains_forbidden_summary_key(item):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_contains_forbidden_summary_key(item) for item in value)
    return False


def _normalize_patch(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("patch 必须是对象")
    unsupported = sorted(set(value) - UPDATABLE_SESSION_FIELDS)
    if unsupported:
        raise ValueError(f"不允许更新字段: {', '.join(unsupported)}")

    patch = dict(value)
    if "status" in patch and patch["status"] not in ALLOWED_STATUSES:
        raise ValueError("无效的模板制作会话状态")
    if "control_actor" in patch and patch["control_actor"] not in ALLOWED_CONTROL_ACTORS:
        raise ValueError("control_actor 必须是 agent 或 none")
    if "extracted_business_spec" in patch and not isinstance(
        patch["extracted_business_spec"], dict
    ):
        raise ValueError("extracted_business_spec 必须是对象")
    return patch


async def handle_tool_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        if name == "browser_template_authoring_session_create":
            user = _require_super_admin(arguments.get("auth_token", ""))
            command = normalize_create_command(
                {**arguments, "created_by": user.get("user_id") or user.get("id")}
            )
            return {"success": True, "session": repository.create_session(command)}

        if name == "browser_template_authoring_session_get":
            _require_super_admin(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            if not session_id:
                raise ValueError("session_id 不能为空")
            session = repository.get_session(session_id)
            if not session:
                raise ValueError("模板制作会话不存在")
            events = repository.list_events(
                session_id,
                after_sequence_no=int(arguments.get("after_sequence_no") or 0),
            )
            return {"success": True, "session": session, "events": events}

        if name == "browser_template_authoring_session_update":
            _require_authoring_actor(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            if not session_id:
                raise ValueError("session_id 不能为空")
            session = repository.update_session(
                session_id, _normalize_patch(arguments.get("patch"))
            )
            if not session:
                raise ValueError("模板制作会话不存在")
            return {"success": True, "session": session}

        if name == "browser_template_authoring_event_append":
            _require_authoring_actor(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            event_type = str(arguments.get("event_type") or "").strip()
            actor = str(arguments.get("actor") or "").strip().lower()
            summary = arguments.get("summary")
            if not session_id or not event_type:
                raise ValueError("session_id 和 event_type 不能为空")
            if actor not in ALLOWED_EVENT_ACTORS:
                raise ValueError("无效的事件 actor")
            if not isinstance(summary, dict):
                raise ValueError("summary 必须是对象")
            if _contains_forbidden_summary_key(summary):
                raise ValueError("事件摘要不能包含凭证、Cookie 或 token")
            event = repository.append_event(
                session_id=session_id,
                event_type=event_type,
                actor=actor,
                summary=summary,
            )
            return {"success": True, "event": event}

        if name == "browser_template_authoring_session_cancel":
            _require_super_admin(arguments.get("auth_token", ""))
            session_id = str(arguments.get("session_id") or "").strip()
            if not session_id:
                raise ValueError("session_id 不能为空")
            session = repository.update_session(
                session_id,
                {"status": "cancelled", "control_actor": "none", "current_error": ""},
            )
            if not session:
                raise ValueError("模板制作会话不存在")
            return {"success": True, "session": session}

        return {"success": False, "error": f"未知工具: {name}"}
    except (PermissionError, ValueError) as exc:
        return {"success": False, "error": str(exc)}
