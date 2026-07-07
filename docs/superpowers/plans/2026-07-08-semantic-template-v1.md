# 平台语义模板 V1（模板生效版）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 平台语义模板内置为产品数据，新客户平台数据集发布时自动获得可信口径，种子脚本退役。

**Architecture:** 模板为 git 版本化 JSON 文件（每平台一份），数据集发布/重扫经现有 `_apply_platform_semantic_profile_overrides` seam 物化进 `meta.semantic_profile`（per-item 来源标记，`manual_confirmed` 永不覆盖）。消费端（TS 渲染/anchor）只做增量扩展。`semantic_profile` 写入同步失效企业 AI 上下文缓存。

**Tech Stack:** Python (finance-mcp tools)、TypeScript (enterprise_ai_assistant, finance-web)、Vitest、pytest。

## Global Constraints

- 模板用 **JSON 而非 YAML**（finance-mcp 无 pyyaml 依赖，不为此加依赖；spec 中 yaml 字样按此落地）
- 模板只写**已验证的口径知识**：metrics 是计算口径（进 anchor 重算）；`date_semantics`/`status_filter` 是提示性知识（进上下文文案，不进指标计算）。没有把握的值宁可不写
- `manual_confirmed` 项在任何模板应用/重放中跳过，永不降级
- `biz_date` 是采集记录层运行时列（TS/Python 双侧例外已于 2026-07-08 对齐，常量：TS `RUNTIME_ONLY_DATE_FIELD`、Python 种子脚本 `_RUNTIME_ONLY_DATE_FIELD`）
- 语义写入后必须失效 `enterprise_ai_context_packs`（24h TTL 缓存踩坑记录见 spec）
- 每任务独立提交；测试先行

---

## File Structure

- Create: `finance-mcp/semantic_templates/taobao.json` / `pdd.json` / `jd.json` / `douyin.json` — 平台语义模板数据
- Create: `finance-mcp/tools/semantic_templates.py` — 模板加载、签名匹配、profile 合并（纯函数）
- Create: `finance-mcp/scripts/apply_semantic_templates.py` — 全量重放脚本（dry-run 默认）
- Delete: `finance-mcp/scripts/seed_fuyou_metric_bindings.py`（Task 5 退役）
- Modify: `finance-mcp/tools/data_sources.py` — seam 接线 + 缓存失效 + `_RUNTIME_ONLY_DATE_FIELD` 常量上移
- Modify: `finance-mcp/auth/db.py` — 新增 `invalidate_enterprise_ai_context_pack(company_id)`
- Create: `finance-mcp/tests/fixtures/semantic_binding_contract.json` — 跨语言契约夹具
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextTypes.ts` / `companyDataContextBuilder.ts` / `companyDataContextRenderer.ts` — date_semantics/status_filter 渲染 + 来源标签
- Create: `finance-web/src/components/dataConnections/DatasetCaliberSection.tsx` — 只读口径区块（独立文件，不再增肥 10k 行 Panel）
- Modify: `finance-web/src/components/DataConnectionsPanel.tsx` — 挂载口径区块

---

### Task 1: 模板文件与加载/匹配器

**Files:**
- Create: `finance-mcp/semantic_templates/taobao.json`、`pdd.json`、`jd.json`、`douyin.json`
- Create: `finance-mcp/tools/semantic_templates.py`
- Test: `finance-mcp/tests/test_semantic_templates.py`

**Interfaces:**
- Produces: `load_platform_templates() -> list[dict]`（全部模板段，含 `template_id`/`template_version`/`platform`/`match`/`metrics`/`date_semantics`/`status_filter`）
- Produces: `match_template(dataset_name: str, columns: list[str]) -> dict | None`（首个命中段；签名互斥，命中即返回）

- [ ] **Step 1: 写失败测试**

`finance-mcp/tests/test_semantic_templates.py`：

```python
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
```

- [ ] **Step 2: 运行确认失败**

```bash
cd /Users/kevin/workspace/financial-ai/finance-mcp
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_semantic_templates.py -q
```

Expected: FAIL（模块不存在）。

- [ ] **Step 3: 写模板数据文件**

`finance-mcp/semantic_templates/taobao.json`：

```json
{
  "platform": "taobao",
  "sections": [
    {
      "template_id": "taobao_order",
      "template_version": 1,
      "match": { "any_column": ["买家实付金额"] },
      "metrics": [
        { "metric_code": "revenue", "field": "买家实付金额", "agg": "SUM", "row_filter": null, "date_field": "biz_date" },
        { "metric_code": "order_count", "field": "", "agg": "COUNT", "row_filter": null, "date_field": "biz_date" }
      ],
      "status_filter": { "field": "订单状态", "invalid": ["交易关闭"], "note": "对账/有效单口径提示；收入指标默认全量行" },
      "date_semantics": null
    }
  ]
}
```

`finance-mcp/semantic_templates/pdd.json`：

```json
{
  "platform": "pdd",
  "sections": [
    {
      "template_id": "pdd_order",
      "template_version": 1,
      "match": { "any_column": ["用户实付金额(元)"] },
      "metrics": [
        { "metric_code": "revenue", "field": "用户实付金额(元)", "agg": "SUM", "row_filter": null, "date_field": "biz_date" },
        { "metric_code": "order_count", "field": "", "agg": "COUNT", "row_filter": null, "date_field": "biz_date" }
      ],
      "status_filter": null,
      "date_semantics": { "boundary_field": "订单成交时间", "settlement_lag": "T+14", "note": "取数按订单成交时间归属；结算约 T+14" }
    }
  ]
}
```

`finance-mcp/semantic_templates/jd.json`：

```json
{
  "platform": "jd",
  "sections": [
    {
      "template_id": "jd_order",
      "template_version": 1,
      "match": { "any_column": ["实付金额"] },
      "metrics": [
        { "metric_code": "revenue", "field": "实付金额", "agg": "SUM", "row_filter": null, "date_field": "biz_date" },
        { "metric_code": "order_count", "field": "", "agg": "COUNT", "row_filter": null, "date_field": "biz_date" }
      ],
      "status_filter": null,
      "date_semantics": { "boundary_field": null, "settlement_lag": "T+0", "note": "京东结算约 T+0" }
    }
  ]
}
```

`finance-mcp/semantic_templates/douyin.json`：

```json
{
  "platform": "douyin",
  "sections": [
    {
      "template_id": "douyin_order",
      "template_version": 1,
      "match": { "any_column": ["商家收入"] },
      "metrics": [
        { "metric_code": "revenue", "field": "商家收入", "agg": "SUM", "row_filter": null, "date_field": "biz_date" },
        { "metric_code": "order_count", "field": "", "agg": "COUNT", "row_filter": null, "date_field": "biz_date" }
      ],
      "status_filter": { "field": "订单状态", "invalid": [], "note": "完结状态因商品类型而异：电子卡=已使用、实物=已完成；提示性知识" },
      "date_semantics": { "boundary_field": null, "settlement_lag": "T+1~3", "note": "抖音结算约 T+1~3；商家收入字段带¥符号，指标清洗层已处理" }
    }
  ]
}
```

> 内容依据：福游实施已验证结论（收入字段=种子脚本同款并经 2026-07-08 生产 E2E 真值核对；结算时差/成交时间口径来自对账域记录）。匹配签名注意互斥性：京东`实付金额`是淘宝`买家实付金额`的子串——**匹配必须用全等列名比较，不能用 substring**（Step 4 实现）。淘宝段在京东段之前无关紧要，因为按列名精确匹配互不误伤。

- [ ] **Step 4: 实现加载/匹配器**

`finance-mcp/tools/semantic_templates.py`：

```python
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
```

- [ ] **Step 5: 运行测试确认通过**

```bash
cd /Users/kevin/workspace/financial-ai/finance-mcp
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_semantic_templates.py -q
```

Expected: PASS。

- [ ] **Step 6: 提交**

```bash
cd /Users/kevin/workspace/financial-ai
git add finance-mcp/semantic_templates finance-mcp/tools/semantic_templates.py finance-mcp/tests/test_semantic_templates.py
git commit -m "feat(finance-mcp): 平台语义模板数据与签名匹配器"
```

---

### Task 2: 模板→semantic_profile 合并应用（纯函数）

**Files:**
- Modify: `finance-mcp/tools/semantic_templates.py`（追加合并函数）
- Modify: `finance-mcp/tools/data_sources.py`（`_RUNTIME_ONLY_DATE_FIELD` 常量定义处，见 Step 3）
- Test: `finance-mcp/tests/test_semantic_templates.py`（追加）

**Interfaces:**
- Consumes: Task 1 的 `match_template`
- Produces: `apply_template_to_profile(profile: dict, template: dict, columns: list[str], validate) -> dict`
  - `validate` 参数为 `tools.data_sources._validate_semantic_metrics` 的注入（避免循环 import；调用方传入）
  - 返回新 profile：`metrics` 合并（manual_confirmed 保护）、`date_semantics`/`status_filter` 直写（同样保护）、每项带 `source="platform_template"` 与 `template_id`/`template_version`

- [ ] **Step 1: 写失败测试（追加到 test_semantic_templates.py）**

```python
from tools.semantic_templates import apply_template_to_profile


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


def test_apply_appends_runtime_date_column_for_validation():
    captured = {}
    def spy_validate(metrics, columns):
        captured["columns"] = list(columns)
        return list(metrics or []), []
    apply_template_to_profile({}, _taobao_template(), ["买家实付金额"], spy_validate)
    assert "biz_date" in captured["columns"]


def test_apply_preserves_unrelated_profile_keys():
    existing = {"fields": [{"raw_name": "订单编号"}], "business_name": "x"}
    profile = apply_template_to_profile(existing, _taobao_template(), ["买家实付金额"], _fake_validate)
    assert profile["fields"] == [{"raw_name": "订单编号"}]
    assert profile["business_name"] == "x"
```

- [ ] **Step 2: 运行确认失败**

```bash
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_semantic_templates.py -q
```

Expected: FAIL（`apply_template_to_profile` 不存在）。

- [ ] **Step 3: 实现合并函数（追加到 semantic_templates.py）**

```python
# biz_date 是采集记录层运行时列，不在 payload schema 中；校验时必须追加，
# 否则全部绑定被拒（与 TS RUNTIME_ONLY_DATE_FIELD、原种子脚本口径一致）。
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
    accepted, _rejected = validate(candidates, list(columns) + [RUNTIME_ONLY_DATE_FIELD])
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
```

- [ ] **Step 4: 运行测试确认通过**

```bash
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_semantic_templates.py -q
```

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
cd /Users/kevin/workspace/financial-ai
git add finance-mcp/tools/semantic_templates.py finance-mcp/tests/test_semantic_templates.py
git commit -m "feat(finance-mcp): 模板到语义档案的保护性合并"
```

---

### Task 3: 发布 seam 接线 + 上下文缓存失效

**Files:**
- Modify: `finance-mcp/tools/data_sources.py`
  - `_apply_platform_semantic_profile_overrides`（约 :1461，函数末尾接模板应用）
  - `_persist_dataset_semantic_profile`（约 :2941，成功后失效缓存）
- Modify: `finance-mcp/auth/db.py`（新增失效函数）
- Test: `finance-mcp/tests/test_semantic_template_publish_seam.py`

**Interfaces:**
- Consumes: Task 1/2 的 `match_template`、`apply_template_to_profile`
- Produces: `auth_db.invalidate_enterprise_ai_context_pack(company_id: str) -> int`（删除行数）
- 行为：任何数据集语义发布路径（4 个既有调用点全部经 `_apply_platform_semantic_profile_overrides`）自动叠加模板；`_persist_dataset_semantic_profile` 成功后失效该公司上下文缓存（失效失败只告警不阻断）

- [ ] **Step 1: 写失败测试**

`finance-mcp/tests/test_semantic_template_publish_seam.py`：

```python
from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

import tools.data_sources as ds


def _taobao_dataset_row():
    return {
        "id": "d-1",
        "company_id": "c-1",
        "dataset_name": "博宽服务专营店-店铺订单",
        "schema_summary": {"columns": [
            {"name": "订单编号"}, {"name": "买家实付金额"}, {"name": "订单状态"},
        ]},
        "meta": {},
    }


def test_overrides_seam_applies_platform_template():
    profile = ds._apply_platform_semantic_profile_overrides(
        dataset_row=_taobao_dataset_row(), profile={},
    )
    codes = {m["metric_code"] for m in profile.get("metrics") or []}
    assert codes == {"revenue", "order_count"}
    assert all(m["source"] == "platform_template" for m in profile["metrics"])


def test_overrides_seam_skips_unmatched_dataset():
    row = _taobao_dataset_row()
    row["dataset_name"] = "public.ods_yxst_trd_order_di_o"
    row["schema_summary"] = {"columns": [{"name": "tax_sale_amount"}, {"name": "order_type"}]}
    profile = ds._apply_platform_semantic_profile_overrides(dataset_row=row, profile={})
    assert not profile.get("metrics")


def test_persist_invalidates_context_pack(monkeypatch):
    calls = {}
    monkeypatch.setattr(ds.auth_db, "update_unified_data_source_dataset_meta",
                        lambda **kw: {"id": kw["dataset_id"]})
    monkeypatch.setattr(ds.auth_db, "invalidate_enterprise_ai_context_pack",
                        lambda company_id: calls.setdefault("company_id", company_id) or 1,
                        raising=False)
    ds._persist_dataset_semantic_profile(
        dataset_row=_taobao_dataset_row(),
        semantic_profile={"metrics": []},
    )
    assert calls["company_id"] == "c-1"


def test_persist_survives_invalidation_failure(monkeypatch):
    monkeypatch.setattr(ds.auth_db, "update_unified_data_source_dataset_meta",
                        lambda **kw: {"id": kw["dataset_id"]})
    def boom(company_id):
        raise RuntimeError("cache db down")
    monkeypatch.setattr(ds.auth_db, "invalidate_enterprise_ai_context_pack", boom, raising=False)
    updated = ds._persist_dataset_semantic_profile(
        dataset_row=_taobao_dataset_row(),
        semantic_profile={"metrics": []},
    )
    assert updated is not None  # 失效失败不阻断主流程
```

- [ ] **Step 2: 运行确认失败**

```bash
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_semantic_template_publish_seam.py -q
```

Expected: FAIL（模板未接线 / 失效函数不存在）。

- [ ] **Step 3: 实现 auth_db 失效函数**

在 `finance-mcp/auth/db.py` 末尾（其他 enterprise_ai 辅助函数附近若有则就近）追加：

```python
def invalidate_enterprise_ai_context_pack(company_id: str) -> int:
    """语义档案变更后失效企业 AI 公司上下文缓存（24h TTL 表）。

    返回删除行数。表可能不存在（未跑迁移的环境），调用方需自行兜底。
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM public.enterprise_ai_context_packs WHERE company_id = %s",
                (company_id,),
            )
            deleted = cur.rowcount
        conn.commit()
        return deleted
```

> 注意：照 `auth/db.py` 中相邻函数的连接/游标写法照搬（该文件已有统一的 `get_conn()` 模式，游标用法以文件内现状为准）。

- [ ] **Step 4: seam 接线**

`_apply_platform_semantic_profile_overrides`（tools/data_sources.py 约 :1461）——在函数 `return` 前追加模板应用（函数现有逻辑处理字段级 preset，模板叠加在其结果之上）：

```python
from tools.semantic_templates import apply_template_to_profile, match_template  # 文件顶部 import 区

    # --- 平台语义模板：计算口径与提示性知识（字段级 preset 之后叠加） ---
    columns = [col["name"] for col in _extract_dataset_columns(dataset_row, [])]
    template = match_template(
        _safe_text(dataset_row.get("dataset_name")) or _safe_text(dataset_row.get("dataset_code")),
        columns,
    )
    if template:
        next_profile = apply_template_to_profile(
            next_profile, template, columns, _validate_semantic_metrics,
        )
    return next_profile
```

（把函数原本的 `return next_profile` 替换为以上片段；原函数若中途 `return profile` 的早退分支保持不动。）

`_persist_dataset_semantic_profile`（约 :2941）——在 `update_unified_data_source_dataset_meta` 调用成功后、`return` 前追加：

```python
    updated = auth_db.update_unified_data_source_dataset_meta(
        dataset_id=dataset_id,
        meta=meta,
    )
    if updated:
        company_id = _safe_text(dataset_row.get("company_id"))
        if company_id:
            try:
                auth_db.invalidate_enterprise_ai_context_pack(company_id)
            except Exception as exc:  # 缓存失效失败不阻断语义发布
                logger.warning(f"invalidate enterprise ai context pack failed: {exc}")
    return updated
```

（按函数实际的返回变量名对齐；若原实现直接 `return auth_db.update...`，改为先赋值再按上述插入。）

- [ ] **Step 5: 运行本任务与全量 finance-mcp 测试**

```bash
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_semantic_template_publish_seam.py tests/test_semantic_templates.py -q
../finance-agents/data-agent/.venv/bin/python -m pytest tests/ -q
```

Expected: 全部 PASS（全量含既有 700+ 用例）。

- [ ] **Step 6: 提交**

```bash
cd /Users/kevin/workspace/financial-ai
git add finance-mcp/tools/data_sources.py finance-mcp/auth/db.py finance-mcp/tests/test_semantic_template_publish_seam.py
git commit -m "feat(finance-mcp): 发布seam自动应用平台模板并失效企业AI上下文缓存"
```

---

### Task 4: 全量重放脚本（种子脚本的通用替身）

**Files:**
- Create: `finance-mcp/scripts/apply_semantic_templates.py`
- Test: `finance-mcp/tests/test_apply_semantic_templates.py`

**Interfaces:**
- Consumes: Task 1/2 纯函数 + `auth_db.list_unified_data_source_datasets` / `update_unified_data_source_dataset_meta`（种子脚本同款）
- Produces: CLI `python -m scripts.apply_semantic_templates [--commit] [--company-id <uuid>]`，dry-run 默认打印命中表

- [ ] **Step 1: 写失败测试**

`finance-mcp/tests/test_apply_semantic_templates.py`：

```python
from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

from scripts.apply_semantic_templates import plan_dataset_template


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
```

- [ ] **Step 2: 运行确认失败**

```bash
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_apply_semantic_templates.py -q
```

Expected: FAIL（脚本不存在）。

- [ ] **Step 3: 实现脚本**

`finance-mcp/scripts/apply_semantic_templates.py`：

```python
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
```

- [ ] **Step 4: 运行测试确认通过**

```bash
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_apply_semantic_templates.py -q
```

Expected: PASS。

- [ ] **Step 5: 本地库真实 dry-run 冒烟**

```bash
../finance-agents/data-agent/.venv/bin/python -m scripts.apply_semantic_templates
```

Expected: 打印命中表（本地 38 个左右订单数据集命中四类 template_id），无异常。

- [ ] **Step 6: 提交**

```bash
cd /Users/kevin/workspace/financial-ai
git add finance-mcp/scripts/apply_semantic_templates.py finance-mcp/tests/test_apply_semantic_templates.py
git commit -m "feat(finance-mcp): 平台语义模板全量重放脚本(dry-run默认)"
```

---

### Task 5: 种子脚本退役

**Files:**
- Delete: `finance-mcp/scripts/seed_fuyou_metric_bindings.py`
- Delete: `finance-mcp/tests/test_seed_fuyou_metric_bindings.py`
- Modify: `finance-mcp/tests/test_apply_semantic_templates.py`（吸收种子测试中仍有价值的断言）

- [ ] **Step 1: 移植种子测试的存量断言**

把 `test_seed_fuyou_metric_bindings.py` 中「绑定能通过 `_validate_semantic_metrics`」的核心断言改写为模板版（追加到 `test_apply_semantic_templates.py`）：

```python
from tools.data_sources import _validate_semantic_metrics
from tools.semantic_templates import RUNTIME_ONLY_DATE_FIELD, load_platform_templates


def test_all_template_metrics_pass_python_validation():
    for section in load_platform_templates():
        metrics = section.get("metrics") or []
        match_cols = section["match"]["any_column"]
        ok, rejected = _validate_semantic_metrics(
            metrics, list(match_cols) + [RUNTIME_ONLY_DATE_FIELD],
        )
        assert not rejected, f"{section['template_id']}: {rejected}"
        assert len(ok) == len(metrics)
```

- [ ] **Step 2: 删除种子脚本与其测试**

```bash
cd /Users/kevin/workspace/financial-ai/finance-mcp
git rm scripts/seed_fuyou_metric_bindings.py tests/test_seed_fuyou_metric_bindings.py
```

- [ ] **Step 3: 全量运行**

```bash
../finance-agents/data-agent/.venv/bin/python -m pytest tests/ -q
```

Expected: 全部 PASS，无对种子脚本的残留引用（`grep -rn seed_fuyou finance-mcp` 应为空）。

- [ ] **Step 4: 提交**

```bash
cd /Users/kevin/workspace/financial-ai
git add -A finance-mcp/scripts finance-mcp/tests
git commit -m "chore(finance-mcp): 种子脚本退役,福游绑定改由模板重放器管理"
```

---

### Task 6: 跨语言绑定契约测试

**Files:**
- Create: `finance-mcp/tests/fixtures/semantic_binding_contract.json`
- Create: `finance-mcp/tests/test_semantic_binding_contract.py`
- Create: `finance-agents/enterprise_ai_assistant/tests/semanticBindingContract.test.ts`

**Interfaces:**
- 夹具 = 双方必须同判的绑定用例集（accept/reject + 理由），任何一侧改校验规则必须过双侧测试。防再现 2026-07-08 的 `biz_date` 双侧不一致事故。

- [ ] **Step 1: 写共享夹具**

`finance-mcp/tests/fixtures/semantic_binding_contract.json`：

```json
{
  "columns": ["买家实付金额", "订单状态", "tax_sale_amount", "order_type"],
  "cases": [
    { "name": "runtime_biz_date_accepted",
      "binding": { "metric_code": "revenue", "field": "买家实付金额", "agg": "SUM", "row_filter": null, "date_field": "biz_date", "status": "platform_template" },
      "expect": "accept" },
    { "name": "cogs_with_row_filter_accepted",
      "binding": { "metric_code": "cogs", "field": "tax_sale_amount", "agg": "SUM", "row_filter": "order_type = '供货'", "date_field": "biz_date", "status": "manual_confirmed" },
      "expect": "accept" },
    { "name": "count_without_field_accepted",
      "binding": { "metric_code": "order_count", "field": "", "agg": "COUNT", "row_filter": null, "date_field": "biz_date", "status": "platform_template" },
      "expect": "accept" },
    { "name": "unknown_metric_rejected",
      "binding": { "metric_code": "gross_profit", "field": "买家实付金额", "agg": "SUM", "row_filter": null, "date_field": "biz_date" },
      "expect": "reject" },
    { "name": "missing_field_rejected",
      "binding": { "metric_code": "revenue", "field": "不存在的列", "agg": "SUM", "row_filter": null, "date_field": "biz_date" },
      "expect": "reject" },
    { "name": "biz_date_as_sum_field_rejected",
      "binding": { "metric_code": "revenue", "field": "biz_date", "agg": "SUM", "row_filter": null, "date_field": "biz_date" },
      "expect": "reject" },
    { "name": "row_filter_ghost_column_rejected",
      "binding": { "metric_code": "revenue", "field": "买家实付金额", "agg": "SUM", "row_filter": "ghost = '1'", "date_field": "biz_date" },
      "expect": "reject" },
    { "name": "missing_date_field_rejected",
      "binding": { "metric_code": "revenue", "field": "买家实付金额", "agg": "SUM", "row_filter": null },
      "expect": "reject" }
  ]
}
```

- [ ] **Step 2: Python 侧契约测试**

`finance-mcp/tests/test_semantic_binding_contract.py`：

```python
from __future__ import annotations

import json
import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

from tools.data_sources import _validate_semantic_metrics
from tools.semantic_templates import RUNTIME_ONLY_DATE_FIELD

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "semantic_binding_contract.json").read_text(encoding="utf-8"))


def test_python_side_matches_contract():
    columns = list(FIXTURE["columns"]) + [RUNTIME_ONLY_DATE_FIELD]
    for case in FIXTURE["cases"]:
        ok, rejected = _validate_semantic_metrics([case["binding"]], columns)
        actual = "accept" if ok and not rejected else "reject"
        assert actual == case["expect"], f"{case['name']}: python={actual} 期望={case['expect']} ({rejected})"
```

> 注意：Python 侧以「显式追加 biz_date 列」表达运行时例外（现状约定）；TS 侧在 `validateBinding` 内部放行。两侧表达方式不同但判定必须一致——这正是本契约测试存在的目的。若 Python 侧后续把例外内化进 `_validate_semantic_metrics`，此处去掉追加即可，契约不变。

- [ ] **Step 3: TS 侧契约测试**

`finance-agents/enterprise_ai_assistant/tests/semanticBindingContract.test.ts`：

```ts
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import { validateBinding } from '../src/answerTrust/metricBindings.js';

const fixturePath = resolve(
  __dirname,
  '../../../finance-mcp/tests/fixtures/semantic_binding_contract.json',
);
const fixture = JSON.parse(readFileSync(fixturePath, 'utf-8')) as {
  columns: string[];
  cases: Array<{ name: string; binding: unknown; expect: 'accept' | 'reject' }>;
};

describe('semantic binding cross-language contract', () => {
  for (const c of fixture.cases) {
    it(c.name, () => {
      const result = validateBinding(c.binding, fixture.columns);
      const actual = result.ok ? 'accept' : 'reject';
      expect(actual, `ts=${actual} 期望=${c.expect}${result.ok ? '' : ` (${(result as { reason: string }).reason})`}`).toBe(c.expect);
    });
  }
});
```

- [ ] **Step 4: 双侧运行**

```bash
cd /Users/kevin/workspace/financial-ai/finance-mcp
../finance-agents/data-agent/.venv/bin/python -m pytest tests/test_semantic_binding_contract.py -q
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/semanticBindingContract.test.ts
```

Expected: 双侧全 PASS。若任一侧失败=双侧规则漂移，修规则而不是改夹具期望。

- [ ] **Step 5: 提交**

```bash
cd /Users/kevin/workspace/financial-ai
git add finance-mcp/tests/fixtures/semantic_binding_contract.json \
  finance-mcp/tests/test_semantic_binding_contract.py \
  finance-agents/enterprise_ai_assistant/tests/semanticBindingContract.test.ts
git commit -m "test: 指标绑定跨语言契约测试(钉死biz_date类双侧漂移)"
```

---

### Task 7: TS 上下文渲染提示性知识 + 来源标签

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextTypes.ts`（dataset 增加两个可选字段）
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextBuilder.ts`（提取）
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextRenderer.ts`（渲染 + 来源标签映射）
- Test: `finance-agents/enterprise_ai_assistant/tests/companyDataContextRenderer.test.ts`（追加）

**Interfaces:**
- Consumes: `meta.semantic_profile.date_semantics` / `status_filter`（Task 2 写入的 shape：`{...业务键, source, template_id, template_version}`）
- Produces: `CompanyDataContextDataset.dateSemantics?: { boundaryField: string | null; settlementLag: string | null; note: string }`；`statusFilter?: { field: string; invalid: string[]; valid: string[]; note: string }`
- 渲染规则：来源标签 `manual_confirmed→已人工确认`、`platform_template→平台默认口径`、其他→原样

- [ ] **Step 1: 写失败渲染测试（追加到 companyDataContextRenderer.test.ts）**

参照该文件既有用例的 dataset 构造方式（用其现成的构造 helper/字面量，补上新字段）：

```ts
  it('renders informational date semantics and status filter with source labels', () => {
    const markdown = renderCompanyDataContext(buildPack({
      datasets: [makeDataset({
        name: '搜卡数娱拼多多订单',
        metrics: [{
          metricCode: 'revenue', field: '用户实付金额(元)', agg: 'SUM',
          rowFilter: null, dateField: 'biz_date', status: 'platform_template',
        }],
        dateSemantics: { boundaryField: '订单成交时间', settlementLag: 'T+14', note: '取数按订单成交时间归属；结算约 T+14' },
        statusFilter: { field: '订单状态', invalid: ['交易关闭'], valid: [], note: '' },
      })],
    }));

    expect(markdown).toContain('revenue = SUM(用户实付金额(元))');
    expect(markdown).toContain('平台默认口径');           // 不再裸露 platform_template
    expect(markdown).toContain('账期口径: 按 订单成交时间 归属');
    expect(markdown).toContain('结算约 T+14');
    expect(markdown).toContain('有效行提示: 订单状态 剔除 交易关闭');
    expect(markdown).not.toContain('platform_template');
  });
```

（`buildPack`/`makeDataset` 为该测试文件里既有的构造方式——按文件现状对齐名字；若无 helper，则按邻近用例的完整字面量写法展开。）

- [ ] **Step 2: 运行确认失败**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/companyDataContextRenderer.test.ts
```

Expected: FAIL（新字段/文案不存在）。

- [ ] **Step 3: 类型与提取**

`companyDataContextTypes.ts` 的 `CompanyDataContextDataset` 追加：

```ts
  dateSemantics?: {
    boundaryField: string | null;
    settlementLag: string | null;
    note: string;
  };
  statusFilter?: {
    field: string;
    invalid: string[];
    valid: string[];
    note: string;
  };
```

`companyDataContextBuilder.ts` 的 dataset 构造处（`metrics: extractMetrics(...)` 附近）追加：

```ts
    dateSemantics: extractDateSemantics(semanticProfile),
    statusFilter: extractStatusFilter(semanticProfile),
```

同文件追加提取函数：

```ts
function extractDateSemantics(
  semanticProfile: Record<string, unknown>,
): { boundaryField: string | null; settlementLag: string | null; note: string } | undefined {
  const raw = semanticProfile.date_semantics;
  if (typeof raw !== 'object' || raw === null) return undefined;
  const r = raw as Record<string, unknown>;
  return {
    boundaryField: r.boundary_field == null ? null : String(r.boundary_field),
    settlementLag: r.settlement_lag == null ? null : String(r.settlement_lag),
    note: String(r.note ?? ''),
  };
}

function extractStatusFilter(
  semanticProfile: Record<string, unknown>,
): { field: string; invalid: string[]; valid: string[]; note: string } | undefined {
  const raw = semanticProfile.status_filter;
  if (typeof raw !== 'object' || raw === null) return undefined;
  const r = raw as Record<string, unknown>;
  const field = String(r.field ?? '');
  if (!field) return undefined;
  const toList = (v: unknown) => (Array.isArray(v) ? v.map(String).filter(Boolean) : []);
  return { field, invalid: toList(r.invalid), valid: toList(r.valid), note: String(r.note ?? '') };
}
```

- [ ] **Step 4: 渲染与来源标签**

`companyDataContextRenderer.ts` 可信口径段（`dataset.metrics` 渲染处，约 :125）：

1. 增加来源标签函数：

```ts
function sourceLabel(status: string): string {
  if (status === 'manual_confirmed') return '已人工确认';
  if (status === 'platform_template') return '平台默认口径';
  return status;
}
```

2. metrics 行渲染中把现有的裸 `status` 输出替换为 `sourceLabel(m.status)`。
3. metrics 渲染之后追加提示性知识行（有则渲染）：

```ts
  if (dataset.dateSemantics) {
    const ds = dataset.dateSemantics;
    const parts: string[] = [];
    if (ds.boundaryField) parts.push(`按 ${ds.boundaryField} 归属`);
    if (ds.settlementLag) parts.push(`结算约 ${ds.settlementLag}`);
    if (parts.length) lines.push(`- 账期口径: ${parts.join('；')}`);
  }
  if (dataset.statusFilter && dataset.statusFilter.invalid.length) {
    lines.push(`- 有效行提示: ${dataset.statusFilter.field} 剔除 ${dataset.statusFilter.invalid.join('、')}（对账/有效单口径，收入指标默认全量行）`);
  }
```

（`lines`/拼接方式按该文件现状对齐——渲染器已有行拼接结构，跟随其模式。）

- [ ] **Step 5: 运行渲染与全量测试**

```bash
npm test -- tests/companyDataContextRenderer.test.ts
npx tsc --noEmit && npm test
```

Expected: 全 PASS。

- [ ] **Step 6: 提交**

```bash
cd /Users/kevin/workspace/financial-ai
git add finance-agents/enterprise_ai_assistant/src/context finance-agents/enterprise_ai_assistant/tests/companyDataContextRenderer.test.ts
git commit -m "feat(enterprise-ai): 上下文渲染账期/状态提示知识与口径来源标签"
```

---

### Task 8: 配置页只读口径区块

**Files:**
- Create: `finance-web/src/components/dataConnections/DatasetCaliberSection.tsx`
- Modify: `finance-web/src/components/DataConnectionsPanel.tsx`（数据集详情语义区挂载；定位锚点：搜 `'语义已确认'` 徽标块，约 :7689，区块加在其下方）
- Test: `finance-web/tests/components/dataset-caliber-section.spec.tsx`

**Interfaces:**
- Consumes: 数据集详情接口已返回的 `semantic_profile`（`GET /api/data-sources/{sourceId}/datasets/{datasetId}` 响应内，字段名 `semantic_profile`；Panel 现有 detail state 中已携带——若 Panel 的 detail 类型未声明该字段，本任务补充类型声明而非新加请求）
- Produces: `<DatasetCaliberSection semanticProfile={...} />` 纯展示组件

- [ ] **Step 1: 写失败组件测试**

`finance-web/tests/components/dataset-caliber-section.spec.tsx`：

```tsx
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import DatasetCaliberSection from '../../src/components/dataConnections/DatasetCaliberSection';

describe('DatasetCaliberSection', () => {
  it('renders metrics with source badges and informational knowledge', () => {
    render(
      <DatasetCaliberSection
        semanticProfile={{
          metrics: [
            { metric_code: 'revenue', field: '用户实付金额(元)', agg: 'SUM', row_filter: null, date_field: 'biz_date', status: 'platform_template', template_version: 1 },
            { metric_code: 'cogs', field: 'tax_sale_amount', agg: 'SUM', row_filter: "order_type = '供货'", date_field: 'biz_date', status: 'manual_confirmed' },
          ],
          date_semantics: { boundary_field: '订单成交时间', settlement_lag: 'T+14', note: '' },
          status_filter: { field: '订单状态', invalid: ['交易关闭'], valid: [], note: '' },
        }}
      />,
    );

    expect(screen.getByText(/收入 = 用户实付金额\(元\) 求和/)).toBeInTheDocument();
    expect(screen.getByText('内置模板 v1')).toBeInTheDocument();
    expect(screen.getByText('已人工确认')).toBeInTheDocument();
    expect(screen.getByText(/成本 = tax_sale_amount 求和（仅 order_type = '供货' 行）/)).toBeInTheDocument();
    expect(screen.getByText(/按 订单成交时间 归属/)).toBeInTheDocument();
    expect(screen.getByText(/剔除 交易关闭/)).toBeInTheDocument();
  });

  it('renders empty state when no caliber exists', () => {
    render(<DatasetCaliberSection semanticProfile={{}} />);
    expect(screen.getByText(/暂无可信口径/)).toBeInTheDocument();
    expect(screen.getByText(/AI 不会用此数据集计算金额/)).toBeInTheDocument();
  });
});
```

- [ ] **Step 2: 运行确认失败**

```bash
cd /Users/kevin/workspace/financial-ai/finance-web
npx vitest run tests/components/dataset-caliber-section.spec.tsx
```

Expected: FAIL（组件不存在）。

- [ ] **Step 3: 实现组件**

`finance-web/src/components/dataConnections/DatasetCaliberSection.tsx`：

```tsx
const METRIC_LABELS: Record<string, string> = {
  revenue: '收入',
  cogs: '成本',
  order_count: '订单数',
};

const AGG_LABELS: Record<string, string> = {
  SUM: '求和',
  COUNT: '计数',
  COUNT_DISTINCT: '去重计数',
};

interface CaliberMetric {
  metric_code?: string;
  field?: string;
  agg?: string;
  row_filter?: string | null;
  status?: string;
  template_version?: number;
}

interface CaliberProfile {
  metrics?: CaliberMetric[];
  date_semantics?: { boundary_field?: string | null; settlement_lag?: string | null; note?: string } | null;
  status_filter?: { field?: string; invalid?: string[]; valid?: string[]; note?: string } | null;
}

function sourceBadge(metric: CaliberMetric): { text: string; className: string } {
  if (metric.status === 'manual_confirmed') {
    return { text: '已人工确认', className: 'bg-green-50 text-green-700 border-green-200' };
  }
  if (metric.status === 'platform_template') {
    return {
      text: `内置模板 v${metric.template_version ?? 1}`,
      className: 'bg-gray-50 text-gray-600 border-gray-200',
    };
  }
  return { text: metric.status || '未知来源', className: 'bg-yellow-50 text-yellow-700 border-yellow-200' };
}

function metricLine(metric: CaliberMetric): string {
  const label = METRIC_LABELS[metric.metric_code || ''] || metric.metric_code || '';
  const agg = AGG_LABELS[(metric.agg || 'SUM').toUpperCase()] || metric.agg || '';
  const base = metric.agg === 'COUNT' ? `${label} = 行${agg}` : `${label} = ${metric.field} ${agg}`;
  return metric.row_filter ? `${base}（仅 ${metric.row_filter} 行）` : base;
}

export default function DatasetCaliberSection({ semanticProfile }: { semanticProfile: CaliberProfile }) {
  const metrics = (semanticProfile.metrics || []).filter((m) => m && m.metric_code);
  const dateSemantics = semanticProfile.date_semantics;
  const statusFilter = semanticProfile.status_filter;
  const empty = metrics.length === 0 && !dateSemantics && !statusFilter;

  return (
    <div className="mt-3 rounded-lg border border-border bg-surface p-3 text-sm">
      <div className="font-medium text-text-primary mb-2">口径</div>
      {empty ? (
        <div className="text-text-muted">
          暂无可信口径——AI 不会用此数据集计算金额。
          <span className="ml-1">如需配置请联系我们。</span>
        </div>
      ) : (
        <ul className="space-y-1.5">
          {metrics.map((metric) => {
            const badge = sourceBadge(metric);
            return (
              <li key={metric.metric_code} className="flex items-center gap-2">
                <span className="text-text-primary">{metricLine(metric)}</span>
                <span className={`px-1.5 py-0.5 rounded border text-xs shrink-0 ${badge.className}`}>{badge.text}</span>
              </li>
            );
          })}
          {dateSemantics && (dateSemantics.boundary_field || dateSemantics.settlement_lag) && (
            <li className="text-text-secondary">
              账期口径:
              {dateSemantics.boundary_field ? ` 按 ${dateSemantics.boundary_field} 归属` : ''}
              {dateSemantics.settlement_lag ? `；结算约 ${dateSemantics.settlement_lag}` : ''}
            </li>
          )}
          {statusFilter && (statusFilter.invalid || []).length > 0 && (
            <li className="text-text-secondary">
              有效行提示: {statusFilter.field} 剔除 {(statusFilter.invalid || []).join('、')}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
```

- [ ] **Step 4: 挂载进 Panel**

`DataConnectionsPanel.tsx`：

1. 顶部 import：`import DatasetCaliberSection from './dataConnections/DatasetCaliberSection';`
2. 定位数据集详情的语义治理区（搜索字符串 `'语义已确认'`，约 :7689 的徽标块所在渲染分支），在该徽标块的父容器之后插入：

```tsx
<DatasetCaliberSection semanticProfile={(datasetDetail?.semantic_profile as never) || {}} />
```

（`datasetDetail` 为该分支现有的详情 state 变量名——以实际变量名为准；若 detail 类型未声明 `semantic_profile`，在其类型定义中补 `semantic_profile?: Record<string, unknown>`。）

- [ ] **Step 5: 运行前端测试与构建**

```bash
npx vitest run tests/components/dataset-caliber-section.spec.tsx
npx vitest run
npm run build
```

Expected: 全 PASS，构建成功。

- [ ] **Step 6: 提交**

```bash
cd /Users/kevin/workspace/financial-ai
git add finance-web/src/components/dataConnections/DatasetCaliberSection.tsx \
  finance-web/src/components/DataConnectionsPanel.tsx \
  finance-web/tests/components/dataset-caliber-section.spec.tsx
git commit -m "feat(finance-web): 数据集详情只读口径区块(来源徽标)"
```

---

### Task 9: 全量回归 + 本地 E2E 验证

**Files:** 无新代码（发现问题才改）。

- [ ] **Step 1: 三仓全量测试与构建**

```bash
cd /Users/kevin/workspace/financial-ai/finance-mcp
../finance-agents/data-agent/.venv/bin/python -m pytest tests/ -q
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npx tsc --noEmit && npm test && npm run build
cd /Users/kevin/workspace/financial-ai/finance-web
npx vitest run && npm run build
cd /Users/kevin/workspace/financial-ai && git diff --check
```

Expected: 全绿。

- [ ] **Step 2: 本地重放冒烟（模板真实生效）**

```bash
cd /Users/kevin/workspace/financial-ai/finance-mcp
../finance-agents/data-agent/.venv/bin/python -m scripts.apply_semantic_templates --commit
```

Expected: 本地订单数据集全部写入模板口径；输出「已失效上下文缓存」。

- [ ] **Step 3: 重启服务并验证上下文**

```bash
cd /Users/kevin/workspace/financial-ai
./START_ALL_SERVICES.sh
```

然后本地企业 AI 问一句「昨天收入多少」，检查会话 work 目录 `context.md`：

- 订单数据集口径行含「平台默认口径」标签
- 中台交易明细仍为「已人工确认」的 cogs 绑定
- 拼多多数据集含「账期口径: 按 订单成交时间 归属；结算约 T+14」

- [ ] **Step 4: 配置页人工核验**

浏览器打开数据连接页 → 任一拼多多订单数据集详情 → 「口径」区块显示指标（灰色「内置模板 v1」徽标）与账期口径行；一个无口径数据集（收支明细）显示「暂无可信口径」空态。

- [ ] **Step 5: 提交验证期间的修正（如有）并收尾**

```bash
git status --short   # 应只剩无关的在途工作
```

V1 完成判据（对照 spec）：新数据集发布自动获得模板口径；种子脚本已删除；契约测试双侧绿；配置页可见口径与来源。

---

## Spec Coverage Review

- 模板文件（JSON 版式说明见 Global Constraints）→ Task 1
- 模板应用器 + manual_confirmed 保护 + 来源标记 → Task 2
- 发布钩子自动生效 → Task 3
- 缓存失效 → Task 3
- 全量重放脚本（dry-run 默认）→ Task 4
- 种子脚本退役 → Task 5
- 跨语言 shape 契约测试 → Task 6
- 上下文渲染提示性知识与来源标签（"按平台默认口径"声明）→ Task 7
- 配置页只读展示 + 空态兜底 → Task 8
- E2E 验收（不跑脚本、新数据集自动口径）→ Task 9（发布 seam 路径）+ Task 3 单测
- V2 内容（确认交互/AI 建议/对话引导/店铺映射）→ 本计划不含，见 spec V2 章节
