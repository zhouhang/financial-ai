from __future__ import annotations

import pytest

from graphs.recon.auto_scheme_run import nodes


@pytest.mark.asyncio
async def test_load_run_plan_node_accepts_scheme_code_without_plan(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    async def fake_call_mcp_tool(tool_name: str, payload: dict) -> dict:
        calls.append((tool_name, payload))
        assert tool_name == "execution_scheme_get"
        assert payload == {"auth_token": "token", "scheme_code": "scheme_bokuan_pdd"}
        return {
            "success": True,
            "scheme": {
                "scheme_code": "scheme_bokuan_pdd",
                "scheme_name": "博宽拼多多订单账单对账",
            },
        }

    monkeypatch.setattr(nodes, "call_mcp_tool", fake_call_mcp_tool)

    result = await nodes.load_run_plan_node(
        {"auth_token": "token", "recon_ctx": {"scheme_code": "scheme_bokuan_pdd"}}
    )

    ctx = result["recon_ctx"]
    assert calls == [
        ("execution_scheme_get", {"auth_token": "token", "scheme_code": "scheme_bokuan_pdd"})
    ]
    assert "failed_reason" not in ctx
    assert ctx["scheme"]["scheme_code"] == "scheme_bokuan_pdd"
    assert ctx["run_plan"] == {
        "plan_code": "",
        "plan_name": "博宽拼多多订单账单对账",
        "scheme_code": "scheme_bokuan_pdd",
        "schedule_type": "manual_trigger",
        "schedule_expr": "",
        "biz_date_offset": "same_day",
        "is_enabled": True,
        "input_bindings_json": [],
        "channel_config_id": "",
        "owner_mapping_json": {},
    }


def test_validate_run_plan_node_ignores_disabled_state_for_scheme_only_plan() -> None:
    result = nodes.validate_run_plan_node(
        {
            "recon_ctx": {
                "run_plan": {
                    "plan_code": "",
                    "scheme_code": "scheme_bokuan_pdd",
                    "is_enabled": False,
                }
            }
        }
    )

    assert "failed_reason" not in result["recon_ctx"]


def test_build_auto_run_context_node_preserves_enterprise_ai_trigger_type() -> None:
    result = nodes.build_auto_run_context_node(
        {
            "recon_ctx": {
                "scheme_code": "scheme_bokuan_pdd",
                "biz_date": "2026-06-10",
                "run_plan": {
                    "plan_code": "",
                    "plan_name": "博宽拼多多订单账单对账",
                    "scheme_code": "scheme_bokuan_pdd",
                },
                "run_context": {
                    "trigger_type": "enterprise_ai",
                    "skip_collection": True,
                    "collection_policy": "skip",
                },
            }
        }
    )

    ctx = result["recon_ctx"]
    assert ctx["run_context"]["trigger_type"] == "enterprise_ai"
    assert ctx["run_context"]["run_plan_code"] == ""


@pytest.mark.asyncio
async def test_persist_execution_run_uses_enterprise_ai_trigger_type(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    async def fake_call_mcp_tool(tool_name: str, payload: dict) -> dict:
        calls.append((tool_name, payload))
        return {
            "success": True,
            "run": {
                "id": "run-1",
                "trigger_type": payload["trigger_type"],
                "plan_code": payload["plan_code"],
            },
        }

    monkeypatch.setattr(nodes, "call_mcp_tool", fake_call_mcp_tool)

    run = await nodes._persist_execution_run(
        auth_token="token",
        ctx={
            "scheme_code": "scheme_bokuan_pdd",
            "run_plan_code": "",
            "scheme_type": "recon",
            "run_context": {
                "trigger_type": "enterprise_ai",
                "skip_collection": True,
                "collection_policy": "skip",
            },
        },
        execution_status="success",
    )

    assert run["trigger_type"] == "enterprise_ai"
    assert calls[0][0] == "execution_run_create"
    assert calls[0][1]["trigger_type"] == "enterprise_ai"
    assert calls[0][1]["plan_code"] == ""


def test_validate_dataset_completeness_skip_collection_message_avoids_collection_promise() -> None:
    result = nodes.validate_dataset_completeness_node(
        {
            "recon_ctx": {
                "biz_date": "2026-06-10",
                "run_context": {
                    "trigger_type": "enterprise_ai",
                    "skip_collection": True,
                    "collection_policy": "skip",
                },
                "missing_bindings": [
                    {
                        "display_name": "订单明细",
                        "dataset_id": "orders",
                        "error": "暂无采集记录，请先采集数据",
                    }
                ],
            }
        }
    )

    failed_reason = result["recon_ctx"]["failed_reason"]
    assert "采集" not in failed_reason
    assert "自动" not in failed_reason
    assert "补齐" in failed_reason
