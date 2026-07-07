"""Tests for the Fuyou metric bindings seed script.

Covers the pure functions only (`build_fuyou_bindings`, `_match_binding_key`,
`plan_dataset_bindings`). `main()` is a thin DB loop and is never exercised
here — see task-15-report.md for the manual dry-run procedure against prod.
"""

from scripts.seed_fuyou_metric_bindings import (
    build_fuyou_bindings,
    _match_binding_key,
    plan_dataset_bindings,
)
from tools.data_sources import _validate_semantic_metrics


def test_all_seed_bindings_are_valid_shape():
    bindings = build_fuyou_bindings()
    # 中台交易明细的 cogs 走供货行
    trade = bindings["ods_yxst_trd_order_di_o"]
    cogs = [m for m in trade if m["metric_code"] == "cogs"][0]
    assert cogs["field"] == "tax_sale_amount"
    assert cogs["row_filter"] == "order_type = '供货'"
    # 用对应列集合校验应全部合法
    ok, rejected = _validate_semantic_metrics(
        trade,
        ["tax_sale_amount", "tax_cost_amount", "order_type", "customer_order_no", "biz_date"],
    )
    assert rejected == []
    # 淘宝订单 revenue = 买家实付金额
    tb = bindings["taobao_sold_orders"]
    rev = [m for m in tb if m["metric_code"] == "revenue"][0]
    assert rev["field"] == "买家实付金额"


def test_all_seed_binding_groups_valid_without_biz_date_in_payload_columns():
    """biz_date is a collection-record column, never a payload field. Every
    binding group must still validate once biz_date is appended to the
    payload columns (this is the rule main() applies before validating)."""
    bindings = build_fuyou_bindings()
    payload_columns_by_key = {
        "ods_yxst_trd_order_di_o": ["tax_sale_amount", "tax_cost_amount", "order_type", "customer_order_no"],
        "taobao_sold_orders": ["买家实付金额", "买家应付金额", "订单编号"],
        "pdd_orders": ["用户实付金额(元)", "订单编号"],
        "jd_orders": ["实付金额", "订单编号"],
    }
    for key, metrics in bindings.items():
        columns = payload_columns_by_key[key] + ["biz_date"]
        ok, rejected = _validate_semantic_metrics(metrics, columns)
        assert rejected == [], f"{key} rejected: {rejected}"
        assert len(ok) == len(metrics)


class TestMatchBindingKey:
    def test_matches_zhongtai_backend_by_tax_sale_amount_and_order_type(self):
        columns = ["tax_sale_amount", "tax_cost_amount", "order_type", "customer_order_no"]
        assert _match_binding_key("ods_yxst_trd_order_di_o", columns) == "ods_yxst_trd_order_di_o"

    def test_matches_taobao_by_buyer_paid_amount_column(self):
        columns = ["买家实付金额", "订单编号", "买家应付金额"]
        assert _match_binding_key("淘宝店铺已卖出订单", columns) == "taobao_sold_orders"

    def test_matches_pdd_by_yuan_paid_amount_column(self):
        columns = ["用户实付金额(元)", "订单编号"]
        assert _match_binding_key("拼多多订单", columns) == "pdd_orders"

    def test_matches_jd_by_paid_amount_column(self):
        columns = ["实付金额", "订单编号"]
        assert _match_binding_key("京东订单", columns) == "jd_orders"

    def test_returns_none_when_no_signature_column_present(self):
        columns = ["foo", "bar"]
        assert _match_binding_key("unrelated_dataset", columns) is None


class TestPlanDatasetBindings:
    def test_matched_dataset_returns_accepted_metrics_and_no_rejections(self):
        columns = ["tax_sale_amount", "tax_cost_amount", "order_type", "customer_order_no"]
        result = plan_dataset_bindings("ods_yxst_trd_order_di_o", columns, {})
        assert result["matched_key"] == "ods_yxst_trd_order_di_o"
        assert result["rejected"] == []
        codes = {m["metric_code"] for m in result["accepted_metrics"]}
        assert codes == {"cogs"}
        assert result["profile"]["metrics"] == result["accepted_metrics"]

    def test_no_match_leaves_profile_untouched(self):
        existing_profile = {"business_name": "未匹配数据集", "metrics": [{"metric_code": "fee"}]}
        result = plan_dataset_bindings("some_other_dataset", ["foo", "bar"], existing_profile)
        assert result["matched_key"] is None
        assert result["accepted_metrics"] == []
        assert result["rejected"] == []
        # profile passed through unchanged (same content, no mutation of caller's dict)
        assert result["profile"] == existing_profile
        assert result["profile"] is not existing_profile

    def test_merge_preserves_other_existing_profile_keys(self):
        columns = ["买家实付金额", "订单编号"]
        existing_profile = {
            "business_name": "淘宝已卖出订单",
            "key_fields": ["订单编号"],
            "status": "generated_basic",
        }
        result = plan_dataset_bindings("taobao_sold_orders", columns, existing_profile)
        assert result["matched_key"] == "taobao_sold_orders"
        assert result["profile"]["business_name"] == "淘宝已卖出订单"
        assert result["profile"]["key_fields"] == ["订单编号"]
        # metrics were added, other keys untouched
        codes = {m["metric_code"] for m in result["profile"]["metrics"]}
        assert codes == {"revenue", "order_count"}

    def test_merge_preserves_unrelated_existing_metrics_and_overrides_same_code(self):
        columns = ["买家实付金额", "订单编号"]
        existing_profile = {
            "metrics": [
                {"metric_code": "refund", "field": "退款金额", "agg": "SUM", "date_field": "biz_date"},
                {"metric_code": "revenue", "field": "旧字段名", "agg": "SUM", "date_field": "biz_date"},
            ]
        }
        result = plan_dataset_bindings("taobao_sold_orders", columns, existing_profile)
        merged_by_code = {m["metric_code"]: m for m in result["profile"]["metrics"]}
        # unrelated metric preserved untouched
        assert merged_by_code["refund"]["field"] == "退款金额"
        # same metric_code from the seed overrides the stale existing binding
        assert merged_by_code["revenue"]["field"] == "买家实付金额"
        assert merged_by_code["order_count"]["metric_code"] == "order_count"

    def test_invalid_binding_is_rejected_and_not_merged_into_profile(self, monkeypatch):
        # Under the real seed table, a matched dataset's columns always satisfy
        # its own metrics (the match signature IS the required column). To
        # exercise the rejection path we monkeypatch build_fuyou_bindings with
        # a deliberately broken row_filter referencing a nonexistent column.
        import scripts.seed_fuyou_metric_bindings as seed_module

        def broken_bindings():
            return {
                "taobao_sold_orders": [
                    {
                        "metric_code": "revenue",
                        "field": "买家实付金额",
                        "agg": "SUM",
                        "row_filter": "nonexistent_col = '1'",
                        "date_field": "biz_date",
                        "status": "manual_confirmed",
                    },
                ]
            }

        monkeypatch.setattr(seed_module, "build_fuyou_bindings", broken_bindings)
        columns = ["买家实付金额", "订单编号"]
        result = seed_module.plan_dataset_bindings("taobao_sold_orders", columns, {})
        assert result["matched_key"] == "taobao_sold_orders"
        assert result["accepted_metrics"] == []
        assert len(result["rejected"]) == 1
        assert result["profile"].get("metrics", []) == []
