import json
from pathlib import Path

from browser_playbook.models import PlaybookBody


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "browser_playbook" / "system_templates.json"
EXPECTED_KEYS = {
    "qianniu.store_order",
    "qianniu.income_expense",
    "qianniu.taobao_fee_bill",
    "pdd.order",
    "pdd.bill",
    "jd.order",
    "jd.daily_bill",
    "jd.settlement_detail",
    "douyin.order",
    "douyin.bill",
}


def test_manifest_contains_only_approved_template_families() -> None:
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))

    assert {row["template_key"] for row in rows} == EXPECTED_KEYS
    assert all(row["version"] == 1 for row in rows)
    assert all(row["status"] == "published" for row in rows)
    assert all(row["verification_result"]["status"] == "passed" for row in rows)


def test_manifest_playbooks_validate_and_declare_shop_name() -> None:
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))

    for row in rows:
        body = row["playbook_body"]
        PlaybookBody.model_validate(body)
        assert "biz_date" in body["params_schema"]["properties"]
        assert body["params_schema"]["properties"]["shop_name"] == {"type": "string"}


def test_manifest_shop_specific_selectors_are_parameterized() -> None:
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))

    for row in rows:
        body_text = json.dumps(row["playbook_body"], ensure_ascii=False)
        if row["platform_code"] == "douyin":
            assert "{{params.shop_name}}" in body_text
        for leaked_shop in (
            "App Store 充值卡专卖店",
            "创想娱乐",
            "博宽数娱",
        ):
            assert leaked_shop not in body_text
