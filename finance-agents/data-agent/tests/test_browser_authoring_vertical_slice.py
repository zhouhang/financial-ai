from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest


BROWSER_AGENT_ROOT = Path(__file__).resolve().parents[2] / "browser-agent"
if str(BROWSER_AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(BROWSER_AGENT_ROOT))

from finance_browser_agent.authoring.coordinator import (  # noqa: E402
    BrowserTemplateAuthoringCoordinator,
)
from finance_browser_agent.authoring.models import AuthoringRuntimeSettings  # noqa: E402
from services import browser_authoring_gateway as gateway  # noqa: E402


class FakeSession:
    def __init__(self) -> None:
        self.frame_id = 0
        self.closed = False

    def capture_frame(self) -> dict:
        self.frame_id += 1
        return {
            "frame_id": self.frame_id,
            "mime": "image/jpeg",
            "width": 1200,
            "height": 800,
            "data": "ZmFrZS1mcmFtZQ==",
        }

    def close(self) -> None:
        self.closed = True


class VerticalSliceRuntime:
    async def run(self, _request):
        yield {"type": "assistant_delta", "text": "正在观察页面"}
        yield {"type": "tool_call", "id": "call-observe", "name": "observe_page"}
        yield {"type": "tool_result", "tool_use_id": "call-observe", "is_error": False}
        yield {"type": "tool_call", "id": "call-nav", "name": "navigate"}
        await asyncio.sleep(0.06)
        yield {"type": "done"}


@pytest.mark.asyncio
async def test_gateway_and_browser_coordinator_vertical_slice_replays_state(monkeypatch) -> None:
    gateway.reset_for_tests()
    persisted: list[tuple[str, dict]] = []
    controller_events: list[dict] = []

    async def fake_update(_token, _session_id, patch):
        persisted.append(("update", dict(patch)))
        return {"success": True}

    async def fake_append(_token, _session_id, event_type, _actor, summary):
        persisted.append((event_type, dict(summary)))
        return {"success": True}

    async def send_controller(payload):
        controller_events.append(dict(payload))

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_append)

    coordinator: BrowserTemplateAuthoringCoordinator

    async def send_agent_command(payload):
        assert payload["event"] == "authoring_start"
        await coordinator.handle_event(payload)

    async def send_browser_event(payload):
        await gateway.route_agent_message(
            agent_id="browser-agent-1",
            token="system-token",
            msg=payload,
        )
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send_browser_event,
        runtime=VerticalSliceRuntime(),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 20, 30),
        enabled=True,
        frame_interval_seconds=0.01,
    )
    await gateway.register_agent(
        agent_id="browser-agent-1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent_command,
    )
    controller = await gateway.open_controller(
        session_id="session-1",
        controller_id="controller-1",
        send_json=send_controller,
    )
    await gateway.start_session(
        session_id="session-1",
        agent_id="browser-agent-1",
        command={
            "natural_language_goal": "观察并打开订单页面",
            "model": "deepseek-v4-pro",
            "model_base_url": "http://model-proxy",
            "model_token": "short-token",
        },
    )
    await coordinator.wait("session-1")

    relevant = []
    for event in controller_events:
        if event.get("type") == "status" and event.get("status") == "exploring":
            continue
        if event.get("type") in {
            "status",
            "assistant_delta",
            "tool_started",
            "tool_completed",
            "frame",
        }:
            relevant.append(event)

    first_frame = next(index for index, item in enumerate(relevant) if item["type"] == "frame")
    relevant = relevant[: first_frame + 1] + [
        next(
            item
            for item in relevant[first_frame + 1 :]
            if item.get("type") == "status" and item.get("status") == "paused"
        )
    ]
    assert [item["type"] for item in relevant] == [
        "status",
        "assistant_delta",
        "tool_started",
        "tool_completed",
        "tool_started",
        "frame",
        "status",
    ]
    assert relevant[0]["status"] == "connecting_agent"
    assert relevant[2]["tool"] == "observe_page"
    assert relevant[3]["tool"] == "observe_page"
    assert relevant[4]["tool"] == "navigate"
    assert relevant[-1]["status"] == "paused"
    assert any(kind == "assistant_delta" for kind, _summary in persisted)

    await gateway.close_controller(controller)
    replayed: list[dict] = []

    async def send_replayed(payload):
        replayed.append(dict(payload))

    await gateway.open_controller(
        session_id="session-1",
        controller_id="controller-2",
        send_json=send_replayed,
    )
    assert [item["type"] for item in replayed] == ["controller_ready", "status", "frame"]
    assert replayed[1]["status"] == "paused"
    assert replayed[2]["frame_id"] >= 1

    await coordinator.cancel_all()
    gateway.reset_for_tests()
