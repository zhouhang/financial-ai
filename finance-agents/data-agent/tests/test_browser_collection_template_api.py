from __future__ import annotations

import sys
from pathlib import Path

import jwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

DATA_AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(DATA_AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(DATA_AGENT_ROOT))

from graphs.data_source import api
from graphs.data_source import browser_handoff_candidates
from services.notifications.models import (
    NotificationChannelConfig,
    NotificationUser,
    UserResolveResult,
)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


def _auth_headers() -> dict[str, str]:
    token = jwt.encode(
        {
            "sub": "user-001",
            "username": "admin",
            "company_id": "company-001",
        },
        api.JWT_SECRET,
        algorithm=api.JWT_ALGORITHM,
    )
    return {"Authorization": f"Bearer {token}"}


def _super_admin_headers() -> dict[str, str]:
    token = jwt.encode(
        {"sub": "platform-admin", "username": "super_admin", "role": "super_admin", "company_id": None},
        api.JWT_SECRET,
        algorithm=api.JWT_ALGORITHM,
    )
    return {"Authorization": f"Bearer {token}"}


def test_template_list_is_safe(monkeypatch) -> None:
    async def fake_list(auth_token: str):
        assert auth_token
        return {
            "success": True,
            "templates": [
                {
                    "template_key": "pdd.order",
                    "version": 1,
                    "platform_code": "pdd",
                    "display_name": "拼多多订单",
                    "playbook_body": {"steps": ["must-not-leak"]},
                }
            ],
        }

    monkeypatch.setattr(api, "data_source_list_browser_collection_templates", fake_list)

    response = _client().get(
        "/data-sources/browser-collection/templates",
        headers=_auth_headers(),
    )

    assert response.status_code == 200
    assert response.json()["templates"][0]["template_key"] == "pdd.order"
    assert "playbook_body" not in response.json()["templates"][0]


def test_super_admin_without_company_can_list_templates(monkeypatch) -> None:
    async def fake_list(auth_token: str):
        assert auth_token
        return {"success": True, "templates": []}

    monkeypatch.setattr(api, "data_source_list_browser_collection_templates", fake_list)
    response = _client().get(
        "/data-sources/browser-collection/templates",
        headers=_super_admin_headers(),
    )

    assert response.status_code == 200
    assert response.json()["templates"] == []


def test_template_configuration_dispatches_version(monkeypatch) -> None:
    calls: list[dict] = []

    async def fake_get(auth_token: str, *, template_key: str, version: int):
        calls.append(
            {
                "auth_token": auth_token,
                "template_key": template_key,
                "version": version,
            }
        )
        return {
            "success": True,
            "template": {
                "template_key": template_key,
                "version": version,
                "display_name": "拼多多订单",
                "credential_schema": {"fields": ["username", "password"]},
                "recommended_policy": {"lookback_days": 15},
                "playbook_body": {"steps": ["must-not-leak"]},
            },
        }

    monkeypatch.setattr(
        api,
        "data_source_get_browser_collection_template_configuration",
        fake_get,
    )

    response = _client().get(
        "/data-sources/browser-collection/templates/pdd.order/configuration?version=2",
        headers=_auth_headers(),
    )

    assert response.status_code == 200
    assert calls[0]["template_key"] == "pdd.order"
    assert calls[0]["version"] == 2
    assert "playbook_body" not in response.json()["template"]


def test_candidate_search_rejects_cross_company_channel(monkeypatch) -> None:
    monkeypatch.setattr(
        api.browser_handoff_candidates,
        "load_enabled_company_channel",
        lambda **kwargs: None,
    )

    response = _client().post(
        "/data-sources/browser-collection/handoff-candidates/search",
        headers=_auth_headers(),
        json={"channel_config_id": "other", "query": "张三"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "所选协作通道不存在或不可用"


def test_candidate_search_uses_current_company(monkeypatch) -> None:
    calls: list[dict] = []

    def fake_search(**kwargs):
        calls.append(kwargs)
        return {
            "success": True,
            "organization": "万游科技",
            "candidates": [
                {
                    "identifier": "user-001",
                    "display_name": "张三",
                    "organization": "万游科技",
                    "departments": ["财务部"],
                }
            ],
            "message": "ok",
        }

    monkeypatch.setattr(api.browser_handoff_candidates, "search_candidates", fake_search)

    response = _client().post(
        "/data-sources/browser-collection/handoff-candidates/search",
        headers=_auth_headers(),
        json={"channel_config_id": "channel-001", "query": "张三"},
    )

    assert response.status_code == 200
    assert calls == [
        {
            "company_id": "company-001",
            "channel_config_id": "channel-001",
            "query": "张三",
            "mobile": "",
        }
    ]
    assert response.json()["candidates"][0]["identifier"] == "user-001"


class _FakeAdapter:
    def __init__(self, result: UserResolveResult):
        self.result = result
        self.calls: list[dict[str, str]] = []

    def resolve_user(self, *, user_id: str = "", mobile: str = "", keyword: str = ""):
        self.calls.append({"user_id": user_id, "mobile": mobile, "keyword": keyword})
        return self.result


def _channel(*, company_id: str = "company-001", is_enabled: bool = True):
    return NotificationChannelConfig(
        id="channel-001",
        company_id=company_id,
        provider="dingtalk_dws",
        channel_code="default",
        name="万游钉钉",
        is_enabled=is_enabled,
    )


def test_load_enabled_company_channel_rejects_wrong_company(monkeypatch) -> None:
    monkeypatch.setattr(
        browser_handoff_candidates,
        "load_company_channel_config_by_id",
        lambda **kwargs: _channel(company_id="company-002"),
    )

    result = browser_handoff_candidates.load_enabled_company_channel(
        company_id="company-001",
        channel_config_id="channel-001",
    )

    assert result is None


def test_resolve_stable_owner_uses_user_id_and_canonical_directory_data(monkeypatch) -> None:
    resolved_user = NotificationUser(
        user_id="user-001",
        display_name="张三（通讯录）",
        organization="万游科技",
        departments=["财务部"],
    )
    adapter = _FakeAdapter(
        UserResolveResult(
            success=True,
            provider="dingtalk_dws",
            users=[resolved_user],
            resolved_user=resolved_user,
        )
    )
    monkeypatch.setattr(
        browser_handoff_candidates,
        "load_enabled_company_channel",
        lambda **kwargs: _channel(),
    )
    monkeypatch.setattr(
        browser_handoff_candidates,
        "get_notification_adapter",
        lambda **kwargs: adapter,
    )

    owner = browser_handoff_candidates.resolve_stable_owner(
        company_id="company-001",
        channel_config_id="channel-001",
        owner={"identifier": "user-001", "display_name": "旧名称"},
    )

    assert adapter.calls == [{"user_id": "user-001", "mobile": "", "keyword": ""}]
    assert owner == {
        "identifier": "user-001",
        "display_name": "张三（通讯录）",
        "provider": "dingtalk_dws",
        "organization": "万游科技",
        "departments": ["财务部"],
    }
