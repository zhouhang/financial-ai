"""平台语义模板全量重放：模板升级/新客户接入后按当前模板重算语义档案。

默认 dry-run（打印命中与将写入项），--commit 落库。manual_confirmed 项永不覆盖
（保护逻辑在 apply_template_to_profile 内）。替代原 seed_fuyou_metric_bindings.py。

用法:
    python -m scripts.apply_semantic_templates                     # dry-run
    python -m scripts.apply_semantic_templates --commit
    python -m scripts.apply_semantic_templates --company-id <uuid>
"""

from __future__ import annotations

import argparse
from typing import Any

from tools.data_sources import _validate_semantic_metrics
from tools.semantic_templates import apply_template_to_profile, match_template

DEFAULT_COMPANY_ID = "00000000-0000-0000-0000-000000000001"


def plan_dataset_template(
    dataset_name: str,
    columns: list[str],
    existing_profile: dict[str, Any] | None,
) -> dict[str, Any]:
    """纯函数：单数据集的模板命中与合并结果。不连库，方便单测。"""
    existing_profile = dict(existing_profile or {})
    template = match_template(dataset_name, columns)
    if template is None:
        return {"template_id": None, "profile": existing_profile}
    merged = apply_template_to_profile(
        existing_profile, template, columns, _validate_semantic_metrics,
    )
    return {"template_id": template["template_id"], "profile": merged}


def main(commit: bool = False, company_id: str = DEFAULT_COMPANY_ID) -> None:
    from auth import db as auth_db
    from tools.data_sources import _extract_dataset_columns, _extract_semantic_profile

    datasets = auth_db.list_unified_data_source_datasets(
        company_id=company_id, only_published=True,
    )
    print(f"公司 {company_id} 已发布数据集: {len(datasets)} 个")
    print(f"{'dataset_name':40s} {'template_id':16s} metrics")

    for row in datasets:
        name = str(row.get("dataset_name") or row.get("dataset_code") or "")
        columns = [c["name"] for c in _extract_dataset_columns(row, [])]
        plan = plan_dataset_template(name, columns, _extract_semantic_profile(row))
        if plan["template_id"] is None:
            continue
        codes = [m.get("metric_code") for m in plan["profile"].get("metrics") or []]
        print(f"{name:40s} {plan['template_id']:16s} {codes}")
        if not commit:
            continue
        meta = dict(row.get("meta") or {})
        meta["semantic_profile"] = plan["profile"]
        auth_db.update_unified_data_source_dataset_meta(dataset_id=str(row.get("id")), meta=meta)
        print(f"  -> 已写入 dataset_id={row.get('id')}")

    if commit:
        deleted = auth_db.invalidate_enterprise_ai_context_pack(company_id)
        print(f"已失效上下文缓存 {deleted} 行")
    else:
        print("\n(dry-run，未写库；加 --commit 落库)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", action="store_true")
    parser.add_argument("--company-id", default=DEFAULT_COMPANY_ID)
    args = parser.parse_args()
    main(commit=args.commit, company_id=args.company_id)
