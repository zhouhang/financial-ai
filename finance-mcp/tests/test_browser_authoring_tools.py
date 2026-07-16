from __future__ import annotations

import pytest

from tools import browser_authoring


def _super_admin_token(monkeypatch) -> str:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "admin-1", "role": "super_admin", "company_id": None},
    )
    return "token"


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


def test_create_tools_lists_each_authoring_tool_once() -> None:
    names = [tool.name for tool in browser_authoring.create_tools()]
    assert set(names) == browser_authoring.AUTHORING_TOOL_NAMES
    assert len(names) == len(set(names)) == len(browser_authoring.AUTHORING_TOOL_NAMES)
