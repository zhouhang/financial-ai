from __future__ import annotations

import pytest

from tools import data_sources


TEMPLATE = {
    "template_key": "pdd.order",
    "version": 1,
    "platform_code": "pinduoduo",
    "business_type": "sold_orders",
    "display_name": "拼多多订单",
    "task_name_suffix": "拼多多订单",
    "description": "按业务日期采集拼多多订单",
    "playbook_body": {
        "schema_version": "1.0",
        "playbook_id": "system-template-pdd.order",
        "title": "拼多多订单",
        "target": {
            "platform": "pinduoduo",
            "business_object": "sold_orders",
            "timezone": "Asia/Shanghai",
        },
        "params_schema": {
            "required": ["biz_date"],
            "properties": {
                "biz_date": {"type": "date", "format": "YYYY-MM-DD"},
                "shop_name": {"type": "string"},
            },
        },
        "steps": [{"id": "open", "action": "navigate", "url": "https://example.test"}],
        "output": {
            "record_type": "browser_collection_records",
            "item_key_fields": ["id"],
            "columns": [
                {"name": "id", "type": "string"},
                {"name": "biz_date", "type": "date"},
                {"name": "amount", "type": "decimal"},
            ],
        },
        "quality_gate": {
            "date_field": "biz_date",
            "amount_field": "amount",
            "summary_step_id": "",
        },
        "accounting_policy": {
            "date_basis": "订单日期",
            "amount_sign": "source_signed",
            "included_business_types": ["订单"],
        },
        "failure_mapping": {
            "selector_missing": "PAGE_CHANGED",
            "auth_redirect": "AUTH_EXPIRED",
            "risk_verification": "RISK_VERIFICATION",
            "quality_mismatch": "DATA_MISMATCH",
        },
    },
    "credential_schema": {"fields": [{"key": "username"}, {"key": "password"}]},
    "recommended_policy": {
        "mode": "browser_playbook",
        "date_param": "biz_date",
        "lookback_days": 15,
        "force_recollect": True,
        "schedule_policy": {
            "enabled": True,
            "schedule_type": "daily",
            "schedule_expr": "11:00",
            "ready_after": "11:00",
            "window_minutes": 120,
            "retry_until": "19:00",
            "priority": 50,
        },
    },
    "status": "published",
}


def _user(_token: str):
    return {"company_id": "company-1", "user_id": "user-1"}


@pytest.mark.asyncio
async def test_template_list_hides_playbook_body(monkeypatch) -> None:
    monkeypatch.setattr(data_sources, "_require_authenticated_user", _user)
    monkeypatch.setattr(
        data_sources.browser_template_repo,
        "list_published_templates",
        lambda: [TEMPLATE],
    )

    result = await data_sources._handle_data_source_list_browser_collection_templates(
        {"auth_token": "token"}
    )

    assert result["templates"][0]["platform_name"] == "拼多多"
    assert "playbook_body" not in result["templates"][0]


@pytest.mark.asyncio
async def test_configuration_hides_playbook_body(monkeypatch) -> None:
    monkeypatch.setattr(data_sources, "_require_authenticated_user", _user)
    monkeypatch.setattr(
        data_sources.browser_template_repo,
        "get_template_version",
        lambda **_kwargs: TEMPLATE,
    )

    result = await data_sources._handle_data_source_get_browser_collection_template_configuration(
        {"auth_token": "token", "template_key": "pdd.order", "version": 1}
    )

    assert result["recommended_policy"]["lookback_days"] == 15
    assert "playbook_body" not in result["template"]
    assert "playbook_body" not in result["configuration"]


@pytest.mark.asyncio
async def test_public_registration_rejects_playbook_body(monkeypatch) -> None:
    monkeypatch.setattr(data_sources, "_require_user", _user)

    result = await data_sources._handle_data_source_register_browser_collection(
        {"auth_token": "token", "playbook_body": {"steps": []}}
    )

    assert result == {"success": False, "error": "公开注册接口不接受 playbook_body"}


@pytest.mark.asyncio
async def test_public_registration_uses_published_template(monkeypatch) -> None:
    captured: dict = {}
    monkeypatch.setattr(data_sources, "_require_user", _user)
    monkeypatch.setattr(
        data_sources.browser_template_repo,
        "get_template_version",
        lambda **_kwargs: TEMPLATE,
    )

    def fake_create(command):
        captured.update(command)
        return {
            "success": True,
            "source_id": "source-1",
            "source": {"id": "source-1", "code": "source-code", "name": command["title"]},
            "dataset": {"id": "dataset-1", "dataset_code": "source-code"},
            "playbook": {"id": "playbook-row"},
            "binding": {"id": "binding-row"},
            "verification_sync_job_id": "job-1",
            "verification_biz_date": "2026-07-12",
        }

    monkeypatch.setattr(
        data_sources.browser_template_repo,
        "create_template_task_atomic",
        fake_create,
    )
    monkeypatch.setattr(data_sources, "_build_data_source_view", lambda row, **_kwargs: row)
    monkeypatch.setattr(data_sources, "_build_dataset_view", lambda row: row)

    result = await data_sources._handle_data_source_register_browser_collection(
        {
            "auth_token": "token",
            "shop_name": "万游",
            "template_key": "pdd.order",
            "template_version": 1,
            "credentials": {"username": "u", "password": "p"},
            "policy": {},
            "handoff": {
                "channel_config_id": "channel-1",
                "owner": {"identifier": "owner-1", "display_name": "张三"},
            },
            "idempotency_key": "create-1",
        }
    )

    assert result["success"] is True
    assert captured["title"] == "万游拼多多订单"
    assert captured["created_by"] == "user-1"
    assert captured["playbook_snapshot"]["playbook_id"] == "system-template-pdd.order"
    assert "credential_password" not in captured["template_snapshot"]
