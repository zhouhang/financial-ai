from __future__ import annotations

from types import SimpleNamespace

from services import browser_handoff_notifications as notifications


def test_authoring_slider_handoff_sends_remote_link_with_correct_reason(
    monkeypatch,
):
    sent = []
    recorded = []

    class FakeAdapter:
        def resolve_user(self, *, keyword):
            assert keyword == "模板负责人"
            return SimpleNamespace(
                success=True,
                resolved_user=SimpleNamespace(user_id="ding-user-1"),
            )

        def send_bot_message(self, **kwargs):
            sent.append(kwargs)
            return SimpleNamespace(
                success=True,
                provider="dingtalk_dws",
                message_id="message-1",
            )

    monkeypatch.setattr(
        notifications,
        "BROWSER_COLLECTION_ALERT_RECIPIENT_KEYWORD",
        "模板负责人",
    )
    monkeypatch.setattr(notifications, "DingTalkDwsAdapter", FakeAdapter)
    monkeypatch.setattr(notifications, "browser_alert_sent", lambda _key: False)
    monkeypatch.setattr(
        notifications,
        "record_browser_alert_sent",
        lambda key, payload: recorded.append((key, payload)),
    )

    assert notifications.notify_authoring_handoff_link(
        session_id="authoring-1",
        handoff_session_id="handoff-1",
        challenge_type="SLIDER_CAPTCHA",
        link="https://tally.example/handoff?t=safe-token",
    ) is True
    assert sent[0]["to_user_id"] == "ding-user-1"
    assert "滑块验证" in sent[0]["content"]
    assert "Agent 已停止操作" in sent[0]["content"]
    assert "https://tally.example/handoff?t=safe-token" in sent[0]["content"]
    assert recorded[0][0] == (
        "browser_authoring_handoff:authoring-1:handoff-1"
    )
