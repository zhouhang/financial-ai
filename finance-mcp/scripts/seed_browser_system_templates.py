from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import psycopg2.extras

from auth import db as auth_db
from browser_playbook.models import PlaybookBody
from scripts.inventory_browser_playbooks import fingerprint, load_active_playbooks


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "browser_playbook" / "system_templates.json"

TEMPLATE_FAMILIES = (
    ("qianniu.store_order", "qianniu", "sold_orders", "千牛店铺订单", "千牛店铺订单"),
    ("qianniu.income_expense", "qianniu", "income_goods_bill_detail", "千牛收支明细", "千牛收支明细"),
    ("qianniu.taobao_fee_bill", "qianniu", "expense_bill_summary_details", "千牛淘宝费用账单", "千牛淘宝费用账单"),
    ("pdd.order", "pinduoduo", "sold_orders", "拼多多订单", "拼多多订单"),
    ("pdd.bill", "pinduoduo", "payment_bills", "拼多多账单", "拼多多账单"),
    ("jd.order", "jd", "sold_orders", "京东订单", "京东订单"),
    ("jd.daily_bill", "jd", "payment_bills", "京东日账单", "京东日账单"),
    ("jd.settlement_detail", "jd", "settlement_bill_details", "京东结算账单明细", "京东结算账单明细"),
    ("douyin.order", "douyin", "sold_orders", "抖音订单", "抖音订单"),
    ("douyin.bill", "douyin", "fund_flow", "抖音账单", "抖音账单"),
)

SHOP_PARAMETERIZED_PLATFORMS = {"douyin"}


def _policy(*, order: bool) -> dict[str, Any]:
    return {
        "mode": "browser_playbook",
        "date_param": "biz_date",
        "lookback_days": 15 if order else 1,
        "force_recollect": order,
        "schedule_policy": {
            "enabled": True,
            "schedule_type": "daily",
            "schedule_expr": "11:00" if order else "10:30",
            "ready_after": "11:00" if order else "10:30",
            "window_minutes": 120 if order else 180,
            "retry_until": "19:00" if order else "18:30",
            "priority": 50,
        },
    }


def _majority_representative(
    rows: list[dict[str, Any]], *, platform: str, business_object: str
) -> tuple[dict[str, Any], int]:
    candidates = [
        row
        for row in rows
        if row.get("platform") == platform and row.get("business_object") == business_object
    ]
    if not candidates:
        raise RuntimeError(f"没有找到模板候选: {platform}/{business_object}")
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in candidates:
        groups[fingerprint(dict(row.get("playbook_body") or {}))].append(row)
    majority = max(
        groups.values(),
        key=lambda members: (
            len(members),
            sum(int(item.get("success_count") or 0) for item in members),
        ),
    )
    representative = max(
        majority,
        key=lambda item: (
            int(item.get("success_count") or 0),
            str(item.get("latest_success") or ""),
        ),
    )
    if not representative.get("latest_success"):
        raise RuntimeError(f"候选模板没有成功运行证据: {platform}/{business_object}")
    return representative, len(majority)


def _parameterize_shop_selectors(body: dict[str, Any], *, platform: str) -> None:
    """Replace reviewed account-selection literals with the task shop parameter."""
    if platform not in SHOP_PARAMETERIZED_PLATFORMS:
        return
    for step in list(body.get("steps") or []):
        if not isinstance(step, dict) or step.get("id") not in {
            "select_login_shop_if_present",
            "select_shop",
        }:
            continue
        selector = str(step.get("selector") or "")
        if not selector:
            continue
        if step["id"] == "select_login_shop_if_present":
            step["selector"] = (
                "[class*='index_roleItem']:has-text('{{params.shop_name}}'), "
                "text={{params.shop_name}}"
            )
        else:
            step["selector"] = "[class*='index_roleItem']:has-text('{{params.shop_name}}')"


def build_manifest(company_id: str) -> list[dict[str, Any]]:
    rows = load_active_playbooks(company_id)
    manifest = []
    for key, platform, business_object, display_name, suffix in TEMPLATE_FAMILIES:
        representative, family_count = _majority_representative(
            rows, platform=platform, business_object=business_object
        )
        body = copy.deepcopy(representative["playbook_body"])
        body["playbook_id"] = f"system-template-{key}"
        body["title"] = display_name
        _parameterize_shop_selectors(body, platform=platform)
        params_schema = dict(body.get("params_schema") or {})
        properties = dict(params_schema.get("properties") or {})
        properties["shop_name"] = {"type": "string"}
        params_schema["properties"] = properties
        body["params_schema"] = params_schema
        PlaybookBody.model_validate(body)
        latest_success = representative["latest_success"]
        manifest.append(
            {
                "template_key": key,
                "version": 1,
                "platform_code": platform,
                "business_type": business_object,
                "display_name": display_name,
                "task_name_suffix": suffix,
                "description": f"按业务日期采集{display_name}",
                "playbook_body": body,
                "credential_schema": {
                    "fields": [
                        {"key": "username", "label": "登录账号", "type": "text", "required": True},
                        {"key": "password", "label": "密码", "type": "password", "required": True},
                    ]
                },
                "recommended_policy": _policy(order=business_object == "sold_orders"),
                "status": "published",
                "change_summary": f"从 {family_count} 个稳定同构任务归纳",
                "verified_at": latest_success,
                "verification_result": {
                    "status": "passed",
                    "environment": "local",
                    "evidence": [
                        {
                            "type": "existing_successful_run",
                            "representative_playbook_id": representative["playbook_id"],
                            "successful_run_count": representative["success_count"],
                            "latest_success": latest_success,
                        }
                    ],
                },
            }
        )
    return manifest


def _hash_template(row: dict[str, Any]) -> str:
    normalized = auth_db._normalize_record(dict(row))  # noqa: SLF001
    return hashlib.sha256(
        json.dumps(normalized, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def seed(rows: list[dict[str, Any]], *, commit: bool) -> None:
    with auth_db.get_conn() as conn:
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                for row in rows:
                    cur.execute(
                        """
                        SELECT * FROM browser_collection_system_templates
                        WHERE template_key = %s AND version = %s
                        LIMIT 1
                        """,
                        (row["template_key"], row["version"]),
                    )
                    existing = cur.fetchone()
                    if existing and existing["status"] == "published":
                        comparable = {key: existing.get(key) for key in row}
                        if _hash_template(comparable) != _hash_template(row):
                            raise RuntimeError(
                                f"已发布模板不可覆盖: {row['template_key']}@{row['version']}"
                            )
                        print(f"unchanged {row['template_key']}@{row['version']}")
                        continue
                    print(f"{'upsert' if commit else 'would-upsert'} {row['template_key']}@{row['version']}")
                    if not commit:
                        continue
                    cur.execute(
                        """
                        INSERT INTO browser_collection_system_templates (
                            template_key, version, platform_code, business_type,
                            display_name, task_name_suffix, description, playbook_body,
                            credential_schema, recommended_policy, status, change_summary,
                            verified_at, verification_result
                        ) VALUES (
                            %s, %s, %s, %s,
                            %s, %s, %s, %s::jsonb,
                            %s::jsonb, %s::jsonb, %s, %s,
                            %s, %s::jsonb
                        )
                        ON CONFLICT (template_key, version) DO UPDATE SET
                            platform_code = EXCLUDED.platform_code,
                            business_type = EXCLUDED.business_type,
                            display_name = EXCLUDED.display_name,
                            task_name_suffix = EXCLUDED.task_name_suffix,
                            description = EXCLUDED.description,
                            playbook_body = EXCLUDED.playbook_body,
                            credential_schema = EXCLUDED.credential_schema,
                            recommended_policy = EXCLUDED.recommended_policy,
                            status = EXCLUDED.status,
                            change_summary = EXCLUDED.change_summary,
                            verified_at = EXCLUDED.verified_at,
                            verification_result = EXCLUDED.verification_result
                        WHERE browser_collection_system_templates.status <> 'published'
                        """,
                        (
                            row["template_key"], row["version"], row["platform_code"], row["business_type"],
                            row["display_name"], row["task_name_suffix"], row["description"],
                            json.dumps(row["playbook_body"], ensure_ascii=False),
                            json.dumps(row["credential_schema"], ensure_ascii=False),
                            json.dumps(row["recommended_policy"], ensure_ascii=False),
                            row["status"], row["change_summary"], row["verified_at"],
                            json.dumps(row["verification_result"], ensure_ascii=False),
                        ),
                    )
            if commit:
                conn.commit()
            else:
                conn.rollback()
        except Exception:
            conn.rollback()
            raise


def main() -> None:
    parser = argparse.ArgumentParser(description="构建或发布浏览器系统模板")
    parser.add_argument("--company-id")
    parser.add_argument("--build-manifest", action="store_true")
    parser.add_argument("--commit", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.build_manifest:
        if not args.company_id:
            parser.error("--build-manifest 需要 --company-id")
        rows = build_manifest(args.company_id)
        MANIFEST.write_text(
            json.dumps(rows, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
        print(f"wrote {len(rows)} templates to {MANIFEST}")
        return
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))
    seed(rows, commit=args.commit and not args.dry_run)


if __name__ == "__main__":
    main()
