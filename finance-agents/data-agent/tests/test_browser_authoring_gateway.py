from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import browser_authoring_gateway as gateway


@pytest.mark.asyncio
async def test_start_session_sends_command_to_bound_agent() -> None:
    gateway.reset_for_tests()
    sent: list[dict] = []

    async def send(payload):
        sent.append(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send,
    )
    assert gateway.select_authoring_agent() == "a1"
    await gateway.start_session(
        session_id="s1",
        agent_id="a1",
        command={"natural_language_goal": "采集订单"},
    )
    assert sent[0]["event"] == "authoring_start"
    assert sent[0]["session_id"] == "s1"


@pytest.mark.asyncio
async def test_register_agent_rejects_duplicate_online_agent_id() -> None:
    gateway.reset_for_tests()
    original_events: list[dict] = []
    replacement_events: list[dict] = []

    async def send_original(payload):
        original_events.append(payload)

    async def send_replacement(payload):
        replacement_events.append(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_original,
    )

    with pytest.raises(gateway.AgentAlreadyConnectedError):
        await gateway.register_agent(
            agent_id="a1",
            capabilities={"browser_template_authoring": True},
            send_event=send_replacement,
        )

    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    assert len(original_events) == 1
    assert replacement_events == []


@pytest.mark.asyncio
async def test_agent_frame_is_forwarded_only_to_bound_controller() -> None:
    gateway.reset_for_tests()
    received: list[dict] = []
    agent_events: list[dict] = []

    async def send(payload):
        received.append(payload)

    async def send_agent(payload):
        agent_events.append(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    await gateway.open_controller(session_id="s1", controller_id="c1", send_json=send)
    received.clear()
    handled = await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={"type": "authoring_frame", "session_id": "s1", "frame_id": 2, "data": "abc"},
    )
    assert handled is True
    assert received == [{"type": "frame", "session_id": "s1", "frame_id": 2, "data": "abc"}]


@pytest.mark.asyncio
async def test_latest_status_and_frame_replay_and_duplicate_controller_is_rejected(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    agent_events: list[dict] = []

    async def fake_persist(*_args, **_kwargs):
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_persist)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_persist)

    async def send_agent(payload):
        agent_events.append(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={"type": "authoring_status", "session_id": "s1", "status": "paused"},
    )
    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={"type": "authoring_frame", "session_id": "s1", "frame_id": 3, "data": "xyz"},
    )
    received: list[dict] = []

    async def send(payload):
        received.append(payload)

    first = await gateway.open_controller(session_id="s1", controller_id="c1", send_json=send)
    assert received[-2]["status"] == "paused"
    assert received[-1]["frame_id"] == 3
    with pytest.raises(gateway.ControllerAlreadyConnectedError):
        await gateway.open_controller(session_id="s1", controller_id="c2", send_json=send)
    await gateway.close_controller(first)
    received.clear()
    reopened = await gateway.open_controller(session_id="s1", controller_id="c3", send_json=send)
    assert reopened.controller_id == "c3"
    assert [item["type"] for item in received] == ["controller_ready", "status", "frame"]


@pytest.mark.asyncio
async def test_status_is_persisted_without_frame_or_dom(monkeypatch) -> None:
    gateway.reset_for_tests()
    calls: list[tuple[str, object]] = []

    async def send_agent(_payload):
        return None

    async def fake_update(token, session_id, patch):
        calls.append(("update", (token, session_id, patch)))
        return {"success": True}

    async def fake_append(token, session_id, event_type, actor, summary):
        calls.append(("append", (token, session_id, event_type, actor, summary)))
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_append)
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_status",
            "session_id": "s1",
            "status": "exploring",
            "message": "正在观察",
            "dom": "<html>secret</html>",
            "data": "frame-data",
        },
    )
    assert calls[0][1][2] == {"status": "exploring"}
    summary = calls[1][1][-1]
    assert summary == {"status": "exploring", "message": "正在观察"}


@pytest.mark.asyncio
async def test_runtime_tool_call_and_result_are_mapped_for_workbench(monkeypatch) -> None:
    gateway.reset_for_tests()
    received: list[dict] = []
    agent_events: list[dict] = []

    async def send(payload):
        received.append(payload)

    async def send_agent(payload):
        agent_events.append(payload)

    async def fake_update(*_args, **_kwargs):
        return {"success": True}

    async def fake_append(*_args, **_kwargs):
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_append)
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    await gateway.open_controller(session_id="s1", controller_id="c1", send_json=send)
    received.clear()

    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_tool_call",
            "session_id": "s1",
            "id": "call-1",
            "name": "navigate",
            "input": {"url": "https://example.test"},
        },
    )
    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_tool_result",
            "session_id": "s1",
            "tool_use_id": "call-1",
            "content": "full DOM is intentionally not relayed",
            "is_error": False,
        },
    )

    assert received == [
        {
            "type": "tool_started",
            "session_id": "s1",
            "tool": "navigate",
            "call_id": "call-1",
        },
        {
            "type": "tool_completed",
            "session_id": "s1",
            "tool": "navigate",
            "call_id": "call-1",
            "success": True,
            "error": "",
        },
    ]


@pytest.mark.asyncio
async def test_unbound_or_wrong_agent_cannot_persist_or_stream(monkeypatch) -> None:
    gateway.reset_for_tests()
    controller_events: list[dict] = []
    persistence_calls: list[tuple] = []

    async def send_controller(payload):
        controller_events.append(payload)

    async def fake_update(*args, **kwargs):
        persistence_calls.append(("update", args, kwargs))
        return {"success": True}

    async def fake_append(*args, **kwargs):
        persistence_calls.append(("append", args, kwargs))
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_append)
    await gateway.open_controller(
        session_id="s1",
        controller_id="c1",
        send_json=send_controller,
    )
    controller_events.clear()

    handled = await gateway.route_agent_message(
        agent_id="attacker-agent",
        token="valid-system-token",
        msg={"type": "authoring_status", "session_id": "s1", "status": "exploring"},
    )

    async def send_agent(_payload):
        return None

    await gateway.register_agent(
        agent_id="legitimate-agent",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="legitimate-agent", command={})
    wrong_agent_handled = await gateway.route_agent_message(
        agent_id="attacker-agent",
        token="valid-system-token",
        msg={"type": "authoring_frame", "session_id": "s1", "frame_id": 9, "data": "bad"},
    )

    assert handled is True
    assert wrong_agent_handled is True
    assert persistence_calls == []
    assert controller_events == []


@pytest.mark.asyncio
async def test_controller_pause_resume_and_cancel_route_to_agent() -> None:
    gateway.reset_for_tests()
    agent_events: list[dict] = []
    controller_events: list[dict] = []

    async def send_agent(payload):
        agent_events.append(payload)

    async def send_controller(payload):
        controller_events.append(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    controller = await gateway.open_controller(
        session_id="s1",
        controller_id="c1",
        send_json=send_controller,
    )
    agent_events.clear()
    for event_type in ("pause", "resume", "cancel"):
        await gateway.route_controller_message(controller, {"type": event_type})
    assert [event["event"] for event in agent_events] == [
        "authoring_pause",
        "authoring_resume",
        "authoring_cancel",
    ]


@pytest.mark.asyncio
async def test_browser_coordinator_statuses_are_valid_persistence_patches(monkeypatch) -> None:
    gateway.reset_for_tests()
    patches: list[dict] = []

    async def send_agent(_payload):
        return None

    async def fake_update(_token, _session_id, patch):
        patches.append(patch)
        return {"success": True}

    async def fake_append(*_args, **_kwargs):
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_append)
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})

    coordinator_statuses = ["connecting_agent", "exploring", "paused", "failed", "cancelled"]
    for status in coordinator_statuses:
        await gateway.route_agent_message(
            agent_id="a1",
            token="system-token",
            msg={"type": "authoring_status", "session_id": "s1", "status": status},
        )

    assert patches == [{"status": status} for status in coordinator_statuses]


@pytest.mark.asyncio
@pytest.mark.parametrize("validation_status", ["success", "failed"])
async def test_validation_result_is_summarized_and_atomically_recorded(
    monkeypatch,
    validation_status: str,
) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_record(_token, _session_id, validation):
        calls.append(("record", validation))
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_validation_record", fake_record)

    await gateway._persist_agent_message(
        token="system-token",
        session_id="s1",
        msg_type="authoring_validation_result",
        msg={
            "type": "authoring_validation_result",
            "validation_type": "replay",
            "browser_profile_reference": "profile-current",
            "draft_revision": 7,
            "status": validation_status,
            "result_summary": {"record_count": 3},
            "failed_step_id": "step-2" if validation_status == "failed" else None,
            "error_message": "selector missing" if validation_status == "failed" else None,
            "raw_browser_state": "must-not-persist",
        },
    )

    assert calls == [
        (
            "record",
            {
                "validation_type": "replay",
                "browser_profile_reference": "profile-current",
                "draft_revision": 7,
                "status": validation_status,
                "result_summary": {"record_count": 3},
                **(
                    {"failed_step_id": "step-2", "error_message": "selector missing"}
                    if validation_status == "failed"
                    else {}
                ),
            },
        ),
    ]


@pytest.mark.asyncio
async def test_validation_persistence_failure_sends_fixed_error_without_success_broadcast(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    controller_events: list[dict] = []

    async def send_agent(_payload):
        return None

    async def send_controller(payload):
        controller_events.append(payload)

    async def fail_record(*_args, **_kwargs):
        raise RuntimeError("database details must not leak")

    monkeypatch.setattr(gateway, "browser_authoring_validation_record", fail_record)
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    await gateway.open_controller(
        session_id="s1",
        controller_id="c1",
        send_json=send_controller,
    )
    controller_events.clear()

    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_validation_result",
            "session_id": "s1",
            "validation_type": "replay",
            "browser_profile_reference": "profile-current",
            "draft_revision": 7,
            "status": "success",
            "result_summary": {},
        },
    )

    assert controller_events == [
        {
            "type": "error",
            "session_id": "s1",
            "error": "validation persistence error",
        }
    ]


@pytest.mark.asyncio
async def test_validation_business_failure_sends_fixed_error_without_success_broadcast(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    controller_events: list[dict] = []

    async def send_agent(_payload):
        return None

    async def send_controller(payload):
        controller_events.append(payload)

    async def reject_record(*_args, **_kwargs):
        return {"success": False, "error": "db rejected"}

    monkeypatch.setattr(gateway, "browser_authoring_validation_record", reject_record)
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    await gateway.open_controller(
        session_id="s1",
        controller_id="c1",
        send_json=send_controller,
    )
    controller_events.clear()

    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_validation_result",
            "session_id": "s1",
            "validation_type": "replay",
            "browser_profile_reference": "profile-current",
            "draft_revision": 7,
            "status": "success",
            "result_summary": {},
        },
    )

    assert controller_events == [
        {
            "type": "error",
            "session_id": "s1",
            "error": "validation persistence error",
        }
    ]
