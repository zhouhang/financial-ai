"""Deterministic classification for visible browser security challenges."""
from __future__ import annotations

from collections.abc import Iterable

_SLIDER_MARKERS = (
    "滑块",
    "拖动滑块",
    "拖动完成",
    "完成拼图",
    "滑动验证",
    "向右滑动",
    "slide to verify",
    "slider captcha",
)
_QR_MARKERS = (
    "扫码确认",
    "扫码验证",
    "扫描二维码",
    "二维码确认",
    "qr confirmation",
    "scan qr",
)
_SMS_MARKERS = (
    "请输入短信验证码",
    "验证码已发送",
    "已发送验证码",
    "sms code",
    "sms otp",
    "one-time password",
)
_CAPTCHA_MARKERS = (
    "图形验证码",
    "图片验证码",
    "字符验证码",
    "captcha",
)
_RISK_MARKERS = (
    "请完成下列验证",
    "安全校验",
    "安全验证",
    "身份验证",
    "人机验证",
    "风险验证",
    "verification required",
    "security verification",
)


def classify_challenge(texts: Iterable[str]) -> str:
    visible_text = "\n".join(str(item or "") for item in texts).lower()
    for challenge_type, markers in (
        ("SLIDER_CAPTCHA", _SLIDER_MARKERS),
        ("QR_CONFIRMATION", _QR_MARKERS),
        ("SMS_OTP", _SMS_MARKERS),
        ("CAPTCHA", _CAPTCHA_MARKERS),
        ("RISK_VERIFICATION", _RISK_MARKERS),
    ):
        if any(marker in visible_text for marker in markers):
            return challenge_type
    return ""
