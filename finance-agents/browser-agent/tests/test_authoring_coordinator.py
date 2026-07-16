from __future__ import annotations

from finance_browser_agent.authoring.coordinator import BrowserTemplateAuthoringCoordinator
from finance_browser_agent.authoring.models import AuthoringRuntimeSettings
from finance_browser_agent.authoring.runtime import FakeAuthoringRuntime


class FakeSession:
    def __init__(self):
        self.closed = False
        self.frame_id = 0

    def capture_frame(self):
        self.frame_id += 1
        return {
            "frame_id": self.frame_id,
            "mime": "image/jpeg",
            "width": 1200,
            "height": 800,
            "data": "ZmFrZQ==",
        }

    def close(self):
        self.closed = True


async def test_authoring_start_opens_session_and_streams_events() -> None:
    sent = []
    sessions = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        session = FakeSession()
        sessions.append(session)
        return session

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([
            {"type": "assistant_delta", "text": "正在打开页面"},
            {"type": "provider_session", "session_id": "provider-1"},
            {"type": "done"},
        ]),
        session_factory=session_factory,
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
        frame_interval_seconds=0.01,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s1",
        "natural_language_goal": "打开订单页面",
        "model": "deepseek-v4-pro",
        "model_base_url": "http://proxy",
        "model_token": "token",
        "browser_profile_reference": "authoring-s1",
    })

    await coordinator.wait("s1")

    assert any(item["type"] == "authoring_assistant_delta" for item in sent)
    assert any(item["type"] == "authoring_provider_session" for item in sent)
    assert sum(item["type"] == "authoring_provider_session" for item in sent) == 1
    assert [item["status"] for item in sent if item["type"] == "authoring_status"] == [
        "connecting_agent", "exploring", "paused"
    ]
    await coordinator.cancel_all()
    assert sessions[0].closed is True


async def test_non_authoring_event_is_not_consumed() -> None:
    async def send(_payload):
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([]),
        enabled=True,
    )

    assert await coordinator.handle_event({"event": "handoff_start"}) is False


async def test_runtime_tool_events_use_data_agent_contract_names() -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([
            {"type": "tool_call", "id": "t1", "name": "observe_page", "input": {}},
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
            {"type": "done"},
        ]),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-tools",
        "natural_language_goal": "观察页面",
        "model_base_url": "http://proxy",
        "model_token": "token",
    })

    await coordinator.wait("s-tools")

    event_types = [item["type"] for item in sent]
    assert "authoring_tool_started" in event_types
    assert "authoring_tool_completed" in event_types
    assert "authoring_tool_call" not in event_types
    assert "authoring_tool_result" not in event_types
    started = next(item for item in sent if item["type"] == "authoring_tool_started")
    completed = next(item for item in sent if item["type"] == "authoring_tool_completed")
    assert (started["tool"], started["call_id"]) == ("observe_page", "t1")
    assert (completed["tool"], completed["call_id"], completed["success"]) == (
        "observe_page", "t1", True,
    )
    assert "input" not in started
    assert "content" not in completed
    await coordinator.cancel_all()
