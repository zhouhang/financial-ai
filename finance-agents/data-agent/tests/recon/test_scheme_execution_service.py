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
