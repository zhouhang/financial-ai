"""Realtime routing for browser template authoring sessions.

Only transient connection state and the latest browser frame live here. Durable
session state and event summaries are written through finance-mcp.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qsl, urlparse

import jwt

from services import browser_model_proxy
from services.browser_handoff_notifications import (
    build_handoff_link,
    notify_authoring_handoff_link,
)
from tools.mcp_client import (
    browser_authoring_event_append,
    browser_authoring_recoverable_list,
    browser_authoring_result_candidate_record,
    browser_authoring_session_update,
    browser_authoring_trace_append,
    browser_authoring_validation_record,
    call_mcp_tool,
)

logger = logging.getLogger(__name__)

SendJson = Callable[[dict[str, Any]], Awaitable[None]]

JWT_SECRET = os.getenv("JWT_SECRET", "tally-secret-change-in-production")
JWT_ALGORITHM = "HS256"
STREAM_TOKEN_ROLE = "browser_template_stream"
UNSAFE_AUTHORING_ERROR_MESSAGE = (
    "登录信息脱敏校验未通过，模板制作已安全停止，请重新开始"
)
REDACTED_AUTHORING_ASSISTANT_TEXT = "Agent 正在继续操作，登录信息已隐藏。"

_AGENT_MESSAGE_TYPES = {
    "authoring_command_ack",
    "authoring_status",
    "authoring_assistant_delta",
    "authoring_tool_started",
    "authoring_tool_completed",
    "authoring_provider_session",
    "authoring_tool_call",
    "authoring_tool_result",
    "authoring_done",
    "authoring_frame",
    "authoring_error",
    "authoring_trace",
    "authoring_result_candidate",
    "authoring_validation_result",
    "authoring_handoff_requested",
}
_COMMAND_ACK_TIMEOUT_SECONDS = 15.0
RELIABLE_AUTHORING_MESSAGE_TYPES = {
    "authoring_status",
    "authoring_result_candidate",
    "authoring_validation_result",
    "authoring_handoff_requested",
}

PERSISTABLE_AUTHORING_STATUSES = {
    "clarifying",
    "connecting_agent",
    "exploring",
    "waiting_agent",
    "paused",
    "failed",
    "cancelled",
    "human_control",
    "result_review",
    "compiling",
    "draft_ready",
    "validating",
    "ready_to_publish",
    "published",
}


class AuthoringGatewayError(RuntimeError):
    """Base error for authoring connection failures."""


class AgentUnavailableError(AuthoringGatewayError):
    """The selected browser-agent is no longer connected."""


class AgentAlreadyConnectedError(AuthoringGatewayError):
    """A live browser-agent already owns the requested agent id."""


class ControllerAlreadyConnectedError(AuthoringGatewayError):
    """A workbench controller is already attached to the session."""


class AgentMessageDeliveryError(AuthoringGatewayError):
    """A reliable browser-agent event was not durably accepted."""


class _ValidationPersistenceError(AuthoringGatewayError):
    """A validation result was not durably accepted by finance-mcp."""


class _CandidatePersistenceError(AuthoringGatewayError):
    """A result candidate was not durably accepted by finance-mcp."""


class _UnsafeAuthoringPayloadError(AuthoringGatewayError):
    """An authoring event contains a credential-like key or value."""


@dataclass
class AuthoringAgentPeer:
    agent_id: str
    capabilities: dict[str, Any]
    send_event: SendJson
    token: str = ""


@dataclass
class AuthoringController:
    session_id: str
    controller_id: str
    send_json: SendJson


_agents: dict[str, AuthoringAgentPeer] = {}
_session_agents: dict[str, str] = {}
_controllers: dict[str, AuthoringController] = {}
_latest_frames: dict[str, dict[str, Any]] = {}
_latest_statuses: dict[str, dict[str, Any]] = {}
_latest_candidates: dict[str, dict[str, Any]] = {}
_state_revisions: dict[str, int] = {}
_session_instruction_revisions: dict[str, int] = {}
_pending_cancellations: set[str] = set()
_confirmed_cancellations: set[str] = set()
_active_handoffs: dict[str, str] = {}
_tool_names: dict[tuple[str, str], str] = {}
_processed_delivery_ids: set[tuple[str, str, str]] = set()
_pending_command_acks: dict[
    tuple[str, str], tuple[str, asyncio.Future[bool]]
] = {}
_rejected_registration_tasks: set[tuple[str, asyncio.Task[Any]]] = set()
_lock = asyncio.Lock()


def reset_for_tests() -> None:
    _agents.clear()
    _session_agents.clear()
    _controllers.clear()
    _latest_frames.clear()
    _latest_statuses.clear()
    _latest_candidates.clear()
    _state_revisions.clear()
    _session_instruction_revisions.clear()
    _pending_cancellations.clear()
    _confirmed_cancellations.clear()
    _active_handoffs.clear()
    _tool_names.clear()
    _processed_delivery_ids.clear()
    for _session_id, future in _pending_command_acks.values():
        if not future.done():
            future.cancel()
    _pending_command_acks.clear()
    _rejected_registration_tasks.clear()


async def _handle_authoring_handoff_requested(
    *,
    agent_id: str,
    token: str,
    session_id: str,
    msg: dict[str, Any],
) -> None:
    challenge_type = str(
        msg.get("challenge_type") or "RISK_VERIFICATION"
    ).strip().upper()
    if challenge_type not in {
        "SLIDER_CAPTCHA",
        "SMS_OTP",
        "QR_CONFIRMATION",
        "CAPTCHA",
        "RISK_VERIFICATION",
    }:
        challenge_type = "RISK_VERIFICATION"
    created = await call_mcp_tool(
        "browser_handoff_session_create",
        {
            "worker_token": token,
            "context_type": "authoring_session",
            "context_id": session_id,
            "agent_id": agent_id,
            "profile_key": "浏览器模板制作",
            "reason": challenge_type,
            "expires_in_seconds": int(
                os.getenv("HANDOFF_LINK_TTL_SECONDS", "10800")
            ),
        },
    )
    if not isinstance(created, dict) or created.get("success") is not True:
        raise AgentMessageDeliveryError(
            str((created or {}).get("error") or "创建模板制作远程接管失败")
        )
    handoff_token = str(created.get("handoff_token") or "")
    if not handoff_token:
        raise AgentMessageDeliveryError("模板制作远程接管缺少链接令牌")
    handoff_session_id = str(created.get("handoff_session_id") or "")
    if not handoff_session_id:
        raise AgentMessageDeliveryError("模板制作远程接管缺少会话 ID")
    async with _lock:
        _active_handoffs[session_id] = handoff_session_id
    link = build_handoff_link(handoff_token)
    if not notify_authoring_handoff_link(
        session_id=session_id,
        handoff_session_id=handoff_session_id,
        challenge_type=challenge_type,
        link=link,
    ):
        raise AgentMessageDeliveryError("钉钉远程接管链接发送失败")
    persisted = await browser_authoring_event_append(
        token,
        session_id,
        "handoff_requested",
        "browser_agent",
        {
            "challenge_type": challenge_type,
            "handoff_session_id": handoff_session_id,
            "notified": True,
        },
    )
    if not isinstance(persisted, dict) or persisted.get("success") is not True:
        raise AgentMessageDeliveryError("远程接管事件持久化失败")


def create_stream_token(
    *,
    session_id: str,
    user_id: str,
    ttl_seconds: int = 1800,
) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(user_id or "platform-admin"),
            "role": STREAM_TOKEN_ROLE,
            "authoring_session_id": str(session_id),
            "iat": now,
            "exp": now + timedelta(seconds=max(60, int(ttl_seconds))),
            "jti": str(uuid.uuid4()),
        },
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )


def _clear_session_cache_locked(session_id: str) -> None:
    _latest_frames.pop(session_id, None)
    _latest_statuses.pop(session_id, None)
    _latest_candidates.pop(session_id, None)
    _state_revisions.pop(session_id, None)
    _session_instruction_revisions.pop(session_id, None)
    _active_handoffs.pop(session_id, None)
    for key in [item for item in _tool_names if item[0] == session_id]:
        _tool_names.pop(key, None)
    for key in [item for item in _processed_delivery_ids if item[1] == session_id]:
        _processed_delivery_ids.discard(key)


def verify_stream_token(token: str, *, session_id: str = "") -> dict[str, Any] | None:
    try:
        claims = jwt.decode(str(token or ""), JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.InvalidTokenError:
        return None
    bound_session_id = str(claims.get("authoring_session_id") or "")
    if claims.get("role") != STREAM_TOKEN_ROLE or not bound_session_id:
        return None
    if session_id and bound_session_id != str(session_id):
        return None
    return claims


async def register_agent(
    *,
    agent_id: str,
    capabilities: dict[str, Any],
    send_event: SendJson,
    token: str = "",
    active_sessions: list[dict[str, Any]] | None = None,
) -> None:
    peer = AuthoringAgentPeer(
        agent_id=str(agent_id),
        capabilities=dict(capabilities or {}),
        send_event=send_event,
        token=str(token or ""),
    )
    restored_bindings: dict[str, str] = {}
    restored_revisions: dict[str, int] = {}
    pending_cancellations: set[str] = set()
    async with _lock:
        if peer.agent_id in _agents:
            task = asyncio.current_task()
            if task is not None:
                _rejected_registration_tasks.add((peer.agent_id, task))
            raise AgentAlreadyConnectedError("该 browser-agent 已在线")
    if peer.token and bool(peer.capabilities.get("browser_template_authoring")):
        recovery = await browser_authoring_recoverable_list(peer.token, peer.agent_id)
        if not isinstance(recovery, dict) or recovery.get("success") is not True:
            raise AgentUnavailableError("无法恢复 browser-agent 模板制作会话")
        inventory = {
            str(item.get("session_id") or ""): int(
                item.get("instruction_revision") or 0
            )
            for item in (active_sessions or [])
            if isinstance(item, dict) and str(item.get("session_id") or "")
        }
        for session in recovery.get("sessions") or []:
            if not isinstance(session, dict):
                continue
            session_id = str(session.get("id") or "")
            if not session_id:
                continue
            status = str(session.get("status") or "")
            revision = int(session.get("instruction_revision") or 0)
            if revision > 0:
                restored_revisions[session_id] = revision
            if status in {"published", "cancelled", "failed"}:
                pending_cancellations.add(session_id)
                restored_bindings[session_id] = peer.agent_id
                continue
            if inventory.get(session_id) == revision:
                restored_bindings[session_id] = peer.agent_id
                continue
            failed = await browser_authoring_session_update(
                peer.token,
                session_id,
                {
                    "status": "failed",
                    "current_error": "browser-agent 重启，临时制作会话已失效，请重新开始",
                    "agent_cleanup_confirmed": False,
                },
                expected_statuses=[status],
                expected_instruction_revision=revision,
            )
            if not isinstance(failed, dict) or failed.get("success") is not True:
                raise AgentUnavailableError("无法关闭失效的模板制作会话")
            restored_bindings[session_id] = peer.agent_id
            pending_cancellations.add(session_id)
    async with _lock:
        if peer.agent_id in _agents:
            task = asyncio.current_task()
            if task is not None:
                _rejected_registration_tasks.add((peer.agent_id, task))
            raise AgentAlreadyConnectedError("该 browser-agent 已在线")
        _agents[peer.agent_id] = peer
        _session_agents.update(restored_bindings)
        _session_instruction_revisions.update(restored_revisions)
        _pending_cancellations.update(pending_cancellations)


async def unregister_agent(agent_id: str) -> None:
    normalized_agent_id = str(agent_id)
    async with _lock:
        task = asyncio.current_task()
        rejected_key = (normalized_agent_id, task) if task is not None else None
        if rejected_key is not None and rejected_key in _rejected_registration_tasks:
            _rejected_registration_tasks.discard(rejected_key)
            return
        _agents.pop(normalized_agent_id, None)
        pending_acks = [
            (key, future)
            for key, (_session_id, future) in _pending_command_acks.items()
            if key[0] == normalized_agent_id
        ]
        for key, _future in pending_acks:
            _pending_command_acks.pop(key, None)
        affected = [
            session_id
            for session_id, bound_agent_id in _session_agents.items()
            if bound_agent_id == normalized_agent_id
        ]
        controllers = [
            _controllers[session_id]
            for session_id in affected
            if session_id in _controllers
        ]
    for _key, future in pending_acks:
        if not future.done():
            future.set_exception(AgentUnavailableError("browser-agent 已离线"))
    for controller in controllers:
        await controller.send_json(
            {"type": "status", "session_id": controller.session_id, "status": "waiting_agent"}
        )


def select_authoring_agent() -> str:
    capable = sorted(
        peer.agent_id
        for peer in _agents.values()
        if bool(peer.capabilities.get("browser_template_authoring"))
    )
    return capable[0] if capable else ""


async def start_session(
    *,
    session_id: str,
    agent_id: str,
    command: dict[str, Any],
) -> None:
    async with _lock:
        agent = _agents.get(str(agent_id))
        if agent is not None:
            _session_agents[str(session_id)] = str(agent_id)
            instruction_revision = int(command.get("instruction_revision") or 0)
            if instruction_revision > 0:
                _session_instruction_revisions[str(session_id)] = instruction_revision
            _pending_cancellations.discard(str(session_id))
            _confirmed_cancellations.discard(str(session_id))
    if agent is None:
        raise AgentUnavailableError("browser-agent 已离线")
    await agent.send_event(
        {
            "type": "event",
            "event": "authoring_start",
            "session_id": str(session_id),
            **dict(command),
        }
    )


async def send_user_message(
    *, session_id: str, message: str, instruction_revision: int,
) -> None:
    async with _lock:
        if str(session_id) in _session_agents:
            current_revision = _session_instruction_revisions.get(
                str(session_id), 0
            )
            _session_instruction_revisions[str(session_id)] = max(
                current_revision,
                int(instruction_revision),
            )
    await _send_session_event(
        session_id=session_id,
        event="authoring_user_message",
        payload={
            "message": str(message),
            "instruction_revision": int(instruction_revision),
        },
    )


async def cancel_session(*, session_id: str) -> bool:
    normalized_session_id = str(session_id)
    async with _lock:
        if normalized_session_id in _confirmed_cancellations:
            return True
        _pending_cancellations.add(normalized_session_id)
        agent_id = _session_agents.get(normalized_session_id, "")
        agent = _agents.get(agent_id)
        handoff_session_id = _active_handoffs.get(
            normalized_session_id, ""
        )
        if agent is None:
            return False
    confirmed = await _send_confirmed_agent_command(
        agent=agent,
        session_id=normalized_session_id,
        event="authoring_cancel",
    )
    if not confirmed:
        return False
    if agent.token:
        cleanup_saved = await browser_authoring_session_update(
            agent.token,
            normalized_session_id,
            {"agent_cleanup_confirmed": True},
        )
        if (
            not isinstance(cleanup_saved, dict)
            or cleanup_saved.get("success") is not True
            or not bool(
                (cleanup_saved.get("session") or {}).get(
                    "agent_cleanup_confirmed"
                )
            )
        ):
            return False
    if handoff_session_id and agent.token:
        expired = await call_mcp_tool(
            "browser_handoff_session_expire",
            {
                "worker_token": agent.token,
                "handoff_session_id": handoff_session_id,
                "reason": "authoring_cancelled",
            },
        )
        if not isinstance(expired, dict) or expired.get("success") is not True:
            return False
    async with _lock:
        _pending_cancellations.discard(normalized_session_id)
        _confirmed_cancellations.add(normalized_session_id)
        _clear_session_cache_locked(normalized_session_id)
    return True


async def retry_pending_cancellations(*, agent_id: str) -> None:
    normalized_agent_id = str(agent_id)
    async with _lock:
        session_ids = sorted(
            session_id
            for session_id in _pending_cancellations
            if _session_agents.get(session_id) == normalized_agent_id
        )
    for session_id in session_ids:
        confirmed = await cancel_session(session_id=session_id)
        if not confirmed:
            logger.error(
                "重连后补发 browser authoring 清理未确认 session_id=%s agent_id=%s",
                session_id,
                normalized_agent_id,
            )


async def _send_confirmed_agent_command(
    *,
    agent: AuthoringAgentPeer,
    session_id: str,
    event: str,
) -> bool:
    command_id = str(uuid.uuid4())
    future = asyncio.get_running_loop().create_future()
    key = (agent.agent_id, command_id)
    async with _lock:
        if _agents.get(agent.agent_id) is not agent:
            return False
        _pending_command_acks[key] = (session_id, future)
    try:
        await agent.send_event({
            "type": "event",
            "event": event,
            "session_id": session_id,
            "command_id": command_id,
        })
        return await asyncio.wait_for(future, timeout=_COMMAND_ACK_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, AgentUnavailableError):
        return False
    except Exception:
        return False
    finally:
        async with _lock:
            _pending_command_acks.pop(key, None)


async def replay_session(*, session_id: str, payload: dict[str, Any]) -> None:
    await _send_session_event(session_id=session_id, event="authoring_replay", payload=payload)


async def sample_verify_session(*, session_id: str, payload: dict[str, Any]) -> None:
    await _send_session_event(session_id=session_id, event="authoring_sample_verify", payload=payload)


async def _send_session_event(
    *,
    session_id: str,
    event: str,
    payload: dict[str, Any],
    require_agent: bool = True,
) -> None:
    async with _lock:
        agent_id = _session_agents.get(str(session_id), "")
        agent = _agents.get(agent_id)
    if agent is None:
        if require_agent:
            raise AgentUnavailableError("制作会话绑定的 browser-agent 不在线")
        return
    event_payload = dict(payload)
    if event in {"authoring_resume", "authoring_user_message"}:
        event_payload["model_token"] = browser_model_proxy.create_model_token(
            session_id=str(session_id),
            agent_id=agent_id,
        )
    await agent.send_event(
        {
            "type": "event",
            "event": event,
            "session_id": str(session_id),
            **event_payload,
        }
    )


async def open_controller(
    *,
    session_id: str,
    controller_id: str = "",
    send_json: SendJson,
) -> AuthoringController:
    controller = AuthoringController(
        session_id=str(session_id),
        controller_id=str(controller_id or uuid.uuid4()),
        send_json=send_json,
    )
    async with _lock:
        if controller.session_id in _controllers:
            raise ControllerAlreadyConnectedError("该制作会话已有工作台连接")
        _controllers[controller.session_id] = controller
        latest_status = _latest_statuses.get(controller.session_id)
        latest_candidate = _latest_candidates.get(controller.session_id)
        latest = _latest_frames.get(controller.session_id)
    await send_json(
        {
            "type": "controller_ready",
            "session_id": controller.session_id,
            "controller_id": controller.controller_id,
        }
    )
    cached_state: list[dict[str, Any]] = []
    status_revision = int((latest_status or {}).get("revision") or 0)
    candidate_revision = int((latest_candidate or {}).get("revision") or 0)
    if latest_status is not None and status_revision >= candidate_revision:
        cached_state.append(latest_status)
    if latest_candidate is not None:
        cached_state.append(latest_candidate)
    for item in sorted(cached_state, key=lambda value: int(value.get("revision") or 0)):
        await send_json({**item, "replayed": True})
    if latest is not None:
        await send_json(dict(latest))
    return controller


async def close_controller(controller: AuthoringController) -> None:
    async with _lock:
        current = _controllers.get(controller.session_id)
        if current and current.controller_id == controller.controller_id:
            _controllers.pop(controller.session_id, None)


async def route_controller_message(
    controller: AuthoringController,
    msg: dict[str, Any],
) -> None:
    async with _lock:
        current = _controllers.get(controller.session_id)
    if current is None or current.controller_id != controller.controller_id:
        await controller.send_json(
            {"type": "controller_revoked", "session_id": controller.session_id}
        )
        return

    msg_type = str(msg.get("type") or "")
    event_by_type = {
        "pause": "authoring_pause",
        "resume": "authoring_resume",
        "cancel": "authoring_cancel",
        "takeover": "authoring_takeover_start",
        "return_control": "authoring_takeover_end",
        "browser_input": "authoring_human_input",
    }
    event = event_by_type.get(msg_type)
    if event is None:
        await controller.send_json({"type": "error", "error": f"未知消息类型: {msg_type}"})
        return
    await _send_session_event(
        session_id=controller.session_id,
        event=event,
        payload={"input": msg.get("input") or {}} if msg_type == "browser_input" else {},
        require_agent=msg_type != "cancel",
    )


def _pick_summary(msg_type: str, msg: dict[str, Any]) -> dict[str, Any]:
    fields_by_type = {
        "authoring_status": (
            "status",
            "message",
            "provider_session_id",
            "control_actor",
            "instruction_revision",
        ),
        "authoring_assistant_delta": ("text", "delta"),
        "authoring_tool_started": ("tool", "tool_name", "call_id", "summary"),
        "authoring_tool_completed": (
            "tool",
            "tool_name",
            "call_id",
            "success",
            "summary",
            "error",
        ),
        "authoring_provider_session": ("provider_session_id",),
        "authoring_tool_call": ("id", "name"),
        "authoring_tool_result": ("tool_use_id", "tool", "is_error"),
        "authoring_done": (),
        "authoring_error": ("code", "error", "message"),
        "authoring_trace": (),
        "authoring_result_candidate": (
            "result_contract", "summary", "instruction_revision",
        ),
        "authoring_validation_result": ("validation_type", "browser_profile_reference", "draft_revision", "status", "result_summary", "failed_step_id", "error_message"),
    }
    return {
        key: msg[key]
        for key in fields_by_type.get(msg_type, ())
        if key in msg and msg[key] is not None
    }


def _pick_outbound(msg_type: str, msg: dict[str, Any]) -> dict[str, Any]:
    fields_by_type = {
        "authoring_status": (
            "status",
            "message",
            "provider_session_id",
            "control_actor",
            "instruction_revision",
            "browser_agent_id",
            "agent_id",
        ),
        "authoring_assistant_delta": ("text", "delta", "message"),
        "authoring_tool_started": ("tool", "tool_name", "call_id", "summary"),
        "authoring_tool_completed": (
            "tool",
            "tool_name",
            "call_id",
            "success",
            "summary",
            "error",
        ),
        "authoring_provider_session": ("provider_session_id",),
        "authoring_done": (),
        "authoring_error": ("code", "error", "message"),
        "authoring_result_candidate": (
            "result_contract", "summary", "instruction_revision",
        ),
        "authoring_validation_result": (
            "id",
            "validation_type",
            "browser_profile_reference",
            "draft_revision",
            "status",
            "result_summary",
            "failed_step_id",
            "error_message",
            "created_at",
            "completed_at",
        ),
    }
    return {
        key: msg[key]
        for key in fields_by_type.get(msg_type, ())
        if key in msg and msg[key] is not None
    }


_SENSITIVE_KEY_NAMES = {
    "password",
    "login_password",
    "passwd",
    "pwd",
    "secret",
    "credential",
    "credentials",
    "otp",
    "token",
    "access_token",
    "refresh_token",
    "authorization",
    "cookie",
    "api_key",
}
_SENSITIVE_KEY_SUFFIXES = (
    "_password",
    "_passwd",
    "_pwd",
    "_secret",
    "_credential",
    "_credentials",
    "_otp",
    "_token",
    "_cookie",
)
_ACCOUNT_LABEL_PATTERN = (
    r"(?:登录用户名|用户名|用户账号|登录名|登录账号|账号|帐号|邮箱)"
)
_PASSWORD_LABEL_PATTERN = r"(?:登录密码|密码|口令)"
_CREDENTIAL_STATE_PATTERN = (
    r"(?:"
    r"(?:已|已经|已成功|尚未|还未|未|正在|即将|将|需要|无需|准备)"
    r"(?:填写|输入|设置|选择|找到|定位)(?:完成|完毕|好了|好)?"
    r"|(?:填写|输入|设置)(?:完成|完毕|好了|好)"
    r"|(?:已|已经)(?:完成|脱敏)"
    r"|为空"
    r")"
)
_SAFE_CREDENTIAL_NARRATION_PATTERNS = (
    re.compile(
        rf"{_ACCOUNT_LABEL_PATTERN}(?:和|与|及){_PASSWORD_LABEL_PATTERN}"
        rf"(?:都|均)?{_CREDENTIAL_STATE_PATTERN}"
        r"(?=$|[\s,，。;；!?！？]|后)"
    ),
    re.compile(
        rf"(?:{_ACCOUNT_LABEL_PATTERN}|{_PASSWORD_LABEL_PATTERN})"
        rf"{_CREDENTIAL_STATE_PATTERN}(?=$|[\s,，。;；!?！？]|后)"
    ),
)
_SENSITIVE_VALUE_PATTERNS = (
    re.compile(
        r"(?i)(?:^|[\s,，;；{\[(])"
        r"(?:login[_ -]?username|login[_ -]?password|username|account|email|"
        r"password|passwd|pwd|secret|credentials?|otp|token|"
        r"authorization|cookie|api[_ -]?key)\s*[:：=]\s*"
        r"(?!\[?(?:redacted|已脱敏)\]?)[^\s,，;；}\])]+"
    ),
    re.compile(
        r"(?:^|[\s,，;；{\[(])(?:用户名|账号|邮箱|密码|口令|密钥|凭证|验证码)"
        r"\s*[:：=]\s*"
        r"(?!\[已脱敏\])[^\s,，;；}\])]+"
    ),
    re.compile(
        r"(?:用户名|账号|邮箱|密码|口令)"
        r"(?:[A-Za-z][A-Za-z0-9._%+@-]*)"
        r"(?=$|[\s,，。;；!?！？])",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|[\n,，。;；!?！？])\s*"
        r"(?:登录用户名|用户名|用户账号|登录名|登录账号|账号|帐号)"
        r"(?!(?:字段|输入框|设置|页面|规则|策略|说明))"
        r"(?=[^\s,，。;；!?！？]*[\u3400-\u9fff])"
        r"[\u3400-\u9fffA-Za-z0-9._%+@#$^&*()~=-]{1,64}"
        r"(?=$|[\s,，。;；!?！？])",
    ),
    re.compile(
        r"(?:^|[\n,，。;；!?！？])\s*(?:登录密码|密码|口令)"
        r"(?!(?:字段|输入框|设置|页面|规则|策略|说明))"
        r"(?=[^\s,，。;；!?！？]*[\u3400-\u9fff])"
        r"[\u3400-\u9fffA-Za-z0-9._%+@#$^&*()~=-]{2,128}"
        r"(?=$|[\s,，。;；!?！？])",
    ),
    re.compile(r"(?i)(?:^|\s)bearer\s+[A-Za-z0-9._~+/=-]+"),
)
_SENSITIVE_URL_QUERY_KEYS = {
    "sid", "session", "session_id", "token", "access_token", "refresh_token",
    "mail_id", "message_id", "username", "email", "account", "password",
}


def _normalize_secret_key(value: Any) -> str:
    key = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value or ""))
    return re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")


def _is_sensitive_key(value: Any) -> bool:
    raw_key = str(value or "").strip().lower()
    if any(marker in raw_key for marker in ("密码", "口令", "密钥", "凭证", "验证码")):
        return True
    key = _normalize_secret_key(value)
    if key in _SENSITIVE_KEY_NAMES:
        return True
    if key.startswith(
        (
            "password_",
            "login_password_",
            "passwd_",
            "pwd_",
            "secret_",
            "credential_",
            "credentials_",
            "otp_",
            "token_",
            "authorization_",
            "cookie_",
            "api_key_",
        )
    ):
        return True
    return key.endswith(_SENSITIVE_KEY_SUFFIXES)


def _contains_sensitive_url(value: str) -> bool:
    parsed = urlparse(str(value or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    query_keys = {
        key.lower()
        for key, _item in parse_qsl(parsed.query, keep_blank_values=True)
    }
    fragment_query = parsed.fragment.split("?", 1)[-1]
    fragment_keys = {
        key.lower()
        for key, _item in parse_qsl(fragment_query, keep_blank_values=True)
    }
    return bool(
        parsed.username is not None
        or parsed.password is not None
        or query_keys & _SENSITIVE_URL_QUERY_KEYS
        or fragment_keys & _SENSITIVE_URL_QUERY_KEYS
    )


def _is_safe_secret_metadata(key: Any, value: Any, path: tuple[str, ...]) -> bool:
    normalized = _normalize_secret_key(key)
    if normalized in {"username_selector", "password_selector"}:
        return isinstance(value, str)
    if normalized == "username_value_from":
        return value == "params.login_username"
    if normalized == "password_value_from":
        return value == "params.login_password"
    if normalized == "credential_field":
        return _normalize_secret_key(value) in {"username", "password"}
    if path[-2:] == ("params_schema", "properties") and normalized in {
        "login_username",
        "login_password",
    }:
        return isinstance(value, dict) and set(value) <= {"type", "format"}
    return value is None and normalized in {
        "username_value",
        "password_value",
    }


def _contains_secret_data(value: Any, path: tuple[str, ...] = ()) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = _normalize_secret_key(key)
            safe_metadata = _is_safe_secret_metadata(key, item, path)
            if _is_sensitive_key(key) and not safe_metadata:
                return True
            if safe_metadata:
                continue
            if _contains_secret_data(item, (*path, normalized)):
                return True
        return False
    if isinstance(value, (list, tuple, set)):
        return any(_contains_secret_data(item, path) for item in value)
    if isinstance(value, str):
        if _contains_sensitive_url(value):
            return True
        normalized = _normalize_secret_key(value)
        if (
            len(path) >= 2
            and path[-2:] == ("params_schema", "required")
            and normalized in {"login_username", "login_password"}
        ):
            return False
        if normalized in _SENSITIVE_KEY_NAMES:
            return True
        guarded_value = value
        for pattern in _SAFE_CREDENTIAL_NARRATION_PATTERNS:
            guarded_value = pattern.sub("", guarded_value)
        return any(
            pattern.search(guarded_value) for pattern in _SENSITIVE_VALUE_PATTERNS
        )
    return False


async def _persist_agent_message(
    *,
    token: str,
    session_id: str,
    msg_type: str,
    msg: dict[str, Any],
    agent_id: str = "",
) -> dict[str, Any]:
    if msg_type == "authoring_trace":
        trace = msg.get("trace")
        if isinstance(trace, dict):
            return await browser_authoring_trace_append(token, session_id, trace)
        return {}
    summary = _pick_summary(msg_type, msg)
    safety_payload = (
        {key: item for key, item in msg.items() if key not in {"type", "session_id"}}
        if msg_type == "authoring_result_candidate"
        else summary
    )
    if _contains_secret_data(safety_payload):
        raise _UnsafeAuthoringPayloadError("unsafe authoring event")
    if msg_type == "authoring_result_candidate":
        result = await browser_authoring_result_candidate_record(
            token,
            session_id,
            browser_agent_id=str(agent_id),
            instruction_revision=int(msg.get("instruction_revision") or 0),
            delivery_id=str(msg.get("id") or ""),
            summary=summary,
        )
        if not isinstance(result, dict) or result.get("success") is not True:
            raise _CandidatePersistenceError("transient authoring persistence failure")
        return result
    if msg_type == "authoring_validation_result":
        result = await browser_authoring_validation_record(token, session_id, summary)
        if not isinstance(result, dict) or result.get("success") is not True:
            raise _ValidationPersistenceError("validation persistence failed")
        return result
    patch: dict[str, Any] = {}
    if msg_type == "authoring_status":
        status = str(summary.get("status") or "")
        if status in PERSISTABLE_AUTHORING_STATUSES:
            patch["status"] = status
        for key in ("provider_session_id", "control_actor"):
            if key in summary:
                patch[key] = summary[key]
    elif msg_type == "authoring_provider_session":
        patch = {"provider_session_id": str(summary.get("provider_session_id") or "")}
    elif msg_type == "authoring_error":
        patch = {
            "status": "failed",
            "current_error": str(summary.get("error") or summary.get("message") or ""),
        }
    if patch:
        updated = await browser_authoring_session_update(token, session_id, patch)
        if not isinstance(updated, dict) or updated.get("success") is not True:
            raise AuthoringGatewayError("authoring session update failed")
    result = await browser_authoring_event_append(
        token,
        session_id,
        msg_type.removeprefix("authoring_"),
        "browser_agent" if "tool_" in msg_type or msg_type == "authoring_status" else "agent",
        summary,
    )
    return result if isinstance(result, dict) else {}


async def _record_security_error(*, token: str, session_id: str, msg_type: str) -> None:
    try:
        await browser_authoring_session_update(
            token,
            session_id,
            {
                "status": "failed",
                "current_error": UNSAFE_AUTHORING_ERROR_MESSAGE,
            },
        )
    except Exception:
        logger.error(
            "更新 browser authoring 安全状态失败 session_id=%s type=%s",
            session_id,
            msg_type,
        )
    try:
        await browser_authoring_event_append(
            token,
            session_id,
            "security_error",
            "system",
            {
                "code": "unsafe_authoring_event",
                "event_type": msg_type.removeprefix("authoring_"),
            },
        )
    except Exception:
        logger.error(
            "记录 browser authoring 安全错误失败 session_id=%s type=%s",
            session_id,
            msg_type,
        )
    try:
        cleanup_confirmed = await cancel_session(session_id=session_id)
        if not cleanup_confirmed:
            logger.error(
                "安全拦截后的 browser authoring 清理等待 agent 重连 session_id=%s type=%s",
                session_id,
                msg_type,
            )
    except Exception:
        logger.error(
            "安全拦截后清理 browser authoring 会话失败 session_id=%s type=%s",
            session_id,
            msg_type,
        )


async def route_agent_message(
    *,
    agent_id: str,
    token: str,
    msg: dict[str, Any],
) -> bool:
    msg_type = str(msg.get("type") or "")
    if msg_type not in _AGENT_MESSAGE_TYPES:
        return False
    if msg_type == "authoring_command_ack":
        command_id = str(msg.get("command_id") or "")
        key = (str(agent_id), command_id)
        async with _lock:
            pending = _pending_command_acks.get(key)
        if pending is None:
            return True
        expected_session_id, future = pending
        if str(msg.get("session_id") or "") != expected_session_id:
            return True
        if not future.done():
            future.set_result(bool(msg.get("ok")))
        return True
    delivery_id = (
        str(msg.get("id") or "")
        if msg_type in RELIABLE_AUTHORING_MESSAGE_TYPES
        else ""
    )
    session_id = str(msg.get("session_id") or "")
    if not session_id:
        logger.warning("忽略缺少 session_id 的 authoring 消息 type=%s", msg_type)
        if delivery_id:
            raise AgentMessageDeliveryError("制作事件缺少会话 ID")
        return True
    delivery_key = (
        (str(agent_id), session_id, delivery_id) if delivery_id else None
    )
    if delivery_key is not None:
        async with _lock:
            if delivery_key in _processed_delivery_ids:
                return True

    async with _lock:
        bound_agent_id = _session_agents.get(session_id, "")
        controller = _controllers.get(session_id)
        expected_instruction_revision = _session_instruction_revisions.get(
            session_id, 0
        )
        cancellation_requested = (
            session_id in _pending_cancellations
            or session_id in _confirmed_cancellations
        )
    if not bound_agent_id or bound_agent_id != str(agent_id):
        logger.warning(
            "忽略未绑定或非绑定 agent 的 authoring 消息 session_id=%s expected=%s actual=%s",
            session_id,
            bound_agent_id or "<unbound>",
            agent_id,
        )
        if delivery_id:
            raise AgentMessageDeliveryError("制作会话尚未绑定当前 browser-agent")
        return True
    if msg_type in {
        "authoring_status",
        "authoring_result_candidate",
        "authoring_handoff_requested",
    }:
        incoming_instruction_revision = int(
            msg.get("instruction_revision") or 0
        )
        if (
            expected_instruction_revision > 0
            and incoming_instruction_revision != expected_instruction_revision
        ):
            if delivery_key is not None:
                async with _lock:
                    _processed_delivery_ids.add(delivery_key)
            logger.info(
                "忽略过期 browser authoring 事件 session_id=%s type=%s revision=%s expected=%s",
                session_id,
                msg_type,
                incoming_instruction_revision,
                expected_instruction_revision,
            )
            return True
    if cancellation_requested:
        logger.info(
            "忽略已取消 browser authoring 会话的迟到事件 session_id=%s type=%s",
            session_id,
            msg_type,
        )
        return True

    if msg_type == "authoring_handoff_requested":
        try:
            await _handle_authoring_handoff_requested(
                agent_id=str(agent_id),
                token=token,
                session_id=session_id,
                msg=msg,
            )
        except AgentMessageDeliveryError:
            raise
        except Exception as exc:
            logger.exception(
                "处理模板制作远程接管失败 session_id=%s",
                session_id,
            )
            raise AgentMessageDeliveryError(
                "模板制作远程接管处理失败"
            ) from exc
        if delivery_key is not None:
            async with _lock:
                _processed_delivery_ids.add(delivery_key)
        return True

    if msg_type == "authoring_frame":
        frame = {"type": "frame", **{key: value for key, value in msg.items() if key != "type"}}
        async with _lock:
            _latest_frames[session_id] = frame
        if controller is not None:
            await controller.send_json(dict(frame))
        return True

    if msg_type == "authoring_trace":
        try:
            await _persist_agent_message(
                token=token, session_id=session_id, msg_type=msg_type, msg=msg,
                agent_id=agent_id,
            )
        except Exception:
            logger.exception("持久化 browser authoring 轨迹失败 session_id=%s", session_id)
        if controller is not None:
            await controller.send_json({"type": "trace", "session_id": session_id, "trace": msg.get("trace")})
        return True

    if msg_type == "authoring_tool_call":
        call_id = str(msg.get("id") or "")
        if call_id:
            async with _lock:
                _tool_names[(session_id, call_id)] = str(msg.get("name") or "")
    elif msg_type == "authoring_tool_result":
        call_id = str(msg.get("tool_use_id") or "")
        async with _lock:
            tool_name = _tool_names.pop((session_id, call_id), "") if call_id else ""
        if tool_name:
            msg = {**msg, "tool": tool_name}

    try:
        persistence_result = await _persist_agent_message(
            token=token,
            session_id=session_id,
            msg_type=msg_type,
            msg=msg,
            agent_id=agent_id,
        )
    except _UnsafeAuthoringPayloadError:
        if msg_type == "authoring_assistant_delta":
            logger.warning(
                "过滤疑似包含敏感数据的 browser authoring 对话 session_id=%s",
                session_id,
            )
            msg = {
                "type": msg_type,
                "session_id": session_id,
                "text": REDACTED_AUTHORING_ASSISTANT_TEXT,
            }
            try:
                persistence_result = await _persist_agent_message(
                    token=token,
                    session_id=session_id,
                    msg_type=msg_type,
                    msg=msg,
                    agent_id=agent_id,
                )
            except Exception:
                logger.exception(
                    "持久化已过滤的 browser authoring 对话失败 session_id=%s",
                    session_id,
                )
                return True
        else:
            logger.error(
                "拒绝包含敏感数据的 browser authoring 事件 session_id=%s type=%s",
                session_id,
                msg_type,
            )
            await _record_security_error(
                token=token, session_id=session_id, msg_type=msg_type
            )
            if controller is not None:
                await controller.send_json(
                    {
                        "type": "error",
                        "session_id": session_id,
                        "code": "unsafe_authoring_event",
                        "error": UNSAFE_AUTHORING_ERROR_MESSAGE,
                    }
                )
            if delivery_id:
                raise AgentMessageDeliveryError("制作事件未通过安全校验")
            return True
    except Exception:
        logger.error(
            "持久化 browser authoring 事件失败 session_id=%s type=%s",
            session_id,
            msg_type,
        )
        if msg_type == "authoring_result_candidate":
            if controller is not None:
                await controller.send_json(
                    {
                        "type": "error",
                        "session_id": session_id,
                        "error": "candidate persistence error",
                    }
                )
            if delivery_id:
                raise AgentMessageDeliveryError(
                    "transient authoring persistence failure"
                )
            return True
        if msg_type == "authoring_validation_result":
            if controller is not None:
                await controller.send_json(
                    {
                        "type": "error",
                        "session_id": session_id,
                        "error": "validation persistence error",
                    }
                )
            if delivery_id:
                raise AgentMessageDeliveryError(
                    "transient authoring persistence failure"
                )
            return True
        if delivery_id:
            if controller is not None:
                await controller.send_json(
                    {
                        "type": "error",
                        "session_id": session_id,
                        "error": "authoring persistence error",
                    }
                )
            raise AgentMessageDeliveryError(
                "transient authoring persistence failure"
            )
        return True

    if msg_type == "authoring_result_candidate" and (
        persistence_result.get("accepted") is False
        or persistence_result.get("duplicate") is True
    ):
        if delivery_key is not None:
            async with _lock:
                _processed_delivery_ids.add(delivery_key)
        logger.info(
            "忽略过期或已持久化的 browser authoring 候选 session_id=%s revision=%s",
            session_id,
            msg.get("instruction_revision"),
        )
        return True

    if controller is not None or msg_type in {
        "authoring_status",
        "authoring_result_candidate",
    }:
        if msg_type == "authoring_tool_call":
            outbound = {
                "type": "tool_started",
                "session_id": session_id,
                "tool": str(msg.get("name") or ""),
                "call_id": str(msg.get("id") or ""),
            }
        elif msg_type == "authoring_tool_result":
            outbound = {
                "type": "tool_completed",
                "session_id": session_id,
                "tool": str(msg.get("tool") or ""),
                "call_id": str(msg.get("tool_use_id") or ""),
                "success": not bool(msg.get("is_error")),
                "error": "工具执行失败" if bool(msg.get("is_error")) else "",
            }
        else:
            outbound = {
                "type": msg_type.removeprefix("authoring_"),
                "session_id": session_id,
                **_pick_outbound(msg_type, msg),
            }
        if msg_type in {"authoring_status", "authoring_result_candidate"}:
            async with _lock:
                revision = _state_revisions.get(session_id, 0) + 1
                _state_revisions[session_id] = revision
                outbound["revision"] = revision
                if msg_type == "authoring_status":
                    _latest_statuses[session_id] = dict(outbound)
                else:
                    _latest_candidates[session_id] = dict(outbound)
                controller = _controllers.get(session_id)
        if controller is not None:
            if delivery_key is not None:
                async with _lock:
                    _processed_delivery_ids.add(delivery_key)
            await controller.send_json(outbound)
    if delivery_key is not None:
        async with _lock:
            _processed_delivery_ids.add(delivery_key)
    return True
