"""平台语义模板：加载与签名匹配（纯函数，无 IO 副作用之外的逻辑）。

模板是产品内置的平台口径知识（git 版本化 JSON）。匹配按 payload 列名全等
比较（不能 substring：京东"实付金额"是淘宝"买家实付金额"的子串）。
中台/自建数据集不在平台模板范围内，永远返回 None。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "semantic_templates"


@lru_cache(maxsize=1)
def _load_raw() -> tuple[dict[str, Any], ...]:
    sections: list[dict[str, Any]] = []
    for path in sorted(TEMPLATE_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        platform = str(data.get("platform") or "")
        for section in data.get("sections") or []:
            item = dict(section)
            item["platform"] = platform
            sections.append(item)
    return tuple(sections)


def load_platform_templates() -> list[dict[str, Any]]:
    return [dict(s) for s in _load_raw()]


def match_template(dataset_name: str, columns: list[str]) -> dict[str, Any] | None:
    """按列名精确签名匹配模板段；未命中返回 None。dataset_name 暂未参与判断，
    保留形参为将来歧义消解，调用方不用改。"""
    column_set = set(columns or [])
    for section in load_platform_templates():
        any_column = section.get("match", {}).get("any_column") or []
        if any(col in column_set for col in any_column):
            return section
    return None


# biz_date 是采集记录层运行时列，不在 payload schema 中；_validate_semantic_metrics
# 内部对 date_field 放行该值，调用方不再需要（也不应该）把它追加进 columns 列表
# （与 TS RUNTIME_ONLY_DATE_FIELD 口径一致，此常量仅作跨语言对照文档 + 测试引用保留）。
RUNTIME_ONLY_DATE_FIELD = "biz_date"

_PROTECTED_SOURCES = {"manual_confirmed", "manual_updated"}


def _is_protected(item: dict[str, Any] | None) -> bool:
    if not isinstance(item, dict):
        return False
    return (
        str(item.get("status") or "") in _PROTECTED_SOURCES
        or str(item.get("source") or "") in _PROTECTED_SOURCES
    )


def apply_template_to_profile(
    profile: dict[str, Any],
    template: dict[str, Any],
    columns: list[str],
    validate,
) -> dict[str, Any]:
    """把模板段物化进 semantic_profile。纯函数：不落库、不读库。

    validate: tools.data_sources._validate_semantic_metrics 注入
              （签名 (metrics, columns) -> (accepted, rejected)）。
    """
    next_profile = dict(profile or {})
    stamp = {
        "source": "platform_template",
        "template_id": str(template.get("template_id") or ""),
        "template_version": int(template.get("template_version") or 0),
    }

    # --- metrics：按 metric_code 合并，manual_confirmed 保护 ---
    existing = [m for m in next_profile.get("metrics") or [] if isinstance(m, dict)]
    by_code = {str(m.get("metric_code")): m for m in existing}
    candidates = []
    for metric in template.get("metrics") or []:
        code = str(metric.get("metric_code"))
        if _is_protected(by_code.get(code)):
            continue
        candidates.append({**metric, **stamp, "status": "platform_template"})
    accepted, _rejected = validate(candidates, list(columns))
    for metric in accepted:
        by_code[str(metric.get("metric_code"))] = metric
    next_profile["metrics"] = list(by_code.values())

    # --- 提示性知识：date_semantics / status_filter，整体替换但保护人工项 ---
    for key in ("date_semantics", "status_filter"):
        value = template.get(key)
        if value is None:
            continue
        if _is_protected(next_profile.get(key)):
            continue
        next_profile[key] = {**value, **stamp}

    return next_profile
