from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import browser_authoring_gateway as gateway


async def _acknowledge_command(payload: dict, *, agent_id: str = "a1") -> None:
    command_id = str(payload.get("command_id") or "")
    if not command_id:
        return
    await gateway.route_agent_message(
        agent_id=agent_id,
        token="system-token",
        msg={
            "type": "authoring_command_ack",
            "command_id": command_id,
            "session_id": str(payload.get("session_id") or ""),
            "event": str(payload.get("event") or ""),
            "ok": True,
        },
    )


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
async def test_authoring_handoff_request_creates_and_notifies_once(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    mcp_calls: list[tuple[str, dict]] = []
    notifications: list[dict] = []

    async def send_agent(_payload):
        return None

    async def fake_call_mcp_tool(name, arguments):
        mcp_calls.append((name, arguments))
        return {
            "success": True,
            "handoff_session_id": "handoff-1",
            "handoff_token": "capability-token",
        }

    async def fake_append(*_args, **_kwargs):
        return {"success": True}

    monkeypatch.setattr(gateway, "call_mcp_tool", fake_call_mcp_tool)
    monkeypatch.setattr(
        gateway,
        "notify_authoring_handoff_link",
        lambda **kwargs: notifications.append(kwargs) or True,
    )
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_append)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(
        session_id="s1",
        agent_id="a1",
        command={"instruction_revision": 1},
    )
    message = {
        "type": "authoring_handoff_requested",
        "id": "handoff-delivery-1",
        "session_id": "s1",
        "instruction_revision": 1,
        "challenge_type": "SLIDER_CAPTCHA",
    }

    assert await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg=message,
    )
    assert await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg=message,
    )

    assert mcp_calls == [
        (
            "browser_handoff_session_create",
            {
                "worker_token": "system-token",
                "context_type": "authoring_session",
                "context_id": "s1",
                "agent_id": "a1",
                "profile_key": "浏览器模板制作",
                "reason": "SLIDER_CAPTCHA",
                "expires_in_seconds": 10800,
            },
        )
    ]
    assert len(notifications) == 1
    assert notifications[0]["session_id"] == "s1"
    assert notifications[0]["handoff_session_id"] == "handoff-1"
    assert notifications[0]["challenge_type"] == "SLIDER_CAPTCHA"
    assert notifications[0]["link"].endswith(
        "/handoff?t=capability-token"
    )


@pytest.mark.asyncio
async def test_cancel_session_expires_active_authoring_handoff(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    mcp_calls: list[tuple[str, dict]] = []

    async def send_agent(payload):
        await _acknowledge_command(payload)

    async def fake_call_mcp_tool(name, arguments):
        mcp_calls.append((name, arguments))
        if name == "browser_handoff_session_create":
            return {
                "success": True,
                "handoff_session_id": "handoff-1",
                "handoff_token": "capability-token",
            }
        return {"success": True, "session": {"status": "expired"}}

    async def fake_persist(*_args, **_kwargs):
        return {
            "success": True,
            "session": {"agent_cleanup_confirmed": True},
        }

    monkeypatch.setattr(gateway, "call_mcp_tool", fake_call_mcp_tool)
    monkeypatch.setattr(
        gateway,
        "notify_authoring_handoff_link",
        lambda **_kwargs: True,
    )
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_persist)
    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_persist)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    gateway._agents["a1"].token = "system-token"
    await gateway.start_session(
        session_id="s1",
        agent_id="a1",
        command={"instruction_revision": 1},
    )
    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_handoff_requested",
            "id": "handoff-delivery-1",
            "session_id": "s1",
            "instruction_revision": 1,
            "challenge_type": "SLIDER_CAPTCHA",
        },
    )

    assert await gateway.cancel_session(session_id="s1") is True
    assert mcp_calls[-1] == (
        "browser_handoff_session_expire",
        {
            "worker_token": "system-token",
            "handoff_session_id": "handoff-1",
            "reason": "authoring_cancelled",
        },
    )


@pytest.mark.asyncio
async def test_user_message_revision_watermark_never_moves_backwards() -> None:
    gateway.reset_for_tests()
    sent: list[dict] = []

    async def send(payload):
        sent.append(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send,
    )
    await gateway.start_session(
        session_id="s1",
        agent_id="a1",
        command={"instruction_revision": 1},
    )

    await gateway.send_user_message(
        session_id="s1", message="newer", instruction_revision=3,
    )
    await gateway.send_user_message(
        session_id="s1", message="older", instruction_revision=2,
    )

    assert gateway._session_instruction_revisions["s1"] == 3
    assert [item["instruction_revision"] for item in sent[1:]] == [3, 2]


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

    async def fake_candidate(*_args, **_kwargs):
        return {"success": True, "accepted": True}

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_persist)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_persist)
    monkeypatch.setattr(
        gateway, "browser_authoring_result_candidate_record", fake_candidate,
    )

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
async def test_latest_candidate_replays_and_supersedes_older_cached_status(monkeypatch) -> None:
    gateway.reset_for_tests()
    agent_events: list[dict] = []

    async def fake_persist(*_args, **_kwargs):
        return {"success": True}

    async def fake_candidate(*_args, **_kwargs):
        return {"success": True, "accepted": True}

    async def send_agent(payload):
        agent_events.append(payload)

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_persist)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_persist)
    monkeypatch.setattr(
        gateway, "browser_authoring_result_candidate_record", fake_candidate,
    )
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
        msg={
            "type": "authoring_result_candidate",
            "id": "candidate-1",
            "session_id": "s1",
            "instruction_revision": 1,
            "result_contract": {"task": "orders", "version": 2},
        },
    )
    received: list[dict] = []

    async def send_controller(payload):
        received.append(payload)

    first = await gateway.open_controller(
        session_id="s1",
        controller_id="c1",
        send_json=send_controller,
    )

    assert [item["type"] for item in received] == ["controller_ready", "result_candidate"]
    assert received[-1]["result_contract"] == {"task": "orders", "version": 2}
    assert received[-1]["revision"] > 0
    assert received[-1]["replayed"] is True

    await gateway.close_controller(first)
    received.clear()
    await gateway.open_controller(
        session_id="s1",
        controller_id="c2",
        send_json=send_controller,
    )
    assert [item["type"] for item in received] == ["controller_ready", "result_candidate"]


@pytest.mark.asyncio
async def test_reliable_candidate_delivery_is_deduplicated(monkeypatch) -> None:
    gateway.reset_for_tests()
    appended: list[dict] = []

    async def fake_update(*_args, **_kwargs):
        return {"success": True}

    async def fake_candidate(*_args, **kwargs):
        appended.append(kwargs)
        return {"success": True, "accepted": True}

    async def send_agent(payload):
        await _acknowledge_command(payload)

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(
        gateway, "browser_authoring_result_candidate_record", fake_candidate,
    )
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    message = {
        "type": "authoring_result_candidate",
        "id": "delivery-1",
        "session_id": "s1",
        "instruction_revision": 1,
        "result_contract": {"task": "orders"},
    }

    assert await gateway.route_agent_message(
        agent_id="a1", token="system-token", msg=message,
    )
    assert await gateway.route_agent_message(
        agent_id="a1", token="system-token", msg=message,
    )

    assert len(appended) == 1


@pytest.mark.asyncio
async def test_stale_candidate_is_acked_without_persistence_or_broadcast(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    controller_events: list[dict] = []
    candidate_calls: list[dict] = []

    async def send_agent(_payload):
        return None

    async def send_controller(payload):
        controller_events.append(payload)

    async def fake_candidate(*_args, **kwargs):
        candidate_calls.append(kwargs)
        return {"success": True, "accepted": True}

    monkeypatch.setattr(
        gateway, "browser_authoring_result_candidate_record", fake_candidate,
    )
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(
        session_id="s1",
        agent_id="a1",
        command={"instruction_revision": 2},
    )
    await gateway.open_controller(
        session_id="s1", controller_id="c1", send_json=send_controller,
    )
    controller_events.clear()

    handled = await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_result_candidate",
            "id": "stale-delivery",
            "session_id": "s1",
            "instruction_revision": 1,
            "result_contract": {"version": "stale"},
        },
    )

    assert handled is True
    assert candidate_calls == []
    assert controller_events == []
    assert ("a1", "s1", "stale-delivery") in gateway._processed_delivery_ids


@pytest.mark.asyncio
async def test_durable_duplicate_candidate_is_acked_without_rebroadcast(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    controller_events: list[dict] = []

    async def send_agent(_payload):
        return None

    async def send_controller(payload):
        controller_events.append(payload)

    async def duplicate_candidate(*_args, **_kwargs):
        return {"success": True, "accepted": True, "duplicate": True}

    monkeypatch.setattr(
        gateway,
        "browser_authoring_result_candidate_record",
        duplicate_candidate,
    )
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(
        session_id="s1",
        agent_id="a1",
        command={"instruction_revision": 3},
    )
    await gateway.open_controller(
        session_id="s1", controller_id="c1", send_json=send_controller,
    )
    controller_events.clear()

    assert await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_result_candidate",
            "id": "durable-delivery",
            "session_id": "s1",
            "instruction_revision": 3,
            "result_contract": {"version": "must-not-rebroadcast"},
        },
    )
    assert controller_events == []
    assert gateway._latest_candidates == {}


@pytest.mark.asyncio
async def test_cancel_clears_processed_delivery_ids_for_session(monkeypatch) -> None:
    gateway.reset_for_tests()

    async def fake_persist(*_args, **_kwargs):
        return {"success": True}

    async def fake_candidate(*_args, **_kwargs):
        return {"success": True, "accepted": True}

    async def send_agent(payload):
        await _acknowledge_command(payload)

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_persist)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_persist)
    monkeypatch.setattr(
        gateway, "browser_authoring_result_candidate_record", fake_candidate,
    )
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
            "type": "authoring_result_candidate",
            "id": "delivery-1",
            "session_id": "s1",
            "instruction_revision": 1,
            "result_contract": {"task": "orders"},
        },
    )

    assert ("a1", "s1", "delivery-1") in gateway._processed_delivery_ids
    assert await gateway.cancel_session(session_id="s1") is True
    assert not any(key[1] == "s1" for key in gateway._processed_delivery_ids)


@pytest.mark.parametrize(
    "unsafe_payload",
    [
        {"login_password": "raw-secret"},
        {"nested": [{"passwd": "raw-secret"}]},
        {"nested": {"pwd": "raw-secret"}},
        {"secret": "raw-secret"},
        {"credential": {"value": "raw-secret"}},
        {"otp": "123456"},
        {"nested": {"secret_value": "raw-secret"}},
        {"nested": {"otp_code": "123456"}},
        {"message": "password: raw-secret"},
        {"url": "https://mail.example/inbox?token=fixture-secret-token"},
        {"message": "邮箱buyer@example.com，密码huntertwo"},
    ],
)
def test_recursive_secret_guard_rejects_sensitive_keys_and_values(unsafe_payload) -> None:
    assert gateway._contains_secret_data(unsafe_payload) is True


def test_recursive_secret_guard_rejects_compact_unicode_credentials() -> None:
    assert gateway._contains_secret_data("用户名张三，密码测试123") is True
    assert gateway._contains_secret_data("用户名李四，密码测试口令") is True
    assert gateway._contains_secret_data("账号已填写，密码测试口令") is True
    assert gateway._contains_secret_data("密码已填写123") is True
    assert gateway._contains_secret_data("打开163邮箱收件箱第5封邮件") is False


@pytest.mark.parametrize(
    "safe_narration",
    [
        "邮箱已填写，现在填写密码。",
        "账号已填写，现在填写密码。",
        "账号填写完成，接下来输入密码。",
        "账号已输入，接下来填写密码。",
        "密码已填写，准备登录。",
        "账号和密码都已填写。",
        "用户名输入框已找到。",
        "账号[已脱敏]，密码[已脱敏]",
        "账号 [REDACTED]，密码 [REDACTED]",
    ],
)
def test_recursive_secret_guard_allows_credential_workflow_narration(
    safe_narration: str,
) -> None:
    assert gateway._contains_secret_data(safe_narration) is False


@pytest.mark.asyncio
async def test_unsafe_assistant_narration_is_replaced_without_cancelling_session(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    persistence_calls: list[tuple[str, object]] = []
    controller_events: list[dict] = []
    agent_events: list[dict] = []

    async def send_agent(payload):
        agent_events.append(payload)
        await _acknowledge_command(payload)

    async def send_controller(payload):
        controller_events.append(payload)

    async def fake_append(_token, _session_id, event_type, _actor, summary):
        persistence_calls.append((event_type, summary))
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_append)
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
    controller_events.clear()

    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_assistant_delta",
            "id": "delta-1",
            "session_id": "s1",
            "text": "账号填写成功，下一步输入密码。",
        },
    )

    safe_text = "Agent 正在继续操作，登录信息已隐藏。"
    assert persistence_calls == [("assistant_delta", {"text": safe_text})]
    assert controller_events == [
        {"type": "assistant_delta", "session_id": "s1", "text": safe_text}
    ]
    assert not any(item.get("event") == "authoring_cancel" for item in agent_events)

    await gateway.close_controller(controller)


def test_recursive_secret_guard_allows_parameterized_login_metadata() -> None:
    payload = {
        "result_contract": {
            "replay_steps": [
                {
                    "action": "login_if_needed",
                    "username_selector": "#username",
                    "password_selector": "#password",
                    "username_value_from": "params.login_username",
                    "password_value_from": "params.login_password",
                }
            ],
            "params_schema": {
                "properties": {
                    "login_username": {"type": "string"},
                    "login_password": {"type": "string", "format": None},
                },
                "required": ["login_username", "login_password"],
            },
        }
    }

    assert gateway._contains_secret_data(payload) is False


@pytest.mark.asyncio
async def test_unsafe_candidate_records_safe_error_and_never_persists_or_broadcasts_raw(
    monkeypatch,
    caplog,
) -> None:
    gateway.reset_for_tests()
    persistence_calls: list[tuple[str, object]] = []
    controller_events: list[dict] = []
    agent_events: list[dict] = []

    async def send_agent(payload):
        agent_events.append(payload)
        await _acknowledge_command(payload)

    async def send_controller(payload):
        controller_events.append(payload)

    async def fake_update(_token, _session_id, patch):
        persistence_calls.append(("update", patch))
        return {"success": True}

    async def fake_append(_token, _session_id, event_type, _actor, summary):
        persistence_calls.append((event_type, summary))
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_append)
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
    controller_events.clear()

    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={
            "type": "authoring_result_candidate",
            "session_id": "s1",
            "result_contract": {"steps": [{"login_password": "raw-secret"}]},
        },
    )

    assert persistence_calls == [
        (
            "update",
            {
                "status": "failed",
                "current_error": "登录信息脱敏校验未通过，模板制作已安全停止，请重新开始",
            },
        ),
        (
            "security_error",
            {"code": "unsafe_authoring_event", "event_type": "result_candidate"},
        ),
    ]
    assert controller_events == [
        {
            "type": "error",
            "session_id": "s1",
            "code": "unsafe_authoring_event",
            "error": "登录信息脱敏校验未通过，模板制作已安全停止，请重新开始",
        }
    ]
    assert "raw-secret" not in caplog.text
    assert "raw-secret" not in repr(persistence_calls)
    assert "raw-secret" not in repr(controller_events)
    assert {
        key: agent_events[-1][key]
        for key in ("type", "event", "session_id")
    } == {"type": "event", "event": "authoring_cancel", "session_id": "s1"}
    assert agent_events[-1]["command_id"]

    await gateway.close_controller(controller)
    controller_events.clear()
    await gateway.open_controller(
        session_id="s1",
        controller_id="c2",
        send_json=send_controller,
    )
    assert [item["type"] for item in controller_events] == ["controller_ready"]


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
async def test_reliable_status_persistence_failure_is_not_acknowledged(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()

    async def send_agent(_payload):
        return None

    async def fail_update(*_args, **_kwargs):
        raise RuntimeError("temporary database outage")

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fail_update)
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(
        session_id="s1",
        agent_id="a1",
        command={"instruction_revision": 1},
    )

    with pytest.raises(
        gateway.AgentMessageDeliveryError,
        match="transient authoring persistence failure",
    ):
        await gateway.route_agent_message(
            agent_id="a1",
            token="system-token",
            msg={
                "type": "authoring_status",
                "id": "status-delivery-1",
                "session_id": "s1",
                "instruction_revision": 1,
                "status": "exploring",
            },
        )

    assert ("a1", "s1", "status-delivery-1") not in gateway._processed_delivery_ids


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
async def test_controller_pause_resume_and_cancel_route_to_agent(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    agent_events: list[dict] = []
    controller_events: list[dict] = []
    monkeypatch.setattr(
        gateway.browser_model_proxy,
        "create_model_token",
        lambda **_kwargs: "fresh-model-token",
    )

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
    assert agent_events[1]["model_token"] == "fresh-model-token"


@pytest.mark.asyncio
async def test_user_message_refreshes_model_token(monkeypatch) -> None:
    gateway.reset_for_tests()
    sent: list[dict] = []
    monkeypatch.setattr(
        gateway.browser_model_proxy,
        "create_model_token",
        lambda **_kwargs: "fresh-message-token",
    )

    async def send(payload):
        sent.append(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    await gateway.send_user_message(
        session_id="s1",
        message="继续采集",
        instruction_revision=2,
    )

    assert sent[-1]["event"] == "authoring_user_message"
    assert sent[-1]["model_token"] == "fresh-message-token"


@pytest.mark.asyncio
async def test_offline_cancel_is_replayed_on_agent_reconnect_and_remains_idempotent() -> None:
    gateway.reset_for_tests()
    original_events: list[dict] = []
    reconnected_events: list[dict] = []

    async def send_original(payload):
        original_events.append(payload)

    async def send_reconnected(payload):
        reconnected_events.append(payload)
        await _acknowledge_command(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_original,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    await gateway.unregister_agent("a1")

    assert await gateway.cancel_session(session_id="s1") is False
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_reconnected,
    )
    await gateway.retry_pending_cancellations(agent_id="a1")

    assert len(reconnected_events) == 1
    assert {
        key: reconnected_events[0][key]
        for key in ("type", "event", "session_id")
    } == {"type": "event", "event": "authoring_cancel", "session_id": "s1"}
    assert reconnected_events[0]["command_id"]
    assert await gateway.cancel_session(session_id="s1") is True
    assert len(reconnected_events) == 1


@pytest.mark.asyncio
async def test_register_agent_restores_live_session_and_retries_terminal_cleanup(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    sent: list[dict] = []
    updates: list[tuple[str, dict, dict]] = []

    async def fake_recoverable(_token, _agent_id):
        return {
            "success": True,
            "sessions": [
                {
                    "id": "s-live",
                    "status": "exploring",
                    "instruction_revision": 4,
                },
                {
                    "id": "s-terminal",
                    "status": "published",
                    "instruction_revision": 2,
                    "agent_cleanup_confirmed": False,
                },
            ],
        }

    async def fake_update(_token, session_id, patch, **kwargs):
        updates.append((session_id, patch, kwargs))
        return {
            "success": True,
            "session": {"id": session_id, **patch},
        }

    async def send_agent(payload):
        sent.append(payload)
        await _acknowledge_command(payload)

    monkeypatch.setattr(
        gateway, "browser_authoring_recoverable_list", fake_recoverable,
    )
    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
        token="system-token",
        active_sessions=[
            {"session_id": "s-live", "instruction_revision": 4},
        ],
    )

    assert gateway._session_agents == {
        "s-live": "a1",
        "s-terminal": "a1",
    }
    assert gateway._session_instruction_revisions == {
        "s-live": 4,
        "s-terminal": 2,
    }
    assert gateway._pending_cancellations == {"s-terminal"}

    await gateway.retry_pending_cancellations(agent_id="a1")

    assert [item["session_id"] for item in sent] == ["s-terminal"]
    assert updates == [
        (
            "s-terminal",
            {"agent_cleanup_confirmed": True},
            {},
        ),
    ]
    assert gateway._pending_cancellations == set()
    assert "s-terminal" in gateway._confirmed_cancellations
    assert gateway._session_instruction_revisions == {"s-live": 4}


@pytest.mark.asyncio
async def test_register_agent_fails_orphaned_live_session_before_cleanup(
    monkeypatch,
) -> None:
    gateway.reset_for_tests()
    updates: list[tuple[str, dict, dict]] = []
    sent: list[dict] = []

    async def fake_recoverable(_token, _agent_id):
        return {
            "success": True,
            "sessions": [
                {
                    "id": "s-orphan",
                    "status": "paused",
                    "instruction_revision": 8,
                },
            ],
        }

    async def fake_update(_token, session_id, patch, **kwargs):
        updates.append((session_id, patch, kwargs))
        return {
            "success": True,
            "session": {"id": session_id, **patch},
        }

    async def send_agent(payload):
        sent.append(payload)
        await _acknowledge_command(payload)

    monkeypatch.setattr(
        gateway, "browser_authoring_recoverable_list", fake_recoverable,
    )
    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_update)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
        token="system-token",
        active_sessions=[],
    )
    await gateway.retry_pending_cancellations(agent_id="a1")

    assert updates[0] == (
        "s-orphan",
        {
            "status": "failed",
            "current_error": "browser-agent 重启，临时制作会话已失效，请重新开始",
            "agent_cleanup_confirmed": False,
        },
        {"expected_statuses": ["paused"], "expected_instruction_revision": 8},
    )
    assert updates[1] == (
        "s-orphan",
        {"agent_cleanup_confirmed": True},
        {},
    )
    assert [item["session_id"] for item in sent] == ["s-orphan"]
    assert gateway._pending_cancellations == set()


@pytest.mark.asyncio
async def test_late_agent_event_is_ignored_after_cancel_confirmation(monkeypatch) -> None:
    gateway.reset_for_tests()
    persistence_calls: list[tuple] = []
    controller_events: list[dict] = []

    async def send_agent(payload):
        await _acknowledge_command(payload)

    async def send_controller(payload):
        controller_events.append(payload)

    async def fake_persist(*args, **kwargs):
        persistence_calls.append((args, kwargs))
        return {"success": True}

    monkeypatch.setattr(gateway, "browser_authoring_session_update", fake_persist)
    monkeypatch.setattr(gateway, "browser_authoring_event_append", fake_persist)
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
    assert await gateway.cancel_session(session_id="s1") is True

    await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={"type": "authoring_status", "session_id": "s1", "status": "paused"},
    )

    assert persistence_calls == []
    assert controller_events == []


@pytest.mark.asyncio
async def test_cancel_is_not_confirmed_until_agent_applies_command(monkeypatch) -> None:
    gateway.reset_for_tests()
    sent: list[dict] = []

    async def send_agent(payload):
        sent.append(payload)

    monkeypatch.setattr(gateway, "_COMMAND_ACK_TIMEOUT_SECONDS", 0.01)
    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send_agent,
    )
    await gateway.start_session(session_id="s1", agent_id="a1", command={})
    sent.clear()

    assert await gateway.cancel_session(session_id="s1") is False
    assert sent[0]["event"] == "authoring_cancel"
    assert sent[0]["command_id"]
    assert "s1" in gateway._pending_cancellations
    assert "s1" not in gateway._confirmed_cancellations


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
