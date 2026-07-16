"""Short-lived authenticated proxy for browser-authoring model calls."""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

JWT_SECRET = os.getenv("JWT_SECRET", "tally-secret-change-in-production")
JWT_ALGORITHM = "HS256"
MODEL_TOKEN_ROLE = "browser_template_model"
DEFAULT_MODEL = "deepseek-v4-pro"

router = APIRouter(tags=["browser-template-model"])
ALLOWED_PROXY_PATHS = {"v1/messages", "v1/messages/count_tokens"}


@dataclass(frozen=True)
class BrowserModelProxySettings:
    deepseek_api_key: str
    deepseek_base_url: str
    allowed_models: frozenset[str]

    @classmethod
    def from_env(cls) -> "BrowserModelProxySettings":
        raw_models = os.getenv("BROWSER_TEMPLATE_ALLOWED_MODELS", DEFAULT_MODEL)
        allowed_models = frozenset(
            model.strip() for model in raw_models.split(",") if model.strip()
        ) or frozenset({DEFAULT_MODEL})
        return cls(
            deepseek_api_key=(
                os.getenv("BROWSER_TEMPLATE_DEEPSEEK_API_KEY", "").strip()
                or os.getenv("DEEPSEEK_API_KEY", "").strip()
            ),
            deepseek_base_url=os.getenv(
                "BROWSER_TEMPLATE_DEEPSEEK_BASE_URL",
                "https://api.deepseek.com/anthropic",
            ).strip().rstrip("/"),
            allowed_models=allowed_models,
        )


def create_model_token(
    *,
    session_id: str,
    agent_id: str,
    ttl_seconds: int = 1800,
) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": f"browser-authoring:{session_id}",
        "role": MODEL_TOKEN_ROLE,
        "authoring_session_id": str(session_id),
        "browser_agent_id": str(agent_id),
        "iat": now,
        "exp": now + timedelta(seconds=max(60, int(ttl_seconds))),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def verify_model_token(token: str) -> dict[str, Any]:
    try:
        claims = jwt.decode(str(token or ""), JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.InvalidTokenError as exc:
        raise ValueError("模型访问令牌无效或已过期") from exc
    if claims.get("role") != MODEL_TOKEN_ROLE:
        raise ValueError("模型访问令牌角色无效")
    if not str(claims.get("authoring_session_id") or ""):
        raise ValueError("模型访问令牌未绑定制作会话")
    if not str(claims.get("browser_agent_id") or ""):
        raise ValueError("模型访问令牌未绑定 browser-agent")
    return claims


def _extract_request_token(request: Request) -> str:
    authorization = str(request.headers.get("authorization") or "").strip()
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    if authorization:
        return authorization
    return str(
        request.headers.get("x-api-key")
        or request.headers.get("anthropic-api-key")
        or ""
    ).strip()


def _new_upstream_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0), trust_env=False)


async def _stream_upstream(
    response: httpx.Response,
    client: httpx.AsyncClient,
) -> AsyncIterator[bytes]:
    try:
        if response.is_stream_consumed:
            # MockTransport and a few custom transports eagerly materialize content.
            yield response.content
        else:
            async for chunk in response.aiter_raw():
                yield chunk
    finally:
        await response.aclose()
        await client.aclose()


@router.head("/browser-template-model")
async def browser_template_model_health() -> dict[str, bool]:
    return {"ok": True}


@router.post("/browser-template-model/{path:path}")
async def proxy_browser_template_model(path: str, request: Request):
    normalized_path = path.strip("/")
    if normalized_path not in ALLOWED_PROXY_PATHS:
        raise HTTPException(status_code=404, detail="不支持的模型代理路径")
    try:
        verify_model_token(_extract_request_token(request))
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="请求体必须是 JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

    settings = BrowserModelProxySettings.from_env()
    model = str(payload.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    if model not in settings.allowed_models:
        raise HTTPException(status_code=400, detail=f"不允许使用模型: {model}")
    if not settings.deepseek_api_key:
        raise HTTPException(status_code=503, detail="浏览器模板模型代理尚未配置")
    if "model" not in payload:
        payload = {**payload, "model": model}

    upstream_headers = {
        "content-type": "application/json",
        "x-api-key": settings.deepseek_api_key,
        "authorization": f"Bearer {settings.deepseek_api_key}",
        "anthropic-version": request.headers.get("anthropic-version", "2023-06-01"),
    }
    beta_header = request.headers.get("anthropic-beta")
    if beta_header:
        upstream_headers["anthropic-beta"] = beta_header

    client = _new_upstream_client()
    upstream_request = client.build_request(
        "POST",
        f"{settings.deepseek_base_url}/{normalized_path}",
        headers=upstream_headers,
        json=payload,
    )
    try:
        upstream_response = await client.send(upstream_request, stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail="模型上游服务连接失败") from exc

    response_headers: dict[str, str] = {}
    for key in ("content-type", "retry-after", "x-request-id"):
        value = upstream_response.headers.get(key)
        if value:
            response_headers[key] = value
    media_type = upstream_response.headers.get("content-type", "application/json").split(";", 1)[0]
    return StreamingResponse(
        _stream_upstream(upstream_response, client),
        status_code=upstream_response.status_code,
        headers=response_headers,
        media_type=media_type,
    )
