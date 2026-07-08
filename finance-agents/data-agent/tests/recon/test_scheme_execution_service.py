from __future__ import annotations

import pytest

from graphs.recon import scheme_execution_service as service


@pytest.mark.asyncio
async def test_list_scheme_manifest_does_not_require_run_plans(monkeypatch) -> None:
    async def fake_scheme_list(auth_token: str, include_disabled: bool = True) -> dict:
        assert auth_token == "token"
        assert include_disabled is True
        return {
            "success": True,
            "schemes": [
                {
                    "scheme_code": "scheme_bokuan_pdd",
                    "scheme_name": "博宽拼多多订单账单对账",
                    "scheme_meta_json": {
                        "aliases": ["博宽", "拼多多", "博宽拼多多"],
                        "description": "订单与账单资金核对",
                    },
                    "dataset_bindings": [
                        {
                            "binding_scope": "execution_scheme",
                            "binding_code": "scheme_bokuan_pdd",
                            "role_code": "left",
                            "display_name": "博宽拼多多订单",
                            "dataset_id": "order_ds",
                            "dataset_code": "bokuan_order",
                            "query": {"date_field": "biz_date"},
                        },
                        {
                            "binding_scope": "execution_scheme",
                            "binding_code": "scheme_bokuan_pdd",
                            "role_code": "right",
                            "display_name": "博宽拼多多账单",
                            "dataset_id": "bill_ds",
                            "dataset_code": "bokuan_bill",
                            "query": {"date_field": "biz_date"},
                        },
                    ],
                }
            ],
        }

    monkeypatch.setattr(service, "execution_scheme_list", fake_scheme_list)

    manifest = await service.list_scheme_manifest(auth_token="token")

    assert manifest["success"] is True
    assert manifest["schemes"][0]["scheme_code"] == "scheme_bokuan_pdd"
    assert manifest["schemes"][0]["aliases"] == ["博宽", "拼多多", "博宽拼多多"]
    assert {item["side"] for item in manifest["schemes"][0]["sources"]} == {"left", "right"}


@pytest.mark.asyncio
async def test_list_scheme_manifest_extracts_grouped_metadata_bindings(monkeypatch) -> None:
    async def fake_scheme_list(auth_token: str, include_disabled: bool = True) -> dict:
        assert auth_token == "token"
        assert include_disabled is True
        return {
            "success": True,
            "schemes": [
                {
                    "scheme_code": "scheme_grouped",
                    "scheme_name": "分组元数据方案",
                    "scheme_meta_json": {
                        "dataset_bindings": {
                            "left": [
                                {
                                    "display_name": "订单明细",
                                    "dataset_id": "order_ds",
                                    "dataset_code": "orders",
                                    "query": {"date_field": "biz_date"},
                                }
                            ],
                            "right": [
                                {
                                    "display_name": "资金账单",
                                    "dataset_id": "bill_ds",
                                    "dataset_code": "bills",
                                    "query": {"date_field": "settle_date"},
                                }
                            ],
                        }
                    },
                }
            ],
        }

    monkeypatch.setattr(service, "execution_scheme_list", fake_scheme_list)

    manifest = await service.list_scheme_manifest(auth_token="token")

    sources = manifest["schemes"][0]["sources"]
    assert [item["side"] for item in sources] == ["left", "right"]
    assert [item["dataset_id"] for item in sources] == ["order_ds", "bill_ds"]
    assert [item["date_field"] for item in sources] == ["biz_date", "settle_date"]


@pytest.mark.asyncio
async def test_list_scheme_manifest_uses_scheme_binding_store_when_local_bindings_empty(monkeypatch) -> None:
    async def fake_scheme_list(auth_token: str, include_disabled: bool = True) -> dict:
        assert auth_token == "token"
        assert include_disabled is True
        return {
            "success": True,
            "schemes": [
                {
                    "scheme_code": "scheme_store",
                    "scheme_name": "绑定仓库方案",
                    "scheme_meta_json": {"description": "无内嵌绑定"},
                }
            ],
        }

    calls: list[tuple[str, str]] = []

    async def fake_call_mcp_tool(tool_name: str, payload: dict) -> dict:
        assert tool_name == "execution_dataset_binding_list"
        calls.append((payload["binding_scope"], payload["binding_code"]))
        assert payload["auth_token"] == "token"
        assert payload["status"] == "active"
        return {
            "success": True,
            "bindings": [
                {
                    "binding_scope": "execution_scheme",
                    "binding_code": "scheme_store",
                    "role_code": "left",
                    "display_name": "仓库订单",
                    "dataset_id": "order_ds",
                    "dataset_code": "orders",
                    "query": {"date_field": "biz_date"},
                },
                {
                    "binding_scope": "execution_scheme",
                    "binding_code": "scheme_store",
                    "role_code": "right",
                    "display_name": "仓库账单",
                    "dataset_id": "bill_ds",
                    "dataset_code": "bills",
                    "query": {"date_field": "settle_date"},
                },
            ],
        }

    monkeypatch.setattr(service, "execution_scheme_list", fake_scheme_list)
    monkeypatch.setattr(service, "call_mcp_tool", fake_call_mcp_tool)

    manifest = await service.list_scheme_manifest(auth_token="token")

    sources = manifest["schemes"][0]["sources"]
    assert calls == [("execution_scheme", "scheme_store")]
    assert [item["side"] for item in sources] == ["left", "right"]
    assert [item["dataset_id"] for item in sources] == ["order_ds", "bill_ds"]


@pytest.mark.asyncio
async def test_binding_store_role_code_suffixes_normalize_to_sides(monkeypatch) -> None:
    async def fake_scheme_list(auth_token: str, include_disabled: bool = True) -> dict:
        return {
            "success": True,
            "schemes": [{"scheme_code": "scheme_store", "scheme_name": "绑定仓库方案"}],
        }

    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        return {
            "success": True,
            "scheme": {"scheme_code": "scheme_store", "scheme_name": "绑定仓库方案"},
        }

    async def fake_call_mcp_tool(tool_name: str, payload: dict) -> dict:
        assert tool_name == "execution_dataset_binding_list"
        return {
            "success": True,
            "bindings": [
                {
                    "role_code": "left_1",
                    "mapping_config": {"side": "left"},
                    "display_name": "订单",
                    "dataset_id": "order_ds",
                },
                {
                    "role_code": "right_1",
                    "mapping_config": {"side": "right"},
                    "display_name": "账单",
                    "dataset_id": "bill_ds",
                },
            ],
        }

    async def fake_available_dates(*, auth_token: str, binding: dict, date_range: dict) -> list[str]:
        return ["2026-06-10"]

    monkeypatch.setattr(service, "execution_scheme_list", fake_scheme_list)
    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "call_mcp_tool", fake_call_mcp_tool)
    monkeypatch.setattr(service, "_list_available_dates_for_binding", fake_available_dates)

    manifest = await service.list_scheme_manifest(auth_token="token")
    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_store",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
    )

    assert [item["side"] for item in manifest["schemes"][0]["sources"]] == ["left", "right"]
    assert [item["side"] for item in readiness["sides"]] == ["left", "right"]


@pytest.mark.asyncio
async def test_check_scheme_readiness_reports_missing_side_dates(monkeypatch) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        assert scheme_code == "scheme_bokuan_pdd"
        return {
            "success": True,
            "scheme": {
                "scheme_code": "scheme_bokuan_pdd",
                "scheme_name": "博宽拼多多订单账单对账",
                "dataset_bindings": [
                    {
                        "role_code": "left",
                        "display_name": "博宽拼多多订单",
                        "dataset_id": "order_ds",
                        "dataset_code": "bokuan_order",
                        "query": {"date_field": "biz_date"},
                    },
                    {
                        "role_code": "right",
                        "display_name": "博宽拼多多账单",
                        "dataset_id": "bill_ds",
                        "dataset_code": "bokuan_bill",
                        "query": {"date_field": "biz_date"},
                    },
                ],
            },
        }

    async def fake_available_dates(*, auth_token: str, binding: dict, date_range: dict) -> list[str]:
        assert auth_token == "token"
        assert date_range == {"start": "2026-06-10", "end_exclusive": "2026-06-12"}
        dataset_id = binding["dataset_id"]
        if dataset_id == "order_ds":
            return ["2026-06-11"]
        if dataset_id == "bill_ds":
            return ["2026-06-10", "2026-06-11"]
        return []

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "_list_available_dates_for_binding", fake_available_dates)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_bokuan_pdd",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-12"},
    )

    assert readiness["success"] is True
    assert readiness["ready"] is False
    assert readiness["sides"][0]["side"] == "left"
    assert readiness["sides"][0]["missing_dates"] == ["2026-06-10"]
    assert readiness["sides"][1]["missing_dates"] == []


@pytest.mark.asyncio
async def test_check_scheme_readiness_uses_legacy_binding_store_fallback(monkeypatch) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_store"
        return {
            "success": True,
            "scheme": {
                "scheme_code": "scheme_store",
                "scheme_name": "绑定仓库方案",
                "scheme_meta_json": {},
            },
        }

    calls: list[tuple[str, str]] = []

    async def fake_call_mcp_tool(tool_name: str, payload: dict) -> dict:
        assert tool_name == "execution_dataset_binding_list"
        calls.append((payload["binding_scope"], payload["binding_code"]))
        assert payload["status"] == "active"
        if payload["binding_scope"] == "execution_scheme":
            return {"success": True, "bindings": []}
        return {
            "success": True,
            "bindings": [
                {
                    "binding_scope": "recon_scheme",
                    "binding_code": "scheme_store",
                    "role_code": "left",
                    "display_name": "仓库订单",
                    "dataset_id": "order_ds",
                },
                {
                    "binding_scope": "recon_scheme",
                    "binding_code": "scheme_store",
                    "role_code": "right",
                    "display_name": "仓库账单",
                    "dataset_id": "bill_ds",
                },
            ],
        }

    async def fake_available_dates(*, auth_token: str, binding: dict, date_range: dict) -> list[str]:
        assert auth_token == "token"
        if binding["dataset_id"] == "order_ds":
            return ["2026-06-10"]
        return []

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "call_mcp_tool", fake_call_mcp_tool)
    monkeypatch.setattr(service, "_list_available_dates_for_binding", fake_available_dates)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_store",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
    )

    assert calls == [("execution_scheme", "scheme_store"), ("recon_scheme", "scheme_store")]
    assert [item["side"] for item in readiness["sides"]] == ["left", "right"]
    assert readiness["sides"][0]["missing_dates"] == []
    assert readiness["sides"][1]["missing_dates"] == ["2026-06-10"]


@pytest.mark.asyncio
async def test_check_scheme_readiness_returns_failure_when_binding_store_lookup_fails(
    monkeypatch,
    caplog,
) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        return {
            "success": True,
            "scheme": {"scheme_code": "scheme_broken", "scheme_name": "绑定查询失败方案"},
        }

    async def fake_call_mcp_tool(tool_name: str, payload: dict) -> dict:
        assert tool_name == "execution_dataset_binding_list"
        return {"success": False, "error": "database temporarily unavailable"}

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "call_mcp_tool", fake_call_mcp_tool)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_broken",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
    )

    assert readiness["success"] is False
    assert readiness["error"] == "database temporarily unavailable"
    assert "execution_dataset_binding_list failed" in caplog.text


@pytest.mark.asyncio
async def test_check_scheme_readiness_treats_generic_404_not_found_as_lookup_failure(
    monkeypatch,
    caplog,
) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        return {
            "success": True,
            "scheme": {"scheme_code": "scheme_404", "scheme_name": "绑定查询 404 方案"},
        }

    async def fake_call_mcp_tool(tool_name: str, payload: dict) -> dict:
        assert tool_name == "execution_dataset_binding_list"
        return {"success": False, "error": "404 Not Found"}

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "call_mcp_tool", fake_call_mcp_tool)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_404",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
    )

    assert readiness == {"success": False, "error": "404 Not Found"}
    assert "execution_dataset_binding_list failed" in caplog.text


@pytest.mark.asyncio
async def test_check_scheme_readiness_preserves_explicit_unknown_tool_compatibility(
    monkeypatch,
    caplog,
) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        return {
            "success": True,
            "scheme": {"scheme_code": "scheme_unknown_tool", "scheme_name": "旧版 MCP 方案"},
        }

    async def fake_call_mcp_tool(tool_name: str, payload: dict) -> dict:
        assert tool_name == "execution_dataset_binding_list"
        return {"success": False, "error": "tool not found: execution_dataset_binding_list"}

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "call_mcp_tool", fake_call_mcp_tool)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_unknown_tool",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
    )

    assert readiness["success"] is True
    assert readiness["ready"] is False
    assert readiness["sides"] == []
    assert "execution_dataset_binding_list failed" not in caplog.text


@pytest.mark.asyncio
async def test_check_scheme_readiness_ignores_optional_missing_dates_for_ready(monkeypatch) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_optional"
        return {
            "success": True,
            "scheme": {
                "scheme_code": "scheme_optional",
                "scheme_name": "可选数据方案",
                "dataset_bindings": [
                    {
                        "role_code": "left",
                        "display_name": "必需订单",
                        "dataset_id": "order_ds",
                    },
                    {
                        "role_code": "right",
                        "display_name": "可选账单",
                        "dataset_id": "bill_ds",
                        "mapping_config": {"is_required": False},
                    },
                ],
            },
        }

    async def fake_available_dates(*, auth_token: str, binding: dict, date_range: dict) -> list[str]:
        assert date_range == {"start": "2026-06-10", "end_exclusive": "2026-06-12"}
        if binding["dataset_id"] == "order_ds":
            return ["2026-06-10", "2026-06-11"]
        return []

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "_list_available_dates_for_binding", fake_available_dates)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_optional",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-12"},
    )

    assert readiness["success"] is True
    assert readiness["ready"] is True
    assert readiness["sides"][0]["is_required"] is True
    assert readiness["sides"][1]["is_required"] is False
    assert readiness["sides"][1]["missing_dates"] == ["2026-06-10", "2026-06-11"]


@pytest.mark.asyncio
async def test_check_scheme_readiness_uses_grouped_left_right_sources(monkeypatch) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_grouped"
        return {
            "success": True,
            "scheme": {
                "scheme_code": "scheme_grouped",
                "scheme_name": "分组元数据方案",
                "scheme_meta_json": {
                    "left_sources": [
                        {
                            "display_name": "订单明细",
                            "dataset_id": "order_ds",
                            "dataset_code": "orders",
                            "query": {"date_field": "biz_date"},
                        }
                    ],
                    "right_sources": [
                        {
                            "display_name": "资金账单",
                            "dataset_id": "bill_ds",
                            "dataset_code": "bills",
                            "query": {"date_field": "settle_date"},
                        }
                    ],
                },
            },
        }

    async def fake_available_dates(*, auth_token: str, binding: dict, date_range: dict) -> list[str]:
        assert auth_token == "token"
        assert date_range == {"start": "2026-06-10", "end_exclusive": "2026-06-12"}
        assert binding["side"] in {"left", "right"}
        if binding["side"] == "left":
            return ["2026-06-10", "2026-06-11"]
        return ["2026-06-11"]

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "_list_available_dates_for_binding", fake_available_dates)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_grouped",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-12"},
    )

    assert readiness["success"] is True
    assert readiness["ready"] is False
    assert [item["side"] for item in readiness["sides"]] == ["left", "right"]
    assert readiness["sides"][0]["missing_dates"] == []
    assert readiness["sides"][1]["missing_dates"] == ["2026-06-10"]


@pytest.mark.asyncio
async def test_list_available_dates_accepts_record_count_and_rows(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_records(
        auth_token: str,
        source_id: str,
        *,
        dataset_id: str,
        resource_key: str,
        biz_date: str,
        limit: int,
    ) -> dict:
        assert auth_token == "token"
        assert source_id == "source_1"
        assert dataset_id == "dataset_1"
        assert resource_key == "orders"
        assert limit == 1
        calls.append(biz_date)
        if biz_date == "2026-06-10":
            return {"success": True, "record_count": 1}
        if biz_date == "2026-06-11":
            return {"success": True, "rows": [{"id": "row_1"}]}
        return {"success": True, "row_count": 0, "records": []}

    monkeypatch.setattr(service, "data_source_list_collection_records", fake_records)

    available_dates = await service._list_available_dates_for_binding(
        auth_token="token",
        binding={
            "data_source_id": "source_1",
            "dataset_id": "dataset_1",
            "resource_key": "orders",
        },
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-13"},
    )

    assert calls == ["2026-06-10", "2026-06-11", "2026-06-12"]
    assert available_dates == ["2026-06-10", "2026-06-11"]


@pytest.mark.asyncio
async def test_list_available_dates_allows_resource_key_without_dataset_id(monkeypatch) -> None:
    calls: list[dict] = []

    async def fake_records(
        auth_token: str,
        source_id: str,
        *,
        dataset_id: str,
        resource_key: str,
        biz_date: str,
        limit: int,
    ) -> dict:
        calls.append(
            {
                "auth_token": auth_token,
                "source_id": source_id,
                "dataset_id": dataset_id,
                "resource_key": resource_key,
                "biz_date": biz_date,
                "limit": limit,
            }
        )
        return {"success": True, "count": 1}

    monkeypatch.setattr(service, "data_source_list_collection_records", fake_records)

    available_dates = await service._list_available_dates_for_binding(
        auth_token="token",
        binding={"data_source_id": "source_1", "resource_key": "orders"},
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
    )

    assert available_dates == ["2026-06-10"]
    assert calls == [
        {
            "auth_token": "token",
            "source_id": "source_1",
            "dataset_id": "",
            "resource_key": "orders",
            "biz_date": "2026-06-10",
            "limit": 1,
        }
    ]


@pytest.mark.asyncio
async def test_check_scheme_readiness_returns_failure_when_collection_lookup_fails(monkeypatch) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_collection_failure"
        return {
            "success": True,
            "scheme": {
                "scheme_code": "scheme_collection_failure",
                "scheme_name": "采集记录查询失败方案",
                "dataset_bindings": [
                    {
                        "role_code": "left",
                        "display_name": "订单明细",
                        "data_source_id": "source_1",
                        "dataset_id": "dataset_1",
                        "resource_key": "orders",
                    }
                ],
            },
        }

    async def fake_records(
        auth_token: str,
        source_id: str,
        *,
        dataset_id: str,
        resource_key: str,
        biz_date: str,
        limit: int,
    ) -> dict:
        assert source_id == "source_1"
        assert dataset_id == "dataset_1"
        assert resource_key == "orders"
        assert biz_date == "2026-06-10"
        assert limit == 1
        return {"success": False, "error": "collection DB unavailable"}

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "data_source_list_collection_records", fake_records)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_collection_failure",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
    )

    assert readiness == {"success": False, "error": "collection DB unavailable"}


def test_normalize_date_range_rejects_too_large_range() -> None:
    with pytest.raises(ValueError, match="对账时间范围不能超过 366 天"):
        service.normalize_date_range(
            {"start": "2026-01-01", "end_exclusive": "2027-01-03"}
        )


@pytest.mark.asyncio
async def test_execute_scheme_range_checks_readiness_before_running(monkeypatch) -> None:
    async def fake_readiness(*, auth_token: str, scheme_code: str, date_range: dict) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_bokuan_pdd"
        assert date_range == {"start": "2026-06-10", "end_exclusive": "2026-06-12"}
        return {
            "success": True,
            "ready": False,
            "sides": [{"side": "left", "missing_dates": ["2026-06-10"]}],
        }

    async def fake_run_graph(**kwargs: object) -> dict:
        raise AssertionError("scheme execution should not run when readiness is incomplete")

    monkeypatch.setattr(service, "check_scheme_readiness", fake_readiness)
    monkeypatch.setattr(service, "run_auto_scheme_run_graph", fake_run_graph)

    result = await service.execute_scheme_range(
        auth_token="token",
        scheme_code="scheme_bokuan_pdd",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-12"},
    )

    assert result["success"] is False
    assert result["status"] == "data_incomplete"
    assert result["readiness"]["ready"] is False
    assert result["runs"] == []


@pytest.mark.asyncio
async def test_execute_scheme_range_labels_availability_lookup_failure_as_infrastructure(
    monkeypatch,
) -> None:
    async def fake_readiness(*, auth_token: str, scheme_code: str, date_range: dict) -> dict:
        return {"success": False, "error": "collection DB unavailable"}

    monkeypatch.setattr(service, "check_scheme_readiness", fake_readiness)

    result = await service.execute_scheme_range(
        auth_token="token",
        scheme_code="scheme_bokuan_pdd",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
    )

    assert result["success"] is False
    assert result["status"] == "infrastructure_error"
    assert result["error"] == "数据准备 DB unavailable"
    assert result["readiness"] == {"success": False, "error": "collection DB unavailable"}
    assert result["runs"] == []


def test_business_safe_failure_reason_removes_collection_promises() -> None:
    reason = service._business_safe_failure_reason(
        "数据未就绪，请先在数据连接中完成业务日期 2026-06-10 的数据采集，或等待自动采集成功后重试。"
    )

    assert "采集" not in reason
    assert "自动" not in reason
    assert "补齐" in reason


@pytest.mark.asyncio
async def test_execute_scheme_range_runs_each_ready_date(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    async def fake_readiness(*, auth_token: str, scheme_code: str, date_range: dict) -> dict:
        return {
            "success": True,
            "ready": True,
            "scheme_code": scheme_code,
            "date_range": date_range,
            "sides": [],
        }

    async def fake_run_graph(**kwargs: object) -> dict:
        calls.append(dict(kwargs))
        biz_date = str(kwargs["biz_date"])
        return {
            "recon_ctx": {
                "execution_run_record": {
                    "id": f"run-{biz_date}",
                    "execution_status": "succeeded",
                },
                "recon_result_summary": {"biz_date": biz_date, "anomaly_count": 0},
            }
        }

    monkeypatch.setattr(service, "check_scheme_readiness", fake_readiness)
    monkeypatch.setattr(service, "run_auto_scheme_run_graph", fake_run_graph)

    result = await service.execute_scheme_range(
        auth_token="token",
        scheme_code="scheme_bokuan_pdd",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-12"},
        run_context={"request_id": "req-1"},
    )

    assert result["success"] is True
    assert result["status"] == "completed"
    assert [item["biz_date"] for item in result["runs"]] == ["2026-06-10", "2026-06-11"]
    assert [item["run"]["id"] for item in result["runs"]] == ["run-2026-06-10", "run-2026-06-11"]
    assert [call["run_plan_code"] for call in calls] == ["", ""]
    assert [call["scheme_code"] for call in calls] == ["scheme_bokuan_pdd", "scheme_bokuan_pdd"]
    assert [call["biz_date"] for call in calls] == ["2026-06-10", "2026-06-11"]
    assert all(call["trigger_mode"] == "enterprise_ai" for call in calls)
    assert all(call["run_context"]["skip_collection"] is True for call in calls)
    assert all(call["run_context"]["collection_policy"] == "skip" for call in calls)
    assert calls[0]["run_context"]["request_id"] == "req-1"
