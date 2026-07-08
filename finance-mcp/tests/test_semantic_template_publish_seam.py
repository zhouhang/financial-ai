from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

import tools.data_sources as ds


def _taobao_dataset_row():
    return {
        "id": "d-1",
        "company_id": "c-1",
        "dataset_name": "博宽服务专营店-店铺订单",
        "schema_summary": {"columns": [
            {"name": "订单编号"}, {"name": "买家实付金额"}, {"name": "订单状态"},
        ]},
        "meta": {},
    }


def test_overrides_seam_applies_platform_template():
    profile = ds._apply_platform_semantic_profile_overrides(
        dataset_row=_taobao_dataset_row(), profile={},
    )
    codes = {m["metric_code"] for m in profile.get("metrics") or []}
    assert codes == {"revenue", "order_count"}
    assert all(m["source"] == "platform_template" for m in profile["metrics"])


def test_overrides_seam_skips_unmatched_dataset():
    row = _taobao_dataset_row()
    row["dataset_name"] = "public.ods_yxst_trd_order_di_o"
    row["schema_summary"] = {"columns": [{"name": "tax_sale_amount"}, {"name": "order_type"}]}
    profile = ds._apply_platform_semantic_profile_overrides(dataset_row=row, profile={})
    assert not profile.get("metrics")


def test_persist_invalidates_context_pack(monkeypatch):
    calls = {}
    monkeypatch.setattr(ds.auth_db, "update_unified_data_source_dataset_meta",
                        lambda **kw: {"id": kw["dataset_id"]})
    monkeypatch.setattr(ds.auth_db, "invalidate_enterprise_ai_context_pack",
                        lambda company_id: calls.setdefault("company_id", company_id) or 1,
                        raising=False)
    ds._persist_dataset_semantic_profile(
        dataset_row=_taobao_dataset_row(),
        semantic_profile={"metrics": []},
    )
    assert calls["company_id"] == "c-1"


def test_persist_survives_invalidation_failure(monkeypatch):
    monkeypatch.setattr(ds.auth_db, "update_unified_data_source_dataset_meta",
                        lambda **kw: {"id": kw["dataset_id"]})
    def boom(company_id):
        raise RuntimeError("cache db down")
    monkeypatch.setattr(ds.auth_db, "invalidate_enterprise_ai_context_pack", boom, raising=False)
    updated = ds._persist_dataset_semantic_profile(
        dataset_row=_taobao_dataset_row(),
        semantic_profile={"metrics": []},
    )
    assert updated is not None  # 失效失败不阻断主流程
