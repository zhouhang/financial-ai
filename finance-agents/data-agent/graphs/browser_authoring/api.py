"""Platform-admin API for browser template authoring sessions."""
from __future__ import annotations

import logging
import os
import re
from datetime import date
from typing import Any, Literal, Optional

import jwt
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from services import browser_authoring_gateway as gateway
from services import browser_model_proxy
from tools.mcp_client import (
    browser_authoring_event_append,
    browser_authoring_session_cancel,
    browser_authoring_session_create,
    browser_authoring_session_get,
    browser_authoring_session_update,
    browser_authoring_result_confirm,
    browser_authoring_draft_compile,
    browser_authoring_draft_get,
    browser_authoring_validation_list,
    browser_authoring_publish,
    browser_template_lifecycle_get,
    browser_template_lifecycle_rollback,
    data_source_get_browser_collection_template_configuration,
)

router = APIRouter(prefix="/browser-template-authoring", tags=["browser-template-authoring"])
logger = logging.getLogger(__name__)

JWT_SECRET = os.getenv("JWT_SECRET", "tally-secret-change-in-production")
JWT_ALGORITHM = "HS256"
_CORRECTABLE_STATUSES = [
    "clarifying", "connecting_agent", "exploring", "waiting_agent", "paused",
    "failed", "human_control", "result_review", "compiling", "draft_ready",
    "validating", "ready_to_publish",
]


class CreateAuthoringSessionBody(BaseModel):
    natural_language_goal: str = Field(min_length=1, max_length=12000)
    mode: Literal["create", "regenerate"] = "create"
    template_key: str = Field(default="", max_length=128)
    base_template_version: int | None = Field(default=None, gt=0)
    browser_profile_reference: str = Field(default="", max_length=512)


class AuthoringMessageBody(BaseModel):
    message: str = Field(min_length=1, max_length=12000)


class ConfirmResultBody(BaseModel):
    result_contract: dict[str, Any]


class ValidationBody(BaseModel):
    browser_profile_reference: str = Field(default="", max_length=512)
    biz_date: str = Field(default_factory=lambda: date.today().isoformat(), min_length=10, max_length=10)


def _extract_auth_token(authorization: Optional[str]) -> str:
    value = str(authorization or "").strip()
    return value[7:].strip() if value.lower().startswith("bearer ") else value


def _require_super_admin(authorization: Optional[str]) -> tuple[str, dict[str, Any]]:
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    try:
        claims = jwt.decode(auth_token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="token 无效或已过期，请重新登录") from exc
    if str(claims.get("role") or "").lower() != "super_admin":
        raise HTTPException(status_code=403, detail="仅平台管理员可以制作系统模板")
    return auth_token, claims


def _require_success(result: dict[str, Any], fallback: str) -> dict[str, Any]:
    if result.get("success"):
        return result
    error = str(result.get("error") or result.get("message") or fallback).strip()
    lowered = error.lower()
    if "不存在" in error or "not found" in lowered:
        status_code = 404
    elif "状态已变化" in error or "已过期" in error:
        status_code = 409
    else:
        status_code = 502
    raise HTTPException(status_code=status_code, detail=error or fallback)


def _model_proxy_base_url(request: Request) -> str:
    configured = os.getenv("BROWSER_TEMPLATE_MODEL_PROXY_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if configured:
        return configured
    # TALLY_PUBLIC_BASE_URL is the general web/API ingress and may not expose
    # the streaming Anthropic-compatible proxy. Local collectors should use
    # the address that accepted this request unless a dedicated proxy URL is
    # explicitly configured above.
    return f"{str(request.base_url).rstrip('/')}/browser-template-model"


_GOAL_CREDENTIAL_LABEL = (
    r"(?:(?<![A-Za-z0-9_])"
    r"(?:login[_ -]?username|login[_ -]?password|username|account|email|password)"
    r"(?![A-Za-z0-9_])|登录用户名|登录密码|用户名|账号|邮箱|密码)"
)
_GOAL_CREDENTIAL_VALUE = (
    r'(?!(?:\[已脱敏\]|is(?:\s|$)|[是为](?:\s|$)))'
    r'(?:"[^"\r\n]+"|\'[^\'\r\n]+\'|[^\s,，。;；]+)'
)
_COMPACT_CJK_VALUE = r"[\u3400-\u9fffA-Za-z0-9._%+@#$^&*()~=-]"
_COMPACT_CJK_DESCRIPTOR = r"(?:字段|输入框|设置|页面|规则|策略|说明)"
_GOAL_SECRET_PATTERNS = (
    re.compile(
        rf"(?P<label>{_GOAL_CREDENTIAL_LABEL})"
        rf"(?P<separator>\s*[:：=]\s*)(?P<value>{_GOAL_CREDENTIAL_VALUE})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?P<label>{_GOAL_CREDENTIAL_LABEL})"
        rf"(?P<separator>\s*(?:\bis\b|[是为])\s*)(?P<value>{_GOAL_CREDENTIAL_VALUE})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?P<prefix>^|[\n,，。;；]|\[已脱敏\]\s+)(?P<leading>\s*)"
        rf"(?P<label>{_GOAL_CREDENTIAL_LABEL})"
        rf"(?P<separator>\s+)(?P<value>{_GOAL_CREDENTIAL_VALUE})",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?P<label>{_GOAL_CREDENTIAL_LABEL})(?P<separator>)"
        rf"(?P<value>(?=[!-~]*[0-9@])[!-~]+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?P<label>登录用户名|登录密码|用户名|账号|邮箱|密码)(?P<separator>)"
        r"(?P<value>[A-Za-z][A-Za-z0-9._%+@-]*)"
        r"(?=$|[\s,，。;；!?！？])",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?P<prefix>^|[\n,，。;；!?！？])(?P<leading>\s*)"
        rf"(?P<label>登录用户名|用户名|用户账号|登录名|登录账号|账号|帐号)"
        rf"(?P<separator>)(?P<value>(?!{_COMPACT_CJK_DESCRIPTOR})"
        rf"(?=[^\s,，。;；!?！？]*[\u3400-\u9fff]){_COMPACT_CJK_VALUE}{{1,64}})"
        r"(?=$|[\s,，。;；!?！？])",
    ),
    re.compile(
        rf"(?P<prefix>^|[\n,，。;；!?！？])(?P<leading>\s*)"
        rf"(?P<label>登录密码|密码|口令)(?P<separator>)"
        rf"(?P<value>(?!{_COMPACT_CJK_DESCRIPTOR})"
        rf"(?=[^\s,，。;；!?！？]*[\u3400-\u9fff])"
        rf"{_COMPACT_CJK_VALUE}{{2,128}})(?=$|[\s,，。;；!?！？])",
    ),
)


def _redact_goal_secret_match(match: re.Match[str]) -> str:
    groups = match.groupdict()
    return (
        f"{groups.get('prefix') or ''}{groups.get('leading') or ''}"
        f"{groups['label']}{groups['separator']}[已脱敏]"
    )


def _redact_goal_secrets(value: str) -> str:
    redacted = str(value or "")
    for pattern in _GOAL_SECRET_PATTERNS:
        while True:
            next_value = pattern.sub(_redact_goal_secret_match, redacted)
            if next_value == redacted:
                break
            redacted = next_value
    return redacted


@router.post("/sessions")
async def create_authoring_session(
    body: CreateAuthoringSessionBody,
    request: Request,
    authorization: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    auth_token, user = _require_super_admin(authorization)
    agent_id = gateway.select_authoring_agent()
    if not agent_id:
        raise HTTPException(status_code=409, detail="没有在线且支持模板制作的 browser-agent")

    # MCP's optional integer fields must be omitted rather than serialized as null.
    create_payload = body.model_dump(exclude_none=True)
    durable_payload = {
        **create_payload,
        "natural_language_goal": _redact_goal_secrets(body.natural_language_goal),
    }
    created = _require_success(
        await browser_authoring_session_create(auth_token, durable_payload),
        "创建模板制作会话失败",
    )
    session = dict(created.get("session") or {})
    session_id = str(session.get("id") or "")
    if not session_id:
        raise HTTPException(status_code=502, detail="创建结果缺少制作会话 ID")

    updated = _require_success(
        await browser_authoring_session_update(
            auth_token,
            session_id,
            {"browser_agent_id": agent_id, "status": "connecting_agent"},
        ),
        "绑定 browser-agent 到模板制作会话失败",
    )
    if isinstance(updated.get("session"), dict):
        session = dict(updated["session"])
    else:
        raise HTTPException(status_code=502, detail="绑定结果缺少模板制作会话")

    model = os.getenv("BROWSER_TEMPLATE_MODEL", browser_model_proxy.DEFAULT_MODEL).strip()
    model_token = browser_model_proxy.create_model_token(
        session_id=session_id,
        agent_id=agent_id,
    )
    stream_token = gateway.create_stream_token(
        session_id=session_id,
        user_id=str(user.get("sub") or "platform-admin"),
    )
    command = {
        **create_payload,
        "instruction_revision": int(session.get("instruction_revision") or 1),
        "model_base_url": _model_proxy_base_url(request),
        "model_token": model_token,
        "model": model,
    }
    if body.mode == "regenerate":
        template_result = _require_success(
            await data_source_get_browser_collection_template_configuration(
                auth_token, template_key=body.template_key, version=int(body.base_template_version or 0),
            ),
            "读取旧模板失败",
        )
        lifecycle_result = _require_success(
            await browser_template_lifecycle_get(auth_token, body.template_key),
            "读取模板失败证据失败",
        )
        command["regeneration_context"] = {
            "base_template": template_result.get("template") or {},
            "credential_schema": template_result.get("credential_schema") or {},
            "health": lifecycle_result.get("health") or [],
        }
    try:
        await gateway.start_session(
            session_id=session_id,
            agent_id=agent_id,
            command=command,
        )
    except gateway.AgentUnavailableError as exc:
        await browser_authoring_session_update(
            auth_token,
            session_id,
            {"status": "waiting_agent", "current_error": str(exc)},
        )
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {"success": True, "session": session, "stream_token": stream_token}


@router.get("/sessions/{session_id}")
async def get_authoring_session(
    session_id: str,
    authorization: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    return _require_success(
        await browser_authoring_session_get(auth_token, session_id),
        "获取模板制作会话失败",
    )


@router.post("/sessions/{session_id}/messages")
async def send_authoring_message(
    session_id: str,
    body: AuthoringMessageBody,
    authorization: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="消息不能为空")
    invalidated = _require_success(
        await browser_authoring_session_update(
            auth_token,
            session_id,
            {
                "status": "clarifying",
                "result_contract": {},
                "result_confirmed_at": None,
            },
            expected_statuses=_CORRECTABLE_STATUSES,
            increment_instruction_revision=True,
        ),
        "使旧模板结果失效失败",
    )
    invalidated_session = invalidated.get("session") or {}
    if str(invalidated_session.get("status") or "") != "clarifying":
        raise HTTPException(status_code=409, detail="模板制作会话已结束，不能继续纠正")
    instruction_revision = int(invalidated_session.get("instruction_revision") or 0)
    if instruction_revision <= 1:
        raise HTTPException(status_code=502, detail="模板制作轮次更新失败")
    _require_success(
        await browser_authoring_event_append(
            auth_token,
            session_id,
            "admin_message",
            "admin",
            {
                "text": _redact_goal_secrets(message),
                "instruction_revision": instruction_revision,
            },
        ),
        "保存管理员消息失败",
    )
    try:
        await gateway.send_user_message(
            session_id=session_id,
            message=message,
            instruction_revision=instruction_revision,
        )
    except gateway.AgentUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"success": True}


@router.post("/sessions/{session_id}/cancel")
async def cancel_authoring_session(
    session_id: str,
    authorization: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    cancelled = _require_success(
        await browser_authoring_session_cancel(auth_token, session_id),
        "取消模板制作会话失败",
    )
    try:
        cleanup_confirmed = await gateway.cancel_session(session_id=session_id)
    except Exception as exc:
        logger.error("browser-agent 制作会话清理失败 session_id=%s", session_id)
        raise HTTPException(
            status_code=502,
            detail="会话已取消，但 browser-agent 清理失败，请重试",
        ) from exc
    if cleanup_confirmed is not True:
        raise HTTPException(
            status_code=502,
            detail="会话已取消，但 browser-agent 清理失败，请重试",
        )
    _require_success(
        await browser_authoring_event_append(
            auth_token,
            session_id,
            "cancelled",
            "admin",
            {},
        ),
        "记录模板制作取消事件失败",
    )
    return cancelled


@router.post("/sessions/{session_id}/confirm-result")
async def confirm_authoring_result(
    session_id: str,
    body: ConfirmResultBody,
    authorization: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    _require_success(
        await browser_authoring_result_confirm(auth_token, session_id, body.result_contract),
        "确认采集结果失败",
    )
    try:
        return _require_success(
            await browser_authoring_draft_compile(auth_token, session_id),
            "编译 Playbook 草稿失败",
        )
    except Exception:
        try:
            restored = await browser_authoring_session_update(
                auth_token,
                session_id,
                {
                    "status": "result_review",
                    "current_error": "Playbook 编译失败，请调整操作后重试",
                },
                expected_statuses=["compiling"],
            )
            if restored.get("success") is not True:
                logger.error(
                    "Playbook 编译失败后恢复结果确认状态失败 session_id=%s",
                    session_id,
                )
        except Exception:
            logger.exception(
                "Playbook 编译失败后恢复结果确认状态异常 session_id=%s",
                session_id,
            )
        raise


async def _start_validation(session_id: str, body: ValidationBody, authorization: Optional[str], validation_type: str) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    session_result = _require_success(await browser_authoring_session_get(auth_token, session_id), "获取模板制作会话失败")
    draft_result = _require_success(await browser_authoring_draft_get(auth_token, session_id), "读取 Playbook 草稿失败")
    session = session_result.get("session") or {}
    draft = draft_result.get("draft") or {}
    source_status = str(session.get("status") or "draft_ready")
    if source_status not in {"draft_ready", "ready_to_publish"}:
        source_status = "draft_ready"
    replay_profile = str(session.get("browser_profile_reference") or "").strip() or session_id
    requested_profile = body.browser_profile_reference.strip()
    if validation_type == "replay":
        profile = replay_profile
    else:
        if not requested_profile:
            raise HTTPException(status_code=400, detail="抽样验证 Profile 不能为空")
        if requested_profile == replay_profile:
            raise HTTPException(status_code=400, detail="抽样验证 Profile 必须与重放 Profile 不同")
        profile = requested_profile
    try:
        draft_revision = int(draft.get("revision") or 0)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Playbook 草稿 revision 无效") from exc
    if draft_revision <= 0:
        raise HTTPException(status_code=502, detail="Playbook 草稿 revision 无效")
    payload = {
        "validation_type": validation_type,
        "browser_profile_reference": profile,
        "draft_revision": draft_revision,
        "biz_date": body.biz_date,
        "playbook_body": draft.get("playbook_body") or {},
    }
    _require_success(
        await browser_authoring_session_update(
            auth_token,
            session_id,
            {"status": "validating"},
            expected_statuses=["draft_ready", "ready_to_publish"],
            expected_draft_revision=draft_revision,
        ),
        "更新模板制作会话状态失败",
    )
    try:
        if validation_type == "replay":
            await gateway.replay_session(session_id=session_id, payload=payload)
        else:
            await gateway.sample_verify_session(session_id=session_id, payload=payload)
    except Exception:
        try:
            await browser_authoring_session_update(
                auth_token,
                session_id,
                {"status": source_status},
                expected_statuses=["validating"],
                expected_draft_revision=draft_revision,
            )
        except Exception:
            pass
        raise
    return {"success": True, "status": "validating", **payload}


@router.post("/sessions/{session_id}/start-replay")
async def start_authoring_replay(session_id: str, body: ValidationBody, authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    return await _start_validation(session_id, body, authorization, "replay")


@router.post("/sessions/{session_id}/start-sampling")
async def start_authoring_sampling(session_id: str, body: ValidationBody, authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    return await _start_validation(session_id, body, authorization, "sample")


@router.get("/sessions/{session_id}/validations")
async def list_authoring_validations(session_id: str, authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    return _require_success(await browser_authoring_validation_list(auth_token, session_id), "读取验证记录失败")


@router.post("/sessions/{session_id}/publish")
async def publish_authoring_template(session_id: str, authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    published = _require_success(
        await browser_authoring_publish(auth_token, session_id),
        "发布系统模板失败",
    )
    try:
        cleanup_confirmed = await gateway.cancel_session(session_id=session_id)
        if cleanup_confirmed is not True:
            logger.warning(
                "模板已发布，browser-agent 清理将在重连后补发 session_id=%s",
                session_id,
            )
    except Exception:
        logger.exception(
            "模板已发布，但 browser-agent 清理暂未完成 session_id=%s",
            session_id,
        )
    return published


@router.get("/templates/{template_key}/lifecycle")
async def get_template_lifecycle(template_key: str, authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    return _require_success(await browser_template_lifecycle_get(auth_token, template_key), "读取模板生命周期失败")


@router.post("/templates/{template_key}/rollback/{batch_id}")
async def rollback_template_batch(template_key: str, batch_id: str, authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    auth_token, _user = _require_super_admin(authorization)
    result = _require_success(await browser_template_lifecycle_rollback(auth_token, batch_id), "回滚模板失败")
    batch = result.get("batch") or {}
    if str(batch.get("template_key") or "") != template_key:
        raise HTTPException(status_code=409, detail="回滚批次不属于该模板")
    return result
