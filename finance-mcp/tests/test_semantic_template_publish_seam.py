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


def _ods_dataset_row():
    return {
        "id": "d-2",
        "company_id": "c-1",
        "dataset_name": "public.ods_yxst_trd_order_di_o",
        "schema_summary": {"columns": [
            {"name": "tax_sale_amount"}, {"name": "order_type"},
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


def test_merge_preserves_manual_confirmed_metrics_for_unmatched_dataset():
    # 中台 ods 数据集：不命中任何平台模板，refresh 不应该悄悄丢弃人工确认的 cogs 指标。
    row = _ods_dataset_row()
    existing_profile = {
        "status": "manual_updated",
        "metrics": [{
            "metric_code": "cogs",
            "field": "tax_sale_amount",
            "agg": "SUM",
            "row_filter": "order_type = '供货'",
            "date_field": "biz_date",
            "status": "manual_confirmed",
        }],
        "date_semantics": {"boundary_field": "biz_date", "status": "manual_confirmed"},
    }
    generated_profile = ds._build_semantic_profile(
        dataset_row=row, source_row=None, sample_rows=[], status="generated_basic",
    )
    # sanity check：重新生成的档案本身不带指标（非模板数据集，规则生成器不产出 metrics）
    assert not generated_profile.get("metrics")

    merged = ds._merge_existing_semantic_profile(
        dataset_row=row,
        generated_profile=generated_profile,
        existing_profile=existing_profile,
    )
    codes = {m["metric_code"] for m in merged.get("metrics") or []}
    assert "cogs" in codes
    cogs = next(m for m in merged["metrics"] if m["metric_code"] == "cogs")
    assert cogs["status"] == "manual_confirmed"
    assert cogs["field"] == "tax_sale_amount"
    assert merged.get("date_semantics", {}).get("status") == "manual_confirmed"


def test_merge_keeps_manual_confirmed_metric_for_template_matched_dataset():
    # 淘宝订单数据集命中模板；已人工确认的 revenue 指标 merge 后仍受保护，
    # 同时模板里未被人工覆盖的 order_count 应正常补齐。
    row = _taobao_dataset_row()
    existing_profile = {
        "status": "manual_updated",
        "metrics": [{
            "metric_code": "revenue",
            "field": "买家实付金额",
            "agg": "SUM",
            "row_filter": "",
            "date_field": "biz_date",
            "status": "manual_confirmed",
        }],
    }
    generated_profile = ds._build_semantic_profile(
        dataset_row=row, source_row=None, sample_rows=[], status="generated_basic",
    )
    merged = ds._merge_existing_semantic_profile(
        dataset_row=row,
        generated_profile=generated_profile,
        existing_profile=existing_profile,
    )
    codes = {m["metric_code"] for m in merged.get("metrics") or []}
    assert codes == {"revenue", "order_count"}
    revenue = next(m for m in merged["metrics"] if m["metric_code"] == "revenue")
    assert revenue["status"] == "manual_confirmed"
    assert revenue["field"] == "买家实付金额"


def test_upsert_dataset_with_profile_invalidates_context_pack(monkeypatch):
    # 发布/取消发布走 _upsert_dataset_with_profile 而不是 _persist_dataset_semantic_profile，
    # 这条路径同样改写了 meta.semantic_profile（publish_status），漏掉失效会让企业 AI
    # 继续读到发布前的缓存口径。
    calls = {}
    monkeypatch.setattr(
        ds.auth_db,
        "upsert_unified_data_source_dataset",
        lambda **kw: {"id": "d-1", "meta": kw.get("meta")},
    )
    monkeypatch.setattr(
        ds.auth_db,
        "invalidate_enterprise_ai_context_pack",
        lambda company_id: calls.setdefault("company_id", company_id) or 1,
        raising=False,
    )
    row = _taobao_dataset_row()
    row["meta"] = {"semantic_profile": {"status": "manual_updated", "metrics": []}}
    updated = ds._upsert_dataset_with_profile(row, catalog_patch={"publish_status": "published"})
    assert updated is not None
    assert calls["company_id"] == "c-1"


def test_upsert_dataset_with_profile_skips_invalidation_without_semantic_profile(monkeypatch):
    calls = {}
    monkeypatch.setattr(
        ds.auth_db,
        "upsert_unified_data_source_dataset",
        lambda **kw: {"id": "d-1", "meta": kw.get("meta")},
    )
    monkeypatch.setattr(
        ds.auth_db,
        "invalidate_enterprise_ai_context_pack",
        lambda company_id: calls.setdefault("company_id", company_id) or 1,
        raising=False,
    )
    row = _taobao_dataset_row()
    row["meta"] = {}
    updated = ds._upsert_dataset_with_profile(row, catalog_patch={"publish_status": "published"})
    assert updated is not None
    assert "company_id" not in calls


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
