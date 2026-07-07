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
