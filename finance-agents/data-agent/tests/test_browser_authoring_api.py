from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import jwt
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for _mod in (
    "langgraph.checkpoint.postgres",
    "langgraph.checkpoint.postgres.aio",
    "psycopg",
    "psycopg.conninfo",
    "psycopg.sql",
):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()

import server
from graphs.browser_authoring import api


def _token(role: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": "u1", "role": role, "iat": now, "exp": now + timedelta(hours=1)},
        api.JWT_SECRET,
        algorithm=api.JWT_ALGORITHM,
    )


def test_create_session_rejects_company_admin() -> None:
    client = TestClient(server.app)
    response = client.post(
        "/browser-template-authoring/sessions",
        headers={"Authorization": f"Bearer {_token('admin')}"},
        json={"natural_language_goal": "采集订单"},
    )
    assert response.status_code == 403


def test_create_session_returns_stream_token_and_starts_agent(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_create(_token_value, payload):
        calls.append(("create", payload))
        return {"success": True, "session": {"id": "s1", "status": "clarifying"}}

    async def fake_update(_token_value, session_id, patch):
        calls.append(("update", patch))
        return {
            "success": True,
            "session": {
                "id": session_id,
                "status": patch["status"],
                "browser_agent_id": patch["browser_agent_id"],
            },
        }

    async def fake_start_session(**kwargs):
        calls.append(("start", kwargs))

    monkeypatch.setattr(api, "browser_authoring_session_create", fake_create)
    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(api.gateway, "select_authoring_agent", lambda: "browser-agent-1")
    monkeypatch.setattr(api.gateway, "start_session", fake_start_session)
    monkeypatch.setenv("TALLY_PUBLIC_BASE_URL", "https://public.example/api")
    monkeypatch.delenv("BROWSER_TEMPLATE_MODEL_PROXY_PUBLIC_BASE_URL", raising=False)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"natural_language_goal": "采集订单"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["session"]["id"] == "s1"
    assert body["stream_token"]
    assert "model_token" not in body
    start = next(value for name, value in calls if name == "start")
    assert start["agent_id"] == "browser-agent-1"
    assert start["command"]["model"] == "deepseek-v4-pro"
    assert start["command"]["model_token"]
    assert start["command"]["model_base_url"].endswith("/browser-template-model")
    assert start["command"]["model_base_url"].startswith("http://testserver")
    create_payload = next(value for name, value in calls if name == "create")
    assert "base_template_version" not in create_payload


def test_create_session_redacts_credentials_only_from_durable_goal(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_create(_token_value, payload):
        calls.append(("create", payload))
        return {"success": True, "session": {"id": "s-secret", "status": "clarifying"}}

    async def fake_update(_token_value, session_id, patch):
        return {"success": True, "session": {"id": session_id, **patch}}

    async def fake_start_session(**kwargs):
        calls.append(("start", kwargs))

    monkeypatch.setattr(api, "browser_authoring_session_create", fake_create)
    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(api.gateway, "select_authoring_agent", lambda: "browser-agent-1")
    monkeypatch.setattr(api.gateway, "start_session", fake_start_session)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"natural_language_goal": "用户名: admin@example.com，密码 secret123，打开收件箱"},
    )

    assert response.status_code == 200
    durable = next(value for name, value in calls if name == "create")
    command = next(value for name, value in calls if name == "start")["command"]
    assert "admin@example.com" not in durable["natural_language_goal"]
    assert "secret123" not in durable["natural_language_goal"]
    assert durable["natural_language_goal"].count("[已脱敏]") == 2
    assert "admin@example.com" in command["natural_language_goal"]
    assert "secret123" in command["natural_language_goal"]


@pytest.mark.parametrize(
    ("goal", "secret_values"),
    [
        ("用户名：alice，密码：hunter2", ("alice", "hunter2")),
        ("账号 merchant_01；密码 p@ss-w0rd", ("merchant_01", "p@ss-w0rd")),
        ("用户名 alice 密码 hunter2", ("alice", "hunter2")),
        ("邮箱为 buyer@example.com，密码是 cn-secret", ("buyer@example.com", "cn-secret")),
        ("username: alice, password: hunter2", ("alice", "hunter2")),
        ("account merchant@example.com; password p@ss-w0rd", ("merchant@example.com", "p@ss-w0rd")),
        ("username alice password hunter2", ("alice", "hunter2")),
        ("email=buyer@example.com; login_password=mail-secret", ("buyer@example.com", "mail-secret")),
        ("login_username is admin; login_password is english-secret", ("admin", "english-secret")),
        (
            "打开邮箱，输入用户名2006user@example.com，密码19861201。",
            ("2006user@example.com", "19861201"),
        ),
        ("打开邮箱，输入用户名alice，密码huntertwo。", ("alice", "huntertwo")),
        ("用户名张三，密码测试123", ("张三", "测试123")),
        ("用户名李四，密码测试口令", ("李四", "测试口令")),
    ],
)
def test_redact_goal_credentials_supports_chinese_english_and_optional_colons(
    goal: str,
    secret_values: tuple[str, ...],
) -> None:
    redacted = api._redact_goal_secrets(goal)

    assert redacted.count("[已脱敏]") == len(secret_values)
    for value in secret_values:
        assert value not in redacted


@pytest.mark.parametrize(
    "goal",
    [
        "打开用户名设置页面并检查账号安全说明",
        "Open the username settings page and review the account security guide",
        "进入邮箱设置页面后检查密码策略说明",
        "用户名字段用于显示登录账号",
    ],
)
def test_redact_goal_credentials_does_not_damage_field_descriptions(goal: str) -> None:
    assert api._redact_goal_secrets(goal) == goal


def test_redact_goal_credentials_does_not_damage_mailbox_ordinal_description() -> None:
    goal = "打开163邮箱收件箱第5封邮件并下载附件"
    assert api._redact_goal_secrets(goal) == goal


def test_create_session_returns_conflict_without_capable_agent(monkeypatch) -> None:
    monkeypatch.setattr(api.gateway, "select_authoring_agent", lambda: "")
    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"natural_language_goal": "采集订单"},
    )
    assert response.status_code == 409


def test_create_session_stops_when_durable_agent_binding_fails(monkeypatch) -> None:
    start_calls: list[dict] = []

    async def fake_create(_token_value, _payload):
        return {"success": True, "session": {"id": "s1", "status": "clarifying"}}

    async def fake_update(_token_value, _session_id, _patch):
        return {"success": False, "error": "database unavailable"}

    async def fake_start_session(**kwargs):
        start_calls.append(kwargs)

    monkeypatch.setattr(api, "browser_authoring_session_create", fake_create)
    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(api.gateway, "select_authoring_agent", lambda: "browser-agent-1")
    monkeypatch.setattr(api.gateway, "start_session", fake_start_session)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"natural_language_goal": "采集订单"},
    )

    assert response.status_code == 502
    assert start_calls == []


def test_get_message_and_cancel_use_persisted_session_tools(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_get(_token_value, session_id):
        return {"success": True, "session": {"id": session_id, "status": "exploring"}}

    async def fake_append(_token_value, session_id, event_type, actor, summary):
        calls.append(("append", (session_id, event_type, actor, summary)))
        return {"success": True}

    async def fake_update(_token_value, session_id, patch, **options):
        calls.append(("update", (session_id, patch, options)))
        return {
            "success": True,
            "session": {
                "id": session_id,
                **patch,
                "instruction_revision": 2,
            },
        }

    async def fake_send(**kwargs):
        calls.append(("send", kwargs))

    async def fake_cancel(_token_value, session_id):
        calls.append(("cancel_tool", session_id))
        return {"success": True, "session": {"id": session_id, "status": "cancelled"}}

    async def fake_cancel_gateway(**kwargs):
        calls.append(("cancel_gateway", kwargs))
        return True

    monkeypatch.setattr(api, "browser_authoring_session_get", fake_get)
    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(api, "browser_authoring_event_append", fake_append)
    monkeypatch.setattr(api.gateway, "send_user_message", fake_send)
    monkeypatch.setattr(api, "browser_authoring_session_cancel", fake_cancel)
    monkeypatch.setattr(api.gateway, "cancel_session", fake_cancel_gateway)
    client = TestClient(server.app)
    headers = {"Authorization": f"Bearer {_token('super_admin')}"}

    assert client.get("/browser-template-authoring/sessions/s1", headers=headers).status_code == 200
    assert client.post(
        "/browser-template-authoring/sessions/s1/messages",
        headers=headers,
        json={"message": "继续采集下一页"},
    ).status_code == 200
    assert client.post(
        "/browser-template-authoring/sessions/s1/cancel",
        headers=headers,
    ).status_code == 200

    assert (
        "update",
        (
            "s1",
            {
                "status": "clarifying",
                "result_contract": {},
                "result_confirmed_at": None,
            },
            {
                "expected_statuses": api._CORRECTABLE_STATUSES,
                "increment_instruction_revision": True,
            },
        ),
    ) in calls
    assert (
        "append",
        (
            "s1", "admin_message", "admin",
            {"text": "继续采集下一页", "instruction_revision": 2},
        ),
    ) in calls
    assert (
        "send",
        {"session_id": "s1", "message": "继续采集下一页", "instruction_revision": 2},
    ) in calls
    assert ("cancel_tool", "s1") in calls
    assert ("cancel_gateway", {"session_id": "s1"}) in calls


def test_message_persists_redacted_credentials_but_sends_raw_ephemerally(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_update(_token, session_id, patch, **options):
        calls.append(("update", {
            "session_id": session_id,
            "patch": patch,
            "options": options,
        }))
        return {
            "success": True,
            "session": {"id": session_id, **patch, "instruction_revision": 2},
        }

    async def fake_append(_token, _session_id, _event_type, _actor, summary):
        calls.append(("append", summary))
        return {"success": True}

    async def fake_send(**kwargs):
        calls.append(("send", kwargs))

    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(api, "browser_authoring_event_append", fake_append)
    monkeypatch.setattr(api.gateway, "send_user_message", fake_send)
    message = "用户名alice，密码huntertwo"

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions/s1/messages",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"message": message},
    )

    assert response.status_code == 200
    assert calls[0] == (
        "update",
        {
            "session_id": "s1",
            "patch": {
                "status": "clarifying",
                "result_contract": {},
                "result_confirmed_at": None,
            },
            "options": {
                "expected_statuses": api._CORRECTABLE_STATUSES,
                "increment_instruction_revision": True,
            },
        },
    )
    assert calls[1] == (
        "append",
        {"text": "用户名[已脱敏]，密码[已脱敏]", "instruction_revision": 2},
    )
    assert calls[2] == (
        "send",
        {"session_id": "s1", "message": message, "instruction_revision": 2},
    )


def test_message_cannot_reopen_published_session(monkeypatch) -> None:
    append_calls: list[object] = []
    send_calls: list[object] = []

    async def fake_update(_token, session_id, _patch, **_options):
        return {
            "success": True,
            "session": {"id": session_id, "status": "published"},
        }

    async def fake_append(*args, **kwargs):
        append_calls.append((args, kwargs))
        return {"success": True}

    async def fake_send(**kwargs):
        send_calls.append(kwargs)

    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(api, "browser_authoring_event_append", fake_append)
    monkeypatch.setattr(api.gateway, "send_user_message", fake_send)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions/s1/messages",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"message": "继续修改"},
    )

    assert response.status_code == 409
    assert append_calls == []
    assert send_calls == []


def test_publish_cleans_browser_agent_state_after_success(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_publish(_token_value, session_id):
        calls.append(("publish", session_id))
        return {
            "success": True,
            "template": {"template_key": "orders", "version": 2},
        }

    async def fake_cancel_gateway(**kwargs):
        calls.append(("cancel_gateway", kwargs))
        return True

    monkeypatch.setattr(api, "browser_authoring_publish", fake_publish)
    monkeypatch.setattr(api.gateway, "cancel_session", fake_cancel_gateway)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions/s1/publish",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
    )

    assert response.status_code == 200
    assert response.json()["template"]["version"] == 2
    assert calls == [
        ("publish", "s1"),
        ("cancel_gateway", {"session_id": "s1"}),
    ]


def test_confirm_result_rejects_stale_candidate_state(monkeypatch) -> None:
    compile_calls: list[str] = []

    async def reject_confirm(*_args, **_kwargs):
        return {"success": False, "error": "模板制作会话状态已变化，请刷新后重试"}

    async def fake_compile(*_args, **_kwargs):
        compile_calls.append("compile")
        return {"success": True}

    monkeypatch.setattr(api, "browser_authoring_result_confirm", reject_confirm)
    monkeypatch.setattr(api, "browser_authoring_draft_compile", fake_compile)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions/s1/confirm-result",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"result_contract": {"output_mode": "file"}},
    )

    assert response.status_code == 409
    assert compile_calls == []


def test_confirm_result_restores_review_state_when_compile_fails(monkeypatch) -> None:
    updates: list[tuple[str, dict, dict]] = []

    async def fake_confirm(*_args, **_kwargs):
        return {"success": True, "session": {"id": "s1", "status": "compiling"}}

    async def fake_compile(*_args, **_kwargs):
        return {"success": False, "error": "replay_steps 与成功轨迹不一致"}

    async def fake_update(_token_value, session_id, patch, **kwargs):
        updates.append((session_id, patch, kwargs))
        return {"success": True, "session": {"id": session_id, **patch}}

    monkeypatch.setattr(api, "browser_authoring_result_confirm", fake_confirm)
    monkeypatch.setattr(api, "browser_authoring_draft_compile", fake_compile)
    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions/s1/confirm-result",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"result_contract": {"output_mode": "file"}},
    )

    assert response.status_code == 502
    assert updates == [
        (
            "s1",
            {
                "status": "result_review",
                "current_error": "Playbook 编译失败，请调整操作后重试",
            },
            {"expected_statuses": ["compiling"]},
        )
    ]


def test_cancel_reports_browser_agent_cleanup_failure_without_leaking_details(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_cancel(_token_value, _session_id):
        calls.append("cancel_tool")
        return {"success": True, "session": {"id": "s1", "status": "cancelled"}}

    async def fail_cancel_gateway(**_kwargs):
        calls.append("cancel_gateway")
        raise RuntimeError("credential=raw-secret cleanup stack")

    async def fake_append(*_args, **_kwargs):
        calls.append("append")
        return {"success": True}

    monkeypatch.setattr(api, "browser_authoring_session_cancel", fake_cancel)
    monkeypatch.setattr(api.gateway, "cancel_session", fail_cancel_gateway)
    monkeypatch.setattr(api, "browser_authoring_event_append", fake_append)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions/s1/cancel",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "会话已取消，但 browser-agent 清理失败，请重试"
    assert "raw-secret" not in response.text
    assert calls == ["cancel_tool", "cancel_gateway"]


def test_start_replay_empty_body_uses_current_session_profile_and_draft_revision(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_get(_token_value, session_id):
        return {
            "success": True,
            "session": {
                "id": session_id,
                "browser_profile_reference": "profile-current",
            },
        }

    async def fake_draft_get(_token_value, _session_id):
        return {
            "success": True,
            "draft": {"revision": 7, "playbook_body": {"playbook_id": "orders"}},
        }

    async def fake_replay(**kwargs):
        calls.append(("replay", kwargs))

    async def fake_update(_token_value, _session_id, patch, **kwargs):
        calls.append(("update", {"patch": patch, **kwargs}))
        return {"success": True}

    monkeypatch.setattr(api, "browser_authoring_session_get", fake_get)
    monkeypatch.setattr(api, "browser_authoring_draft_get", fake_draft_get)
    monkeypatch.setattr(api.gateway, "replay_session", fake_replay)
    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions/s1/start-replay",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"browser_profile_reference": "profile-must-be-ignored"},
    )

    assert response.status_code == 200
    payload = calls[1][1]["payload"]
    assert payload["browser_profile_reference"] == "profile-current"
    assert payload["draft_revision"] == 7
    assert payload["validation_type"] == "replay"
    assert calls[0] == (
        "update",
        {
            "patch": {"status": "validating"},
            "expected_statuses": ["draft_ready", "ready_to_publish"],
            "expected_draft_revision": 7,
        },
    )
    assert calls[1][0] == "replay"


def test_start_replay_falls_back_to_session_id_and_sampling_route_remains_compatible(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_get(_token_value, session_id):
        return {"success": True, "session": {"id": session_id, "browser_profile_reference": ""}}

    async def fake_draft_get(_token_value, _session_id):
        return {
            "success": True,
            "draft": {"revision": 3, "playbook_body": {"playbook_id": "orders"}},
        }

    async def fake_replay(**kwargs):
        calls.append(("replay", kwargs["payload"]))

    async def fake_sample(**kwargs):
        calls.append(("sample", kwargs["payload"]))

    async def fake_update(_token_value, _session_id, patch, **kwargs):
        calls.append(("update", {"patch": patch, **kwargs}))
        return {"success": True}

    monkeypatch.setattr(api, "browser_authoring_session_get", fake_get)
    monkeypatch.setattr(api, "browser_authoring_draft_get", fake_draft_get)
    monkeypatch.setattr(api.gateway, "replay_session", fake_replay)
    monkeypatch.setattr(api.gateway, "sample_verify_session", fake_sample)
    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)
    client = TestClient(server.app)
    headers = {"Authorization": f"Bearer {_token('super_admin')}"}

    replay_response = client.post(
        "/browser-template-authoring/sessions/s1/start-replay",
        headers=headers,
        json={},
    )
    assert replay_response.status_code == 200
    assert calls[1][0] == "replay"
    assert calls[1][1]["browser_profile_reference"] == "s1"

    sample_response = client.post(
        "/browser-template-authoring/sessions/s1/start-sampling",
        headers=headers,
        json={"browser_profile_reference": "profile-sample", "biz_date": "2026-07-17"},
    )
    assert sample_response.status_code == 200
    assert calls[3][0] == "sample"
    assert calls[3][1]["browser_profile_reference"] == "profile-sample"


@pytest.mark.parametrize("sample_profile", ["", "profile-current"])
def test_start_sampling_rejects_empty_or_replay_profile(monkeypatch, sample_profile) -> None:
    async def fake_get(_token_value, session_id):
        return {
            "success": True,
            "session": {"id": session_id, "browser_profile_reference": "profile-current"},
        }

    async def fake_draft_get(_token_value, _session_id):
        return {
            "success": True,
            "draft": {"revision": 1, "playbook_body": {"playbook_id": "orders"}},
        }

    monkeypatch.setattr(api, "browser_authoring_session_get", fake_get)
    monkeypatch.setattr(api, "browser_authoring_draft_get", fake_draft_get)

    response = TestClient(server.app).post(
        "/browser-template-authoring/sessions/s1/start-sampling",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"browser_profile_reference": sample_profile},
    )

    assert response.status_code == 400


@pytest.mark.asyncio
async def test_start_validation_rolls_back_status_when_gateway_send_fails(monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_get(_token_value, session_id):
        return {
            "success": True,
            "session": {"id": session_id, "browser_profile_reference": "profile-current"},
        }

    async def fake_draft_get(_token_value, _session_id):
        return {
            "success": True,
            "draft": {"revision": 5, "playbook_body": {"playbook_id": "orders"}},
        }

    async def fake_update(_token_value, _session_id, patch, **kwargs):
        calls.append(("update", {"patch": patch, **kwargs}))
        return {"success": True}

    async def fail_replay(**_kwargs):
        calls.append(("replay", {}))
        raise RuntimeError("agent offline")

    monkeypatch.setattr(api, "browser_authoring_session_get", fake_get)
    monkeypatch.setattr(api, "browser_authoring_draft_get", fake_draft_get)
    monkeypatch.setattr(api, "browser_authoring_session_update", fake_update)
    monkeypatch.setattr(api.gateway, "replay_session", fail_replay)

    with pytest.raises(RuntimeError, match="agent offline"):
        await api._start_validation(
            "s1",
            api.ValidationBody(),
            f"Bearer {_token('super_admin')}",
            "replay",
        )

    assert calls == [
        (
            "update",
            {
                "patch": {"status": "validating"},
                "expected_statuses": ["draft_ready", "ready_to_publish"],
                "expected_draft_revision": 5,
            },
        ),
        ("replay", {}),
        (
            "update",
            {
                "patch": {"status": "draft_ready"},
                "expected_statuses": ["validating"],
                "expected_draft_revision": 5,
            },
        ),
    ]
