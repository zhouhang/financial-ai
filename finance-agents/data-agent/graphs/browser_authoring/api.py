"""Platform-admin API for browser template authoring sessions."""
from __future__ import annotations

import os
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
)

router = APIRouter(prefix="/browser-template-authoring", tags=["browser-template-authoring"])

JWT_SECRET = os.getenv("JWT_SECRET", "tally-secret-change-in-production")
JWT_ALGORITHM = "HS256"


class CreateAuthoringSessionBody(BaseModel):
    natural_language_goal: str = Field(min_length=1, max_length=12000)
    mode: Literal["create", "regenerate"] = "create"
    template_key: str = Field(default="", max_length=128)
    base_template_version: int | None = Field(default=None, gt=0)
    browser_profile_reference: str = Field(default="", max_length=512)


class AuthoringMessageBody(BaseModel):
    message: str = Field(min_length=1, max_length=12000)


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
    status_code = 404 if "不存在" in error or "not found" in lowered else 502
    raise HTTPException(status_code=status_code, detail=error or fallback)


def _model_proxy_base_url(request: Request) -> str:
    configured = os.getenv("BROWSER_TEMPLATE_MODEL_PROXY_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if configured:
        return configured
    public_base = os.getenv("TALLY_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if public_base:
        return f"{public_base}/browser-template-model"
    return f"{str(request.base_url).rstrip('/')}/browser-template-model"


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

    create_payload = body.model_dump()
    created = _require_success(
        await browser_authoring_session_create(auth_token, create_payload),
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
        "model_base_url": _model_proxy_base_url(request),
        "model_token": model_token,
        "model": model,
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
    _require_success(
        await browser_authoring_event_append(
            auth_token,
            session_id,
            "admin_message",
            "admin",
            {"text": message},
        ),
        "保存管理员消息失败",
    )
    try:
        await gateway.send_user_message(session_id=session_id, message=message)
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
    try:
        await gateway.cancel_session(session_id=session_id)
    except Exception:
        # The durable cancellation already succeeded; an offline agent needs no command.
        pass
    return cancelled
