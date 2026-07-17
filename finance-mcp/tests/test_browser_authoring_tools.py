from __future__ import annotations

import pytest

from browser_playbook.models import PlaybookBody
from tools import browser_authoring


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
async def test_event_append_rejects_nested_secret_keys(monkeypatch) -> None:
    _super_admin_token(monkeypatch)
    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_event_append",
        {
            "auth_token": "token",
            "session_id": "s1",
            "event_type": "tool_finished",
            "actor": "browser_agent",
            "summary": {"result": {"Authorization": "Bearer secret"}},
        },
    )
    assert result == {
        "success": False,
        "error": "事件摘要不能包含凭证、Cookie 或 token",
    }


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
