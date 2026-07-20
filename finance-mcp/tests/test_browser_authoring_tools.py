from __future__ import annotations

import pytest

from browser_playbook.models import PlaybookBody
from tools import browser_authoring


UNSAFE_PERSISTENCE_ERROR = "内容包含禁止持久化的凭证信息"


def _super_admin_token(monkeypatch) -> str:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "admin-1", "role": "super_admin", "company_id": None},
    )
    return "token"


def assert_no_none(value):
    if isinstance(value, dict):
        for item in value.values():
            assert item is not None
            assert_no_none(item)
    elif isinstance(value, list):
        for item in value:
            assert item is not None
            assert_no_none(item)


@pytest.mark.asyncio
async def test_create_session_requires_super_admin(monkeypatch) -> None:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "u1", "role": "admin"},
    )
    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_create",
        {"auth_token": "token", "natural_language_goal": "采集订单"},
    )
    assert result == {"success": False, "error": "仅平台管理员可以制作系统模板"}


@pytest.mark.asyncio
async def test_create_session_returns_safe_session(monkeypatch) -> None:
    token = _super_admin_token(monkeypatch)
    monkeypatch.setattr(
        browser_authoring.repository,
        "create_session",
        lambda command: {"id": "s1", "status": "clarifying", **command},
    )
    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_create",
        {"auth_token": token, "natural_language_goal": "采集订单"},
    )
    assert result["success"] is True
    assert result["session"]["id"] == "s1"
    assert result["session"]["created_by"] == "admin-1"


@pytest.mark.asyncio
async def test_cancel_preserves_published_terminal_session(monkeypatch) -> None:
    token = _super_admin_token(monkeypatch)
    monkeypatch.setattr(
        browser_authoring.repository,
        "cancel_session",
        lambda session_id: {"id": session_id, "status": "published"},
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_cancel",
        {"auth_token": token, "session_id": "s1"},
    )

    assert result == {
        "success": True,
        "session": {"id": "s1", "status": "published"},
    }


@pytest.mark.asyncio
async def test_update_accepts_system_actor_and_only_allowlisted_patch(monkeypatch) -> None:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "browser-agent-1", "role": "system"},
    )
    monkeypatch.setattr(
        browser_authoring.repository,
        "update_session",
        lambda session_id, patch: {"id": session_id, **patch},
    )
    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_update",
        {
            "auth_token": "system-token",
            "session_id": "s1",
            "patch": {"status": "exploring", "browser_agent_id": "browser-agent-1"},
        },
    )
    assert result["success"] is True
    assert result["session"]["status"] == "exploring"

    rejected = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_update",
        {
            "auth_token": "system-token",
            "session_id": "s1",
            "patch": {"natural_language_goal": "replace"},
        },
    )
    assert rejected == {"success": False, "error": "不允许更新字段: natural_language_goal"}


@pytest.mark.asyncio
async def test_update_supports_status_and_draft_revision_cas(monkeypatch) -> None:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "browser-agent-1", "role": "system"},
    )
    captured = {}

    def transition_session(session_id, patch, **kwargs):
        captured.update({"session_id": session_id, "patch": patch, **kwargs})
        return {"id": session_id, **patch}

    monkeypatch.setattr(
        browser_authoring.repository,
        "transition_session",
        transition_session,
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_update",
        {
            "auth_token": "system-token",
            "session_id": "s1",
            "patch": {"status": "validating"},
            "expected_statuses": ["draft_ready", "ready_to_publish"],
            "expected_draft_revision": 7,
        },
    )

    assert result["success"] is True
    assert captured == {
        "session_id": "s1",
        "patch": {"status": "validating"},
        "expected_statuses": ["draft_ready", "ready_to_publish"],
        "expected_draft_revision": 7,
    }


@pytest.mark.asyncio
async def test_update_supports_instruction_revision_increment_cas(monkeypatch) -> None:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "browser-agent-1", "role": "system"},
    )
    captured = {}

    def transition_session(session_id, patch, **kwargs):
        captured.update({"session_id": session_id, "patch": patch, **kwargs})
        return {
            "id": session_id,
            "instruction_revision": 8,
            **patch,
        }

    monkeypatch.setattr(
        browser_authoring.repository,
        "transition_session",
        transition_session,
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_update",
        {
            "auth_token": "system-token",
            "session_id": "s1",
            "patch": {"status": "clarifying"},
            "expected_statuses": ["exploring", "result_review"],
            "expected_instruction_revision": 7,
            "increment_instruction_revision": True,
        },
    )

    assert result["success"] is True
    assert captured == {
        "session_id": "s1",
        "patch": {"status": "clarifying"},
        "expected_statuses": ["exploring", "result_review"],
        "expected_instruction_revision": 7,
        "increment_instruction_revision": True,
    }


@pytest.mark.asyncio
async def test_result_candidate_record_uses_atomic_repository_boundary(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "browser-agent-1", "role": "system"},
    )
    captured = {}

    def accept_result_candidate(**kwargs):
        captured.update(kwargs)
        return {"accepted": False, "duplicate": False, "session": {"id": "s1"}}

    monkeypatch.setattr(
        browser_authoring.repository,
        "accept_result_candidate",
        accept_result_candidate,
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_result_candidate_record",
        {
            "auth_token": "system-token",
            "session_id": "s1",
            "browser_agent_id": "browser-agent-1",
            "instruction_revision": 3,
            "delivery_id": "delivery-1",
            "summary": {"result_contract": {"output_mode": "file"}},
        },
    )

    assert result["success"] is True
    assert result["accepted"] is False
    assert captured == {
        "session_id": "s1",
        "browser_agent_id": "browser-agent-1",
        "instruction_revision": 3,
        "delivery_id": "delivery-1",
        "summary": {"result_contract": {"output_mode": "file"}},
    }


@pytest.mark.asyncio
async def test_recoverable_list_is_scoped_to_system_agent(monkeypatch) -> None:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "browser-agent-1", "role": "system"},
    )
    monkeypatch.setattr(
        browser_authoring.repository,
        "list_recoverable_sessions",
        lambda agent_id: [{"id": "s1", "browser_agent_id": agent_id}],
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_recoverable_list",
        {"auth_token": "system-token", "browser_agent_id": "browser-agent-1"},
    )

    assert result == {
        "success": True,
        "sessions": [{"id": "s1", "browser_agent_id": "browser-agent-1"}],
    }


@pytest.mark.asyncio
async def test_recoverable_list_rejects_mismatched_system_agent(monkeypatch) -> None:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "browser-agent:agent-1", "role": "system"},
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_recoverable_list",
        {"auth_token": "system-token", "browser_agent_id": "agent-2"},
    )

    assert result == {
        "success": False,
        "error": "system token 与 browser-agent 身份不匹配",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("forbidden_key", ["login_password", "passwd", "secret"])
async def test_event_append_rejects_normalized_nested_secret_keys(
    monkeypatch, forbidden_key: str
) -> None:
    _super_admin_token(monkeypatch)
    appended = []
    secret_value = "credential-value-do-not-echo"
    monkeypatch.setattr(
        browser_authoring.repository,
        "append_event",
        lambda **kwargs: appended.append(kwargs),
    )
    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_event_append",
        {
            "auth_token": "token",
            "session_id": "s1",
            "event_type": "tool_finished",
            "actor": "browser_agent",
            "summary": {"result": [{"nested": {forbidden_key: secret_value}}]},
        },
    )
    assert result == {
        "success": False,
        "error": UNSAFE_PERSISTENCE_ERROR,
    }
    assert secret_value not in str(result)
    assert appended == []


@pytest.mark.asyncio
async def test_event_append_rejects_credentials_embedded_in_text(monkeypatch) -> None:
    _super_admin_token(monkeypatch)
    appended = []
    monkeypatch.setattr(
        browser_authoring.repository,
        "append_event",
        lambda **kwargs: appended.append(kwargs),
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_event_append",
        {
            "auth_token": "token",
            "session_id": "s1",
            "event_type": "admin_message",
            "actor": "admin",
            "summary": {"text": "用户名alice，密码huntertwo"},
        },
    )

    assert result == {"success": False, "error": UNSAFE_PERSISTENCE_ERROR}
    assert appended == []


@pytest.mark.asyncio
async def test_result_confirm_rejects_literal_value_for_sensitive_selector(monkeypatch) -> None:
    _super_admin_token(monkeypatch)
    persisted = []
    secret_value = "literal-password-do-not-echo"
    monkeypatch.setattr(
        browser_authoring.repository,
        "update_session",
        lambda *args, **kwargs: persisted.append((args, kwargs)),
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_result_confirm",
        {
            "auth_token": "token",
            "session_id": "s1",
            "result_contract": {
                "title": "订单采集",
                "replay_steps": [
                    {
                        "action": "fill",
                        "selector": 'input[name="password"]',
                        "value": secret_value,
                    }
                ],
            },
        },
    )

    assert result == {"success": False, "error": UNSAFE_PERSISTENCE_ERROR}
    assert secret_value not in str(result)
    assert persisted == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "login_fields",
    [
        {
            "username_value": "literal-user-do-not-echo",
            "password_value_from": "params.login_password",
        },
        {
            "username_value_from": "params.username",
            "password_value_from": "params.login_password",
        },
    ],
    ids=["literal-username", "wrong-username-reference"],
)
async def test_result_confirm_enforces_parameterized_login(
    monkeypatch, login_fields: dict
) -> None:
    _super_admin_token(monkeypatch)
    persisted = []
    monkeypatch.setattr(
        browser_authoring.repository,
        "update_session",
        lambda *args, **kwargs: persisted.append((args, kwargs)),
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_result_confirm",
        {
            "auth_token": "token",
            "session_id": "s1",
            "result_contract": {
                "title": "订单采集",
                "replay_steps": [
                    {
                        "action": "login_if_needed",
                        "username_selector": 'input[name="email"]',
                        "password_selector": 'input[name="password"]',
                        "submit_selector": "#login",
                        **login_fields,
                    }
                ],
            },
        },
    )

    assert result == {"success": False, "error": UNSAFE_PERSISTENCE_ERROR}
    assert "literal-user-do-not-echo" not in str(result)
    assert persisted == []


@pytest.mark.asyncio
async def test_result_confirm_allows_ordinary_search_fill_literal(monkeypatch) -> None:
    _super_admin_token(monkeypatch)
    captured = {}

    def transition_session(session_id, patch, **kwargs):
        captured.update(patch)
        captured["expected_statuses"] = kwargs["expected_statuses"]
        return {"id": session_id, **patch}

    monkeypatch.setattr(
        browser_authoring.repository,
        "transition_session",
        transition_session,
    )
    contract = {
        "title": "订单采集",
        "replay_steps": [
            {
                "action": "fill",
                "selector": 'input[aria-label="搜索"]',
                "value": "电子发票",
            }
        ],
    }

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_result_confirm",
        {"auth_token": "token", "session_id": "s1", "result_contract": contract},
    )

    assert result["success"] is True
    assert captured["result_contract"] == contract
    assert captured["expected_statuses"] == ["result_review"]


@pytest.mark.asyncio
async def test_draft_compile_rejects_legacy_contract_secret_before_save(monkeypatch) -> None:
    _super_admin_token(monkeypatch)
    saved = []
    secret_value = "legacy-passwd-do-not-echo"
    monkeypatch.setattr(
        browser_authoring.repository,
        "get_session",
        lambda session_id: {
            "id": session_id,
            "result_contract": {"metadata": {"passwd": secret_value}},
        },
    )
    monkeypatch.setattr(
        browser_authoring.repository,
        "list_traces",
        lambda _session_id: [],
    )
    monkeypatch.setattr(
        browser_authoring.repository,
        "save_draft",
        lambda **kwargs: saved.append(kwargs),
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_draft_compile",
        {"auth_token": "token", "session_id": "s1"},
    )

    assert result == {"success": False, "error": UNSAFE_PERSISTENCE_ERROR}
    assert secret_value not in str(result)
    assert saved == []


@pytest.mark.asyncio
async def test_draft_compile_saves_and_transitions_atomically(monkeypatch) -> None:
    _super_admin_token(monkeypatch)
    contract = {
        "output_mode": "file",
        "title": "下载附件",
        "replay_steps": [
            {"action": "navigate", "url": "https://mail.example"},
            {"action": "download", "selector": 'a:has-text("下载")'},
        ],
    }
    captured = {}
    monkeypatch.setattr(
        browser_authoring.repository,
        "get_session",
        lambda session_id: {
            "id": session_id,
            "status": "compiling",
            "natural_language_goal": "下载附件",
            "result_contract": contract,
        },
    )
    monkeypatch.setattr(
        browser_authoring.repository,
        "list_traces",
        lambda _session_id: [{
            "outcome": "success",
            "action": "download",
            "action_input": {"selector": 'a:has-text("下载")'},
        }],
    )

    def save_draft_and_transition(**kwargs):
        captured.update(kwargs)
        return {"id": "draft-1", "revision": 1}, {
            "id": kwargs["session_id"],
            "status": kwargs["next_status"],
        }

    monkeypatch.setattr(
        browser_authoring.repository,
        "save_draft_and_transition",
        save_draft_and_transition,
    )
    monkeypatch.setattr(
        browser_authoring.repository,
        "save_draft",
        lambda **_kwargs: pytest.fail("non-atomic draft save must not be used"),
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_draft_compile",
        {"auth_token": "token", "session_id": "s1"},
    )

    assert result["success"] is True
    assert captured["expected_status"] == "compiling"
    assert captured["next_status"] == "draft_ready"
    assert result["session"]["status"] == "draft_ready"


@pytest.mark.asyncio
async def test_get_session_returns_event_summaries(monkeypatch) -> None:
    _super_admin_token(monkeypatch)
    monkeypatch.setattr(
        browser_authoring.repository, "get_session", lambda session_id: {"id": session_id}
    )
    monkeypatch.setattr(
        browser_authoring.repository,
        "list_events",
        lambda session_id, after_sequence_no=0: [
            {"session_id": session_id, "sequence_no": after_sequence_no + 1}
        ],
    )
    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_get",
        {"auth_token": "token", "session_id": "s1", "after_sequence_no": 3},
    )
    assert result["success"] is True
    assert result["events"][0]["sequence_no"] == 4


@pytest.mark.asyncio
async def test_draft_save_omits_optional_none_fields(monkeypatch) -> None:
    token = _super_admin_token(monkeypatch)
    captured = {}
    playbook_body = PlaybookBody.model_validate({
        "playbook_id": "mail-invoice",
        "title": "下载电子发票",
        "target": {
            "platform": "mail",
            "business_object": "invoice",
            "timezone": "Asia/Shanghai",
        },
        "params_schema": {
            "required": ["biz_date"],
            "properties": {
                "biz_date": {"type": "date", "format": "YYYY-MM-DD"},
            },
        },
        "steps": [
            {"id": "step_001_navigate", "action": "navigate", "url": "https://mail.example"},
            {"id": "step_002_download", "action": "download", "selector": "#download"},
        ],
        "output": {
            "record_type": "browser_collection_records",
            "item_key_fields": ["file_name"],
            "columns": [
                {"name": "file_name", "type": "string"},
                {"name": "biz_date", "type": "date"},
                {"name": "file_size", "type": "decimal"},
            ],
        },
        "quality_gate": {"date_field": "biz_date", "amount_field": "file_size"},
        "accounting_policy": {
            "date_basis": "biz_date",
            "included_business_types": ["invoice"],
        },
        "failure_mapping": {},
    }).model_dump(mode="json")

    def save_draft(**kwargs):
        captured.update(kwargs)
        return {"id": "draft-1", **kwargs}

    monkeypatch.setattr(browser_authoring.repository, "save_draft", save_draft)
    monkeypatch.setattr(
        browser_authoring.repository,
        "update_session",
        lambda session_id, patch: {"id": session_id, **patch},
    )

    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_draft_save",
        {
            "auth_token": token,
            "session_id": "session-1",
            "playbook_body": playbook_body,
            "generation_summary": {},
        },
    )

    assert result["success"] is True
    assert_no_none(captured["playbook_body"])


def test_create_tools_lists_each_authoring_tool_once() -> None:
    names = [tool.name for tool in browser_authoring.create_tools()]
    assert set(names) == browser_authoring.AUTHORING_TOOL_NAMES
    assert len(names) == len(set(names)) == len(browser_authoring.AUTHORING_TOOL_NAMES)
