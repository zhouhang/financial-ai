from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

from tools.semantic_templates import load_platform_templates, match_template, apply_template_to_profile


def test_templates_load_and_have_required_keys():
    templates = load_platform_templates()
    assert len(templates) >= 4
    for t in templates:
        assert t["template_id"]
        assert isinstance(t["template_version"], int)
        assert t["platform"] in {"taobao", "pdd", "jd", "douyin"}
        assert t["match"].get("any_column"), f"{t['template_id']} 缺 match 签名"


def test_match_taobao_order_by_signature():
    t = match_template("博宽服务专营店-店铺订单", ["订单编号", "买家实付金额", "订单状态"])
    assert t and t["template_id"] == "taobao_order"
    codes = {m["metric_code"] for m in t["metrics"]}
    assert codes == {"revenue", "order_count"}


def test_match_pdd_jd_douyin_orders():
    assert match_template("x", ["用户实付金额(元)"])["template_id"] == "pdd_order"
    assert match_template("x", ["实付金额", "订单编号"])["template_id"] == "jd_order"
    assert match_template("x", ["商家收入", "订单编号", "订单状态"])["template_id"] == "douyin_order"


def test_no_match_returns_none():
    assert match_template("收支明细", ["收入金额", "支出金额"]) is None
    # 中台 ods 是客户自建，平台模板不得命中
    assert match_template("public.ods_yxst_trd_order_di_o", ["tax_sale_amount", "order_type"]) is None


def _fake_validate(metrics, columns):
    # 契约同 _validate_semantic_metrics：返回 (accepted, rejected)
    return list(metrics or []), []


def _taobao_template():
    return match_template("x-店铺订单", ["买家实付金额", "订单状态"])


def test_apply_writes_metrics_with_template_source():
    profile = apply_template_to_profile({}, _taobao_template(), ["买家实付金额", "订单状态"], _fake_validate)
    revenue = next(m for m in profile["metrics"] if m["metric_code"] == "revenue")
    assert revenue["source"] == "platform_template"
    assert revenue["template_id"] == "taobao_order"
    assert revenue["template_version"] == 1
    assert revenue["status"] == "platform_template"
    assert profile["status_filter"]["invalid"] == ["交易关闭"]


def test_apply_never_overrides_manual_confirmed_metric():
    existing = {"metrics": [{
        "metric_code": "revenue", "field": "自定义字段", "agg": "SUM",
        "row_filter": None, "date_field": "biz_date", "status": "manual_confirmed",
    }]}
    profile = apply_template_to_profile(existing, _taobao_template(), ["买家实付金额"], _fake_validate)
    revenue = next(m for m in profile["metrics"] if m["metric_code"] == "revenue")
    assert revenue["field"] == "自定义字段"          # 未被模板覆盖
    assert revenue["status"] == "manual_confirmed"
    # 模板里 manual 未占用的指标仍会补上
    assert any(m["metric_code"] == "order_count" for m in profile["metrics"])


def test_apply_never_overrides_manual_confirmed_side_knowledge():
    existing = {"status_filter": {"field": "订单状态", "invalid": ["自定义"], "source": "manual_confirmed"}}
    profile = apply_template_to_profile(existing, _taobao_template(), ["买家实付金额"], _fake_validate)
    assert profile["status_filter"]["invalid"] == ["自定义"]


def test_apply_passes_raw_columns_without_biz_date_append():
    # biz_date 的 date_field 例外已内化进 _validate_semantic_metrics（TS 口径对齐），
    # apply_template_to_profile 不应再往 columns 里塞 biz_date。
    captured = {}
    def spy_validate(metrics, columns):
        captured["columns"] = list(columns)
        return list(metrics or []), []
    apply_template_to_profile({}, _taobao_template(), ["买家实付金额"], spy_validate)
    assert captured["columns"] == ["买家实付金额"]


def test_apply_preserves_unrelated_profile_keys():
    existing = {"fields": [{"raw_name": "订单编号"}], "business_name": "x"}
    profile = apply_template_to_profile(existing, _taobao_template(), ["买家实付金额"], _fake_validate)
    assert profile["fields"] == [{"raw_name": "订单编号"}]
    assert profile["business_name"] == "x"
