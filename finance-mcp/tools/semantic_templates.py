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
