from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

from tools.semantic_templates import load_platform_templates, match_template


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
