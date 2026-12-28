"""浏览器风控 handoff 的短期 capability token。

token 是无状态 bearer 能力,绑定 handoff session 和业务上下文,供责任人链接打开时
换取 session 描述和临时控制能力。不编码任何凭证/profile 路径/CDP 端口。
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt

_PURPOSE = "browser_handoff"
_ALG = "HS256"
_DEFAULT_TTL_SECONDS = 900  # 15 分钟


def _secret() -> str:
    return os.getenv("JWT_SECRET", "tally-secret-change-in-production")


def build_handoff_token(
    *,
    handoff_session_id: str,
    company_id: str = "",
    context_type: str = "",
    context_id: str = "",
    ttl_seconds: int = _DEFAULT_TTL_SECONDS,
) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "purpose": _PURPOSE,
        "handoff_session_id": str(handoff_session_id),
        "iat": now,
        "exp": now + timedelta(seconds=int(ttl_seconds) if ttl_seconds else _DEFAULT_TTL_SECONDS),
        "jti": str(uuid.uuid4()),
    }
    if company_id:
        payload["company_id"] = str(company_id)
    elif context_type and context_id:
        payload["context_type"] = str(context_type)
        payload["context_id"] = str(context_id)
    else:
        raise ValueError("handoff token requires company_id or context binding")
    return jwt.encode(payload, _secret(), algorithm=_ALG)


def _has_valid_binding(payload: dict) -> bool:
    if payload.get("company_id"):
        return True
    return bool(payload.get("context_type") and payload.get("context_id"))


def verify_handoff_token(token: str) -> Optional[dict]:
    try:
        payload = jwt.decode(str(token or ""), _secret(), algorithms=[_ALG])
    except jwt.InvalidTokenError:
        return None
    if payload.get("purpose") != _PURPOSE:
        return None
    if not payload.get("handoff_session_id") or not _has_valid_binding(payload):
        return None
    return payload


def decode_handoff_token_unverified(token: str) -> Optional[dict]:
    """解码 handoff token 的非敏感 claims,仅用于过期落库。

    仍然校验签名和 purpose,但不校验 exp。调用方不得据此授予控制能力。
    """
    try:
        payload = jwt.decode(
            str(token or ""),
            _secret(),
            algorithms=[_ALG],
            options={"verify_exp": False},
        )
    except jwt.InvalidTokenError:
        return None
    if payload.get("purpose") != _PURPOSE:
        return None
    if not payload.get("handoff_session_id") or not _has_valid_binding(payload):
        return None
    return payload
