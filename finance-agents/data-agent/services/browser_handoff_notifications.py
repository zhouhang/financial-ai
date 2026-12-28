"""Notification helpers for browser handoff links."""
from __future__ import annotations

import logging
import os

from config import BROWSER_COLLECTION_ALERT_RECIPIENT_KEYWORD
from services.browser_alerts import browser_alert_sent, record_browser_alert_sent
from services.notifications.dingtalk_dws import DingTalkDwsAdapter

logger = logging.getLogger(__name__)

_CHALLENGE_LABELS = {
    "SLIDER_CAPTCHA": "滑块验证",
    "SMS_OTP": "短信验证码",
    "QR_CONFIRMATION": "扫码确认",
    "CAPTCHA": "图形验证码",
    "RISK_VERIFICATION": "安全验证",
}


def handoff_web_base_url() -> str:
    for key in ("TALLY_PUBLIC_WEB_BASE_URL", "TALLY_WEB_BASE_URL", "PUBLIC_WEB_BASE_URL"):
        value = os.getenv(key, "").strip().rstrip("/")
        if value:
            return value
    value = os.getenv("TALLY_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if value.endswith("/api"):
        return value[:-4].rstrip("/")
    return value


def build_handoff_link(token: str) -> str:
    base = handoff_web_base_url()
    return f"{base}/handoff?t={token}" if base else f"/handoff?t={token}"


def notify_authoring_handoff_link(
    *,
    session_id: str,
    handoff_session_id: str,
    challenge_type: str,
    link: str,
) -> bool:
    normalized_type = (
        challenge_type
        if challenge_type in _CHALLENGE_LABELS
        else "RISK_VERIFICATION"
    )
    dedupe_key = (
        f"browser_authoring_handoff:{session_id}:{handoff_session_id}"
    )
    if browser_alert_sent(dedupe_key):
        return True
    try:
        adapter = DingTalkDwsAdapter()
        resolved = adapter.resolve_user(
            keyword=BROWSER_COLLECTION_ALERT_RECIPIENT_KEYWORD or "周行"
        )
        receiver = getattr(resolved, "resolved_user", None)
        receiver_id = str(getattr(receiver, "user_id", "") or "").strip()
        if not bool(getattr(resolved, "success", False)) or not receiver_id:
            logger.error(
                "模板制作 handoff 接收人解析失败 session_id=%s code=%s",
                session_id,
                str(getattr(resolved, "code", "") or ""),
            )
            return False
        label = _CHALLENGE_LABELS[normalized_type]
        result = adapter.send_bot_message(
            title="Tally 浏览器模板制作人工验证",
            content=(
                f"浏览器模板制作触发{label}，Agent 已停止操作。\n\n"
                f"[打开远程控制]({link})\n\n"
                "完成验证后请点击页面底部“我已完成验证”。"
            ),
            to_user_id=receiver_id,
            content_type="markdown",
        )
        if not bool(getattr(result, "success", False)):
            logger.error(
                "模板制作 handoff 钉钉发送失败 session_id=%s code=%s",
                session_id,
                str(getattr(result, "code", "") or ""),
            )
            return False
        record_browser_alert_sent(
            dedupe_key,
            {
                "status": "sent",
                "provider": str(getattr(result, "provider", "") or "dingtalk_dws"),
                "message_id": str(getattr(result, "message_id", "") or ""),
                "receiver_user_id": receiver_id,
            },
        )
        return True
    except Exception:
        logger.exception(
            "模板制作 handoff 钉钉通知异常 session_id=%s",
            session_id,
        )
        return False
