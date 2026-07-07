"""福游一次性指标绑定种子脚本。

只写入 metric 绑定（合并进已有 semantic_profile，不清空其他字段），并标记
status="manual_confirmed"。默认 dry-run（只打印将写入的绑定与校验被拒的原因），
加 --commit 才会真正落库。

用法:
    python -m scripts.seed_fuyou_metric_bindings                     # dry-run（默认，安全）
    python -m scripts.seed_fuyou_metric_bindings --commit             # 落库
    python -m scripts.seed_fuyou_metric_bindings --company-id <uuid>  # 指定公司(默认福游)

重要设计决定 —— date_field="biz_date" 的校验口径:
    brief 里的绑定表对全部数据集统一写 date_field="biz_date"。但 biz_date 是采集
    记录层(dataset_collection_records)的列，不是 payload 字段——浏览器采集类数据集
    (淘宝/拼多多/京东)的 schema_summary.columns 里只有订单编号/买家实付金额这类业务
    字段，不含 biz_date；中台数据集的 payload 里也没有 biz_date（那是从
    collection_record 关联出来的运行时列）。
    `_validate_semantic_metrics` 会校验 date_field 必须出现在传入的 columns 集合
    里，如果直接传数据集的 schema 列，会把所有绑定的 date_field 校验失败。
    这里的处理方式是：校验时把 "biz_date" 追加进传给 `_validate_semantic_metrics`
    的列集合（`columns + ["biz_date"]`），因为运行时的指标 anchor 是按
    collection-record 的 biz_date 过滤的，这一列在数据集运行时上下文里总是存在，
    只是不出现在 payload 的 schema_summary 里。绝不能因为它不在 payload 列里就
    拒绝这条绑定。
"""

from __future__ import annotations

import argparse
from typing import Any

from tools.data_sources import _validate_semantic_metrics

DEFAULT_FUYOU_COMPANY_ID = "00000000-0000-0000-0000-000000000001"

# biz_date 是采集记录层(collection-record)列，不是数据集 payload 字段，但对每个数据集
# 运行时总是存在。校验时必须追加它，否则所有绑定都会被 `_validate_semantic_metrics`
# 以 "date_field 缺失或不存在" 拒绝。详见模块顶部说明。
_RUNTIME_ONLY_DATE_FIELD = "biz_date"


def build_fuyou_bindings() -> dict[str, list[dict[str, Any]]]:
    return {
        # 中台交易明细: 店铺 COGS = 供货行的供货价(tax_sale_amount), 不是 tax_cost_amount。
        "ods_yxst_trd_order_di_o": [
            {
                "metric_code": "cogs",
                "field": "tax_sale_amount",
                "agg": "SUM",
                "row_filter": "order_type = '供货'",
                "date_field": "biz_date",
                "status": "manual_confirmed",
            },
        ],
        # 淘宝店铺订单: 收入 = 买家实付金额, 订单数 = COUNT。
        "taobao_sold_orders": [
            {
                "metric_code": "revenue",
                "field": "买家实付金额",
                "agg": "SUM",
                "row_filter": None,
                "date_field": "biz_date",
                "status": "manual_confirmed",
            },
            {
                "metric_code": "order_count",
                "field": "",
                "agg": "COUNT",
                "row_filter": None,
                "date_field": "biz_date",
                "status": "manual_confirmed",
            },
        ],
        # 拼多多订单: 收入 = 用户实付金额(元)。
        "pdd_orders": [
            {
                "metric_code": "revenue",
                "field": "用户实付金额(元)",
                "agg": "SUM",
                "row_filter": None,
                "date_field": "biz_date",
                "status": "manual_confirmed",
            },
            {
                "metric_code": "order_count",
                "field": "",
                "agg": "COUNT",
                "row_filter": None,
                "date_field": "biz_date",
                "status": "manual_confirmed",
            },
        ],
        # 京东订单: 收入 = 实付金额。
        "jd_orders": [
            {
                "metric_code": "revenue",
                "field": "实付金额",
                "agg": "SUM",
                "row_filter": None,
                "date_field": "biz_date",
                "status": "manual_confirmed",
            },
            {
                "metric_code": "order_count",
                "field": "",
                "agg": "COUNT",
                "row_filter": None,
                "date_field": "biz_date",
                "status": "manual_confirmed",
            },
        ],
    }


def _match_binding_key(dataset_name: str, columns: list[str]) -> str | None:
    """按数据集名/字段特征匹配到 build_fuyou_bindings 的 key。

    目前用字段特征签名匹配(各平台的收入字段名互不相同、足够区分)；dataset_name
    暂未参与判断，保留形参是为了将来按数据集名做二次校验/歧义消解时不用改调用方。
    """
    if "tax_sale_amount" in columns and "order_type" in columns:
        return "ods_yxst_trd_order_di_o"
    if "买家实付金额" in columns:
        return "taobao_sold_orders"
    if "用户实付金额(元)" in columns:
        return "pdd_orders"
    if "实付金额" in columns:
        return "jd_orders"
    return None


def plan_dataset_bindings(
    dataset_name: str,
    columns: list[str],
    existing_profile: dict[str, Any] | None,
) -> dict[str, Any]:
    """纯函数：为单个数据集计算「要落库的 semantic_profile + 校验结果」。

    不连库、不做 IO，方便单测；main() 只负责遍历数据集、调用这个函数、按
    --commit 决定是否真正写库。

    Returns:
        {
            "matched_key": 命中的 build_fuyou_bindings key，未命中为 None,
            "accepted_metrics": 本次通过校验、将被写入的 metric 绑定列表,
            "rejected": _validate_semantic_metrics 的拒绝原因列表,
            "profile": 合并后的 semantic_profile（未命中时原样返回 existing_profile 的拷贝，
                       不做任何修改）,
        }
    """
    existing_profile = dict(existing_profile or {})

    matched_key = _match_binding_key(dataset_name, columns)
    if matched_key is None:
        return {
            "matched_key": None,
            "accepted_metrics": [],
            "rejected": [],
            "profile": existing_profile,
        }

    candidate_metrics = build_fuyou_bindings()[matched_key]
    # biz_date 是运行时列而非 payload 列，见模块顶部说明。
    validation_columns = list(columns) + [_RUNTIME_ONLY_DATE_FIELD]
    accepted, rejected = _validate_semantic_metrics(candidate_metrics, validation_columns)

    # 合并：按 metric_code 覆盖，不影响其他已有 metric_code、不影响 profile 里的其他 key。
    existing_metrics = [m for m in existing_profile.get("metrics") or [] if isinstance(m, dict)]
    merged_by_code = {str(m.get("metric_code")): m for m in existing_metrics}
    for metric in accepted:
        merged_by_code[str(metric.get("metric_code"))] = metric

    merged_profile = dict(existing_profile)
    merged_profile["metrics"] = list(merged_by_code.values())

    return {
        "matched_key": matched_key,
        "accepted_metrics": accepted,
        "rejected": rejected,
        "profile": merged_profile,
    }


def main(commit: bool = False, company_id: str = DEFAULT_FUYOU_COMPANY_ID) -> None:
    # 延迟导入：main() 才需要连库，纯函数(build_fuyou_bindings/_match_binding_key/
    # plan_dataset_bindings)的单测不应该要求可用的数据库连接。
    from auth import db as auth_db
    from tools.data_sources import _extract_dataset_columns, _extract_semantic_profile

    datasets = auth_db.list_unified_data_source_datasets(
        company_id=company_id,
        only_published=True,
    )

    print(f"公司 {company_id} 下已发布数据集: {len(datasets)} 个")
    print(f"{'dataset_name':40s} {'matched_key':28s} {'accepted':8s} {'rejected'}")

    for dataset_row in datasets:
        dataset_name = str(dataset_row.get("dataset_name") or dataset_row.get("dataset_code") or "")
        columns = [col["name"] for col in _extract_dataset_columns(dataset_row, [])]
        existing_profile = _extract_semantic_profile(dataset_row)

        plan = plan_dataset_bindings(dataset_name, columns, existing_profile)
        if plan["matched_key"] is None:
            continue

        print(
            f"{dataset_name:40s} {plan['matched_key']:28s} "
            f"{len(plan['accepted_metrics']):<8d} {plan['rejected']}"
        )

        if not commit:
            continue
        if not plan["accepted_metrics"]:
            continue

        meta = dict(dataset_row.get("meta") or {})
        meta["semantic_profile"] = plan["profile"]
        auth_db.update_unified_data_source_dataset_meta(
            dataset_id=str(dataset_row.get("id")),
            meta=meta,
        )
        print(f"  -> 已写入 dataset_id={dataset_row.get('id')}")

    if not commit:
        print("\n(dry-run，未写库；加 --commit 落库)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", action="store_true", help="落库；缺省为 dry-run 只打印")
    parser.add_argument(
        "--company-id",
        default=DEFAULT_FUYOU_COMPANY_ID,
        help=f"目标公司 id（默认福游 {DEFAULT_FUYOU_COMPANY_ID}）",
    )
    args = parser.parse_args()
    main(commit=args.commit, company_id=args.company_id)
