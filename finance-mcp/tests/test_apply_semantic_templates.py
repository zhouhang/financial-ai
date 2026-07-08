from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

from scripts.apply_semantic_templates import plan_dataset_template
from tools.data_sources import _validate_semantic_metrics
from tools.semantic_templates import RUNTIME_ONLY_DATE_FIELD, load_platform_templates


def test_plan_matches_and_merges():
    plan = plan_dataset_template(
        dataset_name="搜卡数娱拼多多订单",
        columns=["订单号", "用户实付金额(元)"],
        existing_profile={},
    )
    assert plan["template_id"] == "pdd_order"
    codes = {m["metric_code"] for m in plan["profile"]["metrics"]}
    assert codes == {"revenue", "order_count"}


def test_plan_returns_none_template_for_custom_dataset():
    plan = plan_dataset_template(
        dataset_name="public.ods_yxst_trd_order_di_o",
        columns=["tax_sale_amount", "order_type"],
        existing_profile={"metrics": [{"metric_code": "cogs", "field": "tax_sale_amount",
                                       "agg": "SUM", "row_filter": "order_type = '供货'",
                                       "date_field": "biz_date", "status": "manual_confirmed"}]},
    )
    assert plan["template_id"] is None
    # 已有 manual_confirmed 原样保留
    assert plan["profile"]["metrics"][0]["status"] == "manual_confirmed"


def test_all_template_metrics_pass_python_validation():
    for section in load_platform_templates():
        metrics = section.get("metrics") or []
        match_cols = section["match"]["any_column"]
        ok, rejected = _validate_semantic_metrics(
            metrics, list(match_cols) + [RUNTIME_ONLY_DATE_FIELD],
        )
        assert not rejected, f"{section['template_id']}: {rejected}"
        assert len(ok) == len(metrics)
