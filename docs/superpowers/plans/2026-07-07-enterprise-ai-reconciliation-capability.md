# Enterprise AI Reconciliation Capability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let Enterprise AI execute configured reconciliation schemes from chat for the user's requested date range, without using scheduled run plans or triggering collection.

**Architecture:** Add reconciliation as a first-class Enterprise AI capability beside readonly Q&A and file workbench. Enterprise AI exposes session-scoped internal recon tools to the agent; data-agent owns scheme-level readiness and execution; finance-mcp persists ad-hoc scheme runs with `trigger_type='enterprise_ai'` and no `plan_code`.

**Tech Stack:** TypeScript, Express, Vitest, Python, FastAPI, pytest, PostgreSQL migrations, existing MCP execution tools.

---

## File Structure

Create or modify these files only for this slice:

- Modify `finance-mcp/tools/execution_runs.py` to allow `enterprise_ai` as an execution run trigger.
- Modify `finance-mcp/auth/db.py` so the runtime schema guard upgrades the trigger constraint to include `enterprise_ai`.
- Create `finance-mcp/auth/migrations/055_execution_runs_trigger_type_enterprise_ai.sql` for durable schema migration.
- Create `finance-mcp/tests/test_execution_runs_enterprise_ai_trigger.py` to pin `enterprise_ai` persistence behavior.
- Create `finance-agents/data-agent/graphs/recon/scheme_execution_service.py` for scheme manifest, date range normalization, readiness, and range execution orchestration.
- Modify `finance-agents/data-agent/graphs/recon/auto_scheme_run/routers.py` so graph entry can receive `scheme_code` without `run_plan_code`.
- Modify `finance-agents/data-agent/graphs/recon/auto_scheme_run/nodes.py` so scheme-only runs synthesize an in-memory run plan from `execution_scheme` and skip run-plan validation.
- Modify `finance-agents/data-agent/graphs/recon/auto_run_api.py` to expose scheme-level manifest, readiness, and execution endpoints.
- Create `finance-agents/data-agent/tests/recon/test_scheme_execution_service.py` for service-level readiness and execution tests.
- Create `finance-agents/data-agent/tests/recon/test_scheme_execution_api.py` for API endpoint tests.
- Create `finance-agents/enterprise_ai_assistant/src/capabilities/types.ts` for generic capability contracts.
- Create `finance-agents/enterprise_ai_assistant/src/capabilities/registry.ts` for capability selection.
- Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/intent.ts` for conservative execution-intent classification and date extraction.
- Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/dataAgentClient.ts` for data-agent HTTP calls.
- Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/internalRoutes.ts` for session-token-protected `/internal/capabilities/recon/*` endpoints.
- Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/presentation.ts` for business-safe progress and final answer helpers.
- Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/runtime.ts` for the reconciliation capability runtime.
- Modify `finance-agents/enterprise_ai_assistant/src/internalServer.ts` to mount reconciliation internal routes.
- Modify `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts` to write `tools/recon.mjs` and reconciliation instructions.
- Modify `finance-agents/enterprise_ai_assistant/src/server.ts` to replace the deterministic run-plan shortcut with the capability registry.
- Keep `finance-agents/enterprise_ai_assistant/src/reconciliation/chatReconciliation.ts` and related tests only until the new path is green; then remove or quarantine imports so `server.ts` no longer calls it.
- Create or modify Enterprise AI tests under `finance-agents/enterprise_ai_assistant/tests/` for registry, internal routes, session context, runtime, and server behavior.

Do not touch browser collection playbooks or shared browser runner code in this plan. Collection is a producer of data readiness, not a side effect of chat reconciliation.

## Task 1: Persist Enterprise AI Ad-Hoc Scheme Runs

**Files:**
- Create: `finance-mcp/auth/migrations/055_execution_runs_trigger_type_enterprise_ai.sql`
- Modify: `finance-mcp/tools/execution_runs.py`
- Modify: `finance-mcp/auth/db.py`
- Create: `finance-mcp/tests/test_execution_runs_enterprise_ai_trigger.py`

- [ ] **Step 1: Write failing tests for trigger type and empty plan code**

Create `finance-mcp/tests/test_execution_runs_enterprise_ai_trigger.py`:

```python
from __future__ import annotations

from pathlib import Path

from tools import execution_runs


class FakeAuthDb:
    def __init__(self) -> None:
        self.created: dict | None = None

    def ensure_execution_run_trigger_types_schema(self) -> list[str]:
        return ["chat", "schedule", "api", "manual", "rerun", "enterprise_ai"]

    def get_execution_scheme(self, *, company_id: str, scheme_code: str) -> dict:
        assert company_id == "company_1"
        assert scheme_code == "scheme_bokuan_pdd"
        return {"scheme_code": scheme_code, "scheme_type": "recon"}

    def get_execution_run_plan(self, *, company_id: str, plan_code: str) -> dict | None:
        raise AssertionError("scheme-only Enterprise AI runs must not read execution_run_plan")

    def create_execution_run(self, **kwargs: object) -> dict:
        self.created = dict(kwargs)
        return {
            "id": "run_1",
            "run_code": "run_enterprise_ai_1",
            "scheme_code": kwargs["scheme_code"],
            "plan_code": kwargs["plan_code"],
            "trigger_type": kwargs["trigger_type"],
            "run_context_json": kwargs["run_context_json"],
        }


def test_execution_run_create_accepts_enterprise_ai_without_plan_code(monkeypatch) -> None:
    fake_db = FakeAuthDb()
    monkeypatch.setattr(execution_runs, "auth_db", fake_db)
    monkeypatch.setattr(
        execution_runs,
        "get_user_from_token",
        lambda token: {"company_id": "company_1", "id": "user_1"} if token == "token" else None,
    )

    result = execution_runs._run_create(
        {
            "auth_token": "token",
            "scheme_code": "scheme_bokuan_pdd",
            "scheme_type": "recon",
            "trigger_type": "enterprise_ai",
            "entry_mode": "dataset",
            "execution_status": "running",
            "run_context_json": {
                "source": "enterprise_ai_chat",
                "skip_collection": True,
                "date_range": {
                    "start": "2026-06-10",
                    "end_exclusive": "2026-06-11",
                },
            },
        }
    )

    assert result["success"] is True
    assert result["run"]["trigger_type"] == "enterprise_ai"
    assert result["run"]["plan_code"] is None
    assert fake_db.created is not None
    assert fake_db.created["plan_code"] is None
    assert fake_db.created["run_context_json"]["skip_collection"] is True


def test_enterprise_ai_trigger_migration_contains_full_allowed_set() -> None:
    sql = Path(
        "finance-mcp/auth/migrations/055_execution_runs_trigger_type_enterprise_ai.sql"
    ).read_text(encoding="utf-8")

    for trigger_type in ["chat", "schedule", "api", "manual", "rerun", "enterprise_ai"]:
        assert f"('{trigger_type}'::character varying)::text" in sql
```

- [ ] **Step 2: Run tests and verify they fail for the current code**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
source .venv/bin/activate
pytest finance-mcp/tests/test_execution_runs_enterprise_ai_trigger.py -v
```

Expected: the first test fails with `trigger_type 取值非法`, and the migration test fails because the migration file does not exist.

- [ ] **Step 3: Add migration for the database constraint**

Create `finance-mcp/auth/migrations/055_execution_runs_trigger_type_enterprise_ai.sql`:

```sql
ALTER TABLE public.execution_runs
    DROP CONSTRAINT IF EXISTS execution_runs_trigger_type_check;

ALTER TABLE public.execution_runs
    ADD CONSTRAINT execution_runs_trigger_type_check CHECK (
        (trigger_type)::text = ANY (
            ARRAY[
                ('chat'::character varying)::text,
                ('schedule'::character varying)::text,
                ('api'::character varying)::text,
                ('manual'::character varying)::text,
                ('rerun'::character varying)::text,
                ('enterprise_ai'::character varying)::text
            ]
        )
    );
```

- [ ] **Step 4: Allow `enterprise_ai` in the MCP tool layer**

In `finance-mcp/tools/execution_runs.py`, replace:

```python
_ALLOWED_TRIGGER_TYPES = {"chat", "schedule", "api", "manual", "rerun"}
```

with:

```python
_ALLOWED_TRIGGER_TYPES = {"chat", "schedule", "api", "manual", "rerun", "enterprise_ai"}
```

- [ ] **Step 5: Upgrade the runtime schema guard**

In `finance-mcp/auth/db.py`, change `ensure_execution_run_trigger_types_schema()` so it checks for `enterprise_ai` and applies the new migration. The complete function should be:

```python
def ensure_execution_run_trigger_types_schema() -> list[str]:
    """确保 execution_runs.trigger_type 允许手动、重试和 Enterprise AI 即时执行。"""
    constraint_def = _constraint_definition("execution_runs", "execution_runs_trigger_type_check")
    expected_types = ["chat", "schedule", "api", "manual", "rerun", "enterprise_ai"]
    if constraint_def and all(f"'{item}'" in constraint_def for item in expected_types):
        return expected_types

    migration_name = "055_execution_runs_trigger_type_enterprise_ai.sql"
    apply_migration_file(migration_name)
    applied_constraint_def = _constraint_definition("execution_runs", "execution_runs_trigger_type_check")
    if not applied_constraint_def or not all(f"'{item}'" in applied_constraint_def for item in expected_types):
        raise RuntimeError("execution_runs.trigger_type 约束升级失败，enterprise_ai 仍不可用")
    logger.info("execution_runs.trigger_type 约束已自动补齐: %s", migration_name)
    return expected_types
```

- [ ] **Step 6: Run persistence tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
source .venv/bin/activate
pytest finance-mcp/tests/test_execution_runs_enterprise_ai_trigger.py -v
```

Expected: both tests pass.

- [ ] **Step 7: Commit Task 1**

Run:

```bash
git add finance-mcp/tools/execution_runs.py finance-mcp/auth/db.py finance-mcp/auth/migrations/055_execution_runs_trigger_type_enterprise_ai.sql finance-mcp/tests/test_execution_runs_enterprise_ai_trigger.py
git commit -m "feat: allow enterprise ai reconciliation runs"
```

## Task 2: Add Data-Agent Scheme Manifest And Readiness Service

**Files:**
- Create: `finance-agents/data-agent/graphs/recon/scheme_execution_service.py`
- Modify: `finance-agents/data-agent/graphs/recon/auto_run_api.py`
- Create: `finance-agents/data-agent/tests/recon/test_scheme_execution_service.py`
- Create: `finance-agents/data-agent/tests/recon/test_scheme_execution_api.py`

- [ ] **Step 1: Write service tests for manifest and missing-data readiness**

Create `finance-agents/data-agent/tests/recon/test_scheme_execution_service.py`:

```python
from __future__ import annotations

import pytest

from graphs.recon import scheme_execution_service as service


@pytest.mark.asyncio
async def test_list_scheme_manifest_does_not_require_run_plans(monkeypatch) -> None:
    async def fake_scheme_list(auth_token: str, include_disabled: bool = True) -> dict:
        assert auth_token == "token"
        assert include_disabled is True
        return {
            "success": True,
            "schemes": [
                {
                    "scheme_code": "scheme_bokuan_pdd",
                    "scheme_name": "博宽拼多多订单账单对账",
                    "scheme_meta_json": {
                        "aliases": ["博宽", "拼多多", "博宽拼多多"],
                        "description": "订单与账单资金核对",
                    },
                    "dataset_bindings": [
                        {
                            "binding_scope": "execution_scheme",
                            "binding_code": "scheme_bokuan_pdd",
                            "role_code": "left",
                            "display_name": "博宽拼多多订单",
                            "dataset_id": "order_ds",
                            "dataset_code": "bokuan_order",
                            "query": {"date_field": "biz_date"},
                        },
                        {
                            "binding_scope": "execution_scheme",
                            "binding_code": "scheme_bokuan_pdd",
                            "role_code": "right",
                            "display_name": "博宽拼多多账单",
                            "dataset_id": "bill_ds",
                            "dataset_code": "bokuan_bill",
                            "query": {"date_field": "biz_date"},
                        },
                    ],
                }
            ],
        }

    monkeypatch.setattr(service, "execution_scheme_list", fake_scheme_list)

    manifest = await service.list_scheme_manifest(auth_token="token")

    assert manifest["success"] is True
    assert manifest["schemes"][0]["scheme_code"] == "scheme_bokuan_pdd"
    assert manifest["schemes"][0]["aliases"] == ["博宽", "拼多多", "博宽拼多多"]
    assert {item["side"] for item in manifest["schemes"][0]["sources"]} == {"left", "right"}


@pytest.mark.asyncio
async def test_check_scheme_readiness_reports_missing_side_dates(monkeypatch) -> None:
    async def fake_scheme_get(auth_token: str, scheme_code: str) -> dict:
        assert scheme_code == "scheme_bokuan_pdd"
        return {
            "success": True,
            "scheme": {
                "scheme_code": "scheme_bokuan_pdd",
                "scheme_name": "博宽拼多多订单账单对账",
                "dataset_bindings": [
                    {
                        "role_code": "left",
                        "display_name": "博宽拼多多订单",
                        "dataset_id": "order_ds",
                        "dataset_code": "bokuan_order",
                        "query": {"date_field": "biz_date"},
                    },
                    {
                        "role_code": "right",
                        "display_name": "博宽拼多多账单",
                        "dataset_id": "bill_ds",
                        "dataset_code": "bokuan_bill",
                        "query": {"date_field": "biz_date"},
                    },
                ],
            },
        }

    async def fake_available_dates(*, auth_token: str, binding: dict, date_range: dict) -> list[str]:
        assert auth_token == "token"
        assert date_range == {"start": "2026-06-10", "end_exclusive": "2026-06-12"}
        dataset_id = binding["dataset_id"]
        if dataset_id == "order_ds":
            return ["2026-06-11"]
        if dataset_id == "bill_ds":
            return ["2026-06-10", "2026-06-11"]
        return []

    monkeypatch.setattr(service, "execution_scheme_get", fake_scheme_get)
    monkeypatch.setattr(service, "_list_available_dates_for_binding", fake_available_dates)

    readiness = await service.check_scheme_readiness(
        auth_token="token",
        scheme_code="scheme_bokuan_pdd",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-12"},
    )

    assert readiness["success"] is True
    assert readiness["ready"] is False
    assert readiness["sides"][0]["side"] == "left"
    assert readiness["sides"][0]["missing_dates"] == ["2026-06-10"]
    assert readiness["sides"][1]["missing_dates"] == []
```

- [ ] **Step 2: Run service tests and verify missing module failure**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
source .venv/bin/activate
pytest finance-agents/data-agent/tests/recon/test_scheme_execution_service.py -v
```

Expected: fails because `graphs.recon.scheme_execution_service` does not exist.

- [ ] **Step 3: Implement the service with no collection side effects**

Create `finance-agents/data-agent/graphs/recon/scheme_execution_service.py`:

```python
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from tools.mcp_client import call_mcp_tool, data_source_list_collection_records


DateRange = dict[str, str]


async def execution_scheme_list(auth_token: str, include_disabled: bool = True) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_scheme_list",
        {"auth_token": auth_token, "include_disabled": include_disabled, "limit": 200, "offset": 0},
    )


async def execution_scheme_get(auth_token: str, scheme_code: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_scheme_get",
        {"auth_token": auth_token, "scheme_code": scheme_code},
    )


def _safe_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _parse_date(value: str, field_name: str) -> date:
    try:
        return datetime.strptime(str(value or "").strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"{field_name} 必须是 YYYY-MM-DD") from exc


def normalize_date_range(date_range: dict[str, Any]) -> DateRange:
    start = _parse_date(str(date_range.get("start") or ""), "start")
    end_exclusive = _parse_date(str(date_range.get("end_exclusive") or ""), "end_exclusive")
    if end_exclusive <= start:
        raise ValueError("end_exclusive 必须晚于 start")
    return {"start": start.isoformat(), "end_exclusive": end_exclusive.isoformat()}


def iter_dates(date_range: DateRange) -> list[str]:
    start = _parse_date(date_range["start"], "start")
    end_exclusive = _parse_date(date_range["end_exclusive"], "end_exclusive")
    current = start
    values: list[str] = []
    while current < end_exclusive:
        values.append(current.isoformat())
        current += timedelta(days=1)
    return values


def _scheme_bindings(scheme: dict[str, Any]) -> list[dict[str, Any]]:
    direct = [item for item in _safe_list(scheme.get("dataset_bindings")) if isinstance(item, dict)]
    if direct:
        return direct
    meta = _safe_dict(scheme.get("scheme_meta_json") or scheme.get("scheme_meta"))
    return [item for item in _safe_list(meta.get("dataset_bindings")) if isinstance(item, dict)]


def _binding_side(binding: dict[str, Any]) -> str:
    raw = _text(
        binding.get("side"),
        binding.get("role_code"),
        _safe_dict(binding.get("mapping_config")).get("side"),
    ).lower()
    if raw in {"left", "source", "order", "orders"}:
        return "left"
    if raw in {"right", "target", "bill", "settlement", "fund"}:
        return "right"
    return raw or "unknown"


def _binding_display_name(binding: dict[str, Any]) -> str:
    return _text(
        binding.get("display_name"),
        binding.get("dataset_name"),
        binding.get("source_name"),
        binding.get("dataset_code"),
        binding.get("dataset_id"),
        "未命名数据集",
    )


def _manifest_item(scheme: dict[str, Any]) -> dict[str, Any]:
    meta = _safe_dict(scheme.get("scheme_meta_json") or scheme.get("scheme_meta"))
    aliases = [str(item).strip() for item in _safe_list(meta.get("aliases")) if str(item).strip()]
    sources = []
    for binding in _scheme_bindings(scheme):
        query = _safe_dict(binding.get("query") or _safe_dict(binding.get("filter_config")).get("query"))
        sources.append(
            {
                "side": _binding_side(binding),
                "display_name": _binding_display_name(binding),
                "dataset_id": _text(binding.get("dataset_id")),
                "dataset_code": _text(binding.get("dataset_code")),
                "date_field": _text(query.get("date_field"), query.get("biz_date_field")),
            }
        )
    return {
        "scheme_code": _text(scheme.get("scheme_code")),
        "scheme_name": _text(scheme.get("scheme_name"), scheme.get("name"), scheme.get("scheme_code")),
        "aliases": aliases,
        "description": _text(meta.get("description"), scheme.get("description")),
        "sources": sources,
        "deleted": bool(scheme.get("deleted_at") or scheme.get("is_deleted")),
    }


async def list_scheme_manifest(auth_token: str) -> dict[str, Any]:
    result = await execution_scheme_list(auth_token, include_disabled=True)
    if not bool(result.get("success")):
        return {"success": False, "error": str(result.get("error") or "读取对账方案失败")}
    schemes = [_manifest_item(item) for item in _safe_list(result.get("schemes")) if isinstance(item, dict)]
    schemes = [item for item in schemes if item["scheme_code"] and not item["deleted"]]
    return {"success": True, "schemes": schemes}


async def _list_available_dates_for_binding(
    *,
    auth_token: str,
    binding: dict[str, Any],
    date_range: DateRange,
) -> list[str]:
    source_id = _text(binding.get("data_source_id"), binding.get("source_id"))
    dataset_id = _text(binding.get("dataset_id"))
    resource_key = _text(binding.get("resource_key"))
    if not source_id or not dataset_id:
        return []
    available_dates: list[str] = []
    for biz_date in iter_dates(date_range):
        result = await data_source_list_collection_records(
            auth_token,
            source_id,
            dataset_id=dataset_id,
            resource_key=resource_key,
            biz_date=biz_date,
            limit=1,
        )
        if bool(result.get("success")) and int(result.get("count") or 0) > 0:
            available_dates.append(biz_date)
    return available_dates


async def check_scheme_readiness(
    *,
    auth_token: str,
    scheme_code: str,
    date_range: dict[str, Any],
) -> dict[str, Any]:
    normalized_range = normalize_date_range(date_range)
    expected_dates = iter_dates(normalized_range)
    scheme_result = await execution_scheme_get(auth_token, scheme_code)
    if not bool(scheme_result.get("success")):
        return {"success": False, "error": str(scheme_result.get("error") or "对账方案不存在")}
    scheme = _safe_dict(scheme_result.get("scheme"))
    sides: list[dict[str, Any]] = []
    for binding in _scheme_bindings(scheme):
        dataset_id = _text(binding.get("dataset_id"))
        available_dates = await _list_available_dates_for_binding(
            auth_token=auth_token,
            binding=binding,
            date_range=normalized_range,
        )
        available_set = set(available_dates)
        missing_dates = [item for item in expected_dates if item not in available_set]
        sides.append(
            {
                "side": _binding_side(binding),
                "display_name": _binding_display_name(binding),
                "dataset_id": dataset_id,
                "missing_dates": missing_dates,
                "available_dates": available_dates,
                "latest_available_date": available_dates[-1] if available_dates else "",
            }
        )
    ready = bool(sides) and all(not item["missing_dates"] for item in sides)
    return {
        "success": True,
        "ready": ready,
        "scheme_code": scheme_code,
        "scheme_name": _text(scheme.get("scheme_name"), scheme.get("name"), scheme_code),
        "date_range": normalized_range,
        "as_of_ts": datetime.now(timezone.utc).isoformat(),
        "sides": sides,
    }
```

- [ ] **Step 4: Add FastAPI endpoints**

In `finance-agents/data-agent/graphs/recon/auto_run_api.py`, import the new service:

```python
from graphs.recon.scheme_execution_service import (
    check_scheme_readiness,
    list_scheme_manifest,
)
```

Add request models near the existing run request models:

```python
class SchemeDateRange(BaseModel):
    start: str
    end_exclusive: str


class SchemeReadinessRequest(BaseModel):
    date_range: SchemeDateRange
```

Add endpoints before `@router.get("/schemes/{scheme_id}")` so static routes are not captured by the path parameter:

```python
@router.get("/schemes/manifest")
async def list_reconciliation_scheme_manifest(
    authorization: Optional[str] = Header(None),
) -> dict[str, Any]:
    auth_token = _extract_auth_token(authorization)
    return await list_scheme_manifest(auth_token=auth_token)


@router.post("/schemes/{scheme_code}/readiness")
async def check_reconciliation_scheme_readiness(
    scheme_code: str,
    body: SchemeReadinessRequest,
    authorization: Optional[str] = Header(None),
) -> dict[str, Any]:
    auth_token = _extract_auth_token(authorization)
    return await check_scheme_readiness(
        auth_token=auth_token,
        scheme_code=scheme_code,
        date_range=body.date_range.model_dump(),
    )
```

- [ ] **Step 5: Write API tests**

Create `finance-agents/data-agent/tests/recon/test_scheme_execution_api.py`:

```python
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from graphs.recon import auto_run_api


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(auto_run_api.router)
    return TestClient(app)


def test_scheme_manifest_endpoint(monkeypatch) -> None:
    async def fake_manifest(auth_token: str) -> dict:
        assert auth_token == "token"
        return {
            "success": True,
            "schemes": [{"scheme_code": "scheme_bokuan_pdd", "scheme_name": "博宽拼多多订单账单对账"}],
        }

    monkeypatch.setattr(auto_run_api, "list_scheme_manifest", fake_manifest)

    response = _client().get("/recon/schemes/manifest", headers={"authorization": "Bearer token"})

    assert response.status_code == 200
    assert response.json()["schemes"][0]["scheme_code"] == "scheme_bokuan_pdd"


def test_scheme_readiness_endpoint(monkeypatch) -> None:
    async def fake_readiness(auth_token: str, scheme_code: str, date_range: dict) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_bokuan_pdd"
        assert date_range == {"start": "2026-06-10", "end_exclusive": "2026-06-11"}
        return {"success": True, "ready": True, "sides": []}

    monkeypatch.setattr(auto_run_api, "check_scheme_readiness", fake_readiness)

    response = _client().post(
        "/recon/schemes/scheme_bokuan_pdd/readiness",
        headers={"authorization": "Bearer token"},
        json={"date_range": {"start": "2026-06-10", "end_exclusive": "2026-06-11"}},
    )

    assert response.status_code == 200
    assert response.json()["ready"] is True
```

- [ ] **Step 6: Run data-agent service and API tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
source .venv/bin/activate
pytest finance-agents/data-agent/tests/recon/test_scheme_execution_service.py finance-agents/data-agent/tests/recon/test_scheme_execution_api.py -v
```

Expected: all tests pass.

- [ ] **Step 7: Commit Task 2**

Run:

```bash
git add finance-agents/data-agent/graphs/recon/scheme_execution_service.py finance-agents/data-agent/graphs/recon/auto_run_api.py finance-agents/data-agent/tests/recon/test_scheme_execution_service.py finance-agents/data-agent/tests/recon/test_scheme_execution_api.py
git commit -m "feat: expose scheme readiness for chat reconciliation"
```

## Task 3: Execute Schemes By Date Range Without Run Plans

**Files:**
- Modify: `finance-agents/data-agent/graphs/recon/scheme_execution_service.py`
- Modify: `finance-agents/data-agent/graphs/recon/auto_scheme_run/routers.py`
- Modify: `finance-agents/data-agent/graphs/recon/auto_scheme_run/nodes.py`
- Modify: `finance-agents/data-agent/graphs/recon/auto_run_api.py`
- Modify: `finance-agents/data-agent/tests/recon/test_scheme_execution_service.py`
- Create: `finance-agents/data-agent/tests/recon/test_auto_scheme_run_scheme_only.py`

- [ ] **Step 1: Add failing tests for scheme-only execution**

Append to `finance-agents/data-agent/tests/recon/test_scheme_execution_service.py`:

```python
@pytest.mark.asyncio
async def test_execute_scheme_range_checks_readiness_before_running(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_readiness(*, auth_token: str, scheme_code: str, date_range: dict) -> dict:
        calls.append("readiness")
        return {
            "success": True,
            "ready": False,
            "scheme_code": scheme_code,
            "date_range": date_range,
            "sides": [
                {
                    "side": "left",
                    "display_name": "博宽拼多多订单",
                    "missing_dates": ["2026-06-10"],
                    "available_dates": [],
                    "latest_available_date": "",
                }
            ],
        }

    async def fake_graph(**kwargs: object) -> dict:
        calls.append("graph")
        return {}

    monkeypatch.setattr(service, "check_scheme_readiness", fake_readiness)
    monkeypatch.setattr(service, "run_auto_scheme_run_graph", fake_graph)

    result = await service.execute_scheme_range(
        auth_token="token",
        scheme_code="scheme_bokuan_pdd",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-11"},
        trigger_mode="enterprise_ai",
        run_context={"source": "enterprise_ai_chat", "skip_collection": True},
    )

    assert result["success"] is False
    assert result["status"] == "data_incomplete"
    assert calls == ["readiness"]


@pytest.mark.asyncio
async def test_execute_scheme_range_runs_each_ready_date(monkeypatch) -> None:
    graph_calls: list[dict] = []

    async def fake_readiness(*, auth_token: str, scheme_code: str, date_range: dict) -> dict:
        return {"success": True, "ready": True, "date_range": date_range, "sides": []}

    async def fake_graph(**kwargs: object) -> dict:
        graph_calls.append(dict(kwargs))
        return {
            "recon_ctx": {
                "biz_date": kwargs["biz_date"],
                "scheme_code": kwargs["scheme_code"],
                "execution_run_record": {
                    "id": f"run_{kwargs['biz_date']}",
                    "execution_status": "success",
                    "anomaly_count": 0,
                    "recon_result_summary_json": {"diff_amount_total": "0"},
                },
            }
        }

    monkeypatch.setattr(service, "check_scheme_readiness", fake_readiness)
    monkeypatch.setattr(service, "run_auto_scheme_run_graph", fake_graph)

    result = await service.execute_scheme_range(
        auth_token="token",
        scheme_code="scheme_bokuan_pdd",
        date_range={"start": "2026-06-10", "end_exclusive": "2026-06-12"},
        trigger_mode="enterprise_ai",
        run_context={"source": "enterprise_ai_chat", "enterprise_ai_run_id": "chat_run_1"},
    )

    assert result["success"] is True
    assert result["status"] == "success"
    assert [call["biz_date"] for call in graph_calls] == ["2026-06-10", "2026-06-11"]
    assert all(call["scheme_code"] == "scheme_bokuan_pdd" for call in graph_calls)
    assert all(call["run_plan_code"] == "" for call in graph_calls)
    assert result["runs"][0]["run"]["id"] == "run_2026-06-10"
```

Create `finance-agents/data-agent/tests/recon/test_auto_scheme_run_scheme_only.py`:

```python
from __future__ import annotations

import pytest

from graphs.recon.auto_scheme_run import nodes


@pytest.mark.asyncio
async def test_load_run_plan_node_accepts_scheme_code_without_plan(monkeypatch) -> None:
    async def fake_call_mcp_tool(name: str, arguments: dict) -> dict:
        assert name == "execution_scheme_get"
        assert arguments["scheme_code"] == "scheme_bokuan_pdd"
        return {
            "success": True,
            "scheme": {
                "scheme_code": "scheme_bokuan_pdd",
                "scheme_name": "博宽拼多多订单账单对账",
                "scheme_type": "recon",
                "scheme_meta_json": {},
            },
        }

    monkeypatch.setattr(nodes, "call_mcp_tool", fake_call_mcp_tool)

    result = await nodes.load_run_plan_node(
        {
            "auth_token": "token",
            "recon_ctx": {
                "scheme_code": "scheme_bokuan_pdd",
                "biz_date": "2026-06-10",
                "run_context": {"trigger_type": "enterprise_ai", "skip_collection": True},
            },
        }
    )

    ctx = result["recon_ctx"]
    assert ctx["run_plan_code"] == ""
    assert ctx["run_plan"]["plan_code"] == ""
    assert ctx["run_plan"]["scheme_code"] == "scheme_bokuan_pdd"
    assert ctx["run_plan"]["is_enabled"] is True
```

- [ ] **Step 2: Run tests and verify they fail**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
source .venv/bin/activate
pytest finance-agents/data-agent/tests/recon/test_scheme_execution_service.py::test_execute_scheme_range_checks_readiness_before_running finance-agents/data-agent/tests/recon/test_scheme_execution_service.py::test_execute_scheme_range_runs_each_ready_date finance-agents/data-agent/tests/recon/test_auto_scheme_run_scheme_only.py -v
```

Expected: failures because `execute_scheme_range` does not exist and `load_run_plan_node` still requires `run_plan_code`.

- [ ] **Step 3: Add scheme-aware graph entry arguments**

In `finance-agents/data-agent/graphs/recon/auto_scheme_run/routers.py`, replace `run_auto_scheme_run_graph` with:

```python
async def run_auto_scheme_run_graph(
    *,
    auth_token: str,
    run_plan_code: str = "",
    scheme_code: str = "",
    biz_date: str = "",
    trigger_mode: str = "schedule",
    run_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    app = build_auto_scheme_run_graph().compile()
    initial_ctx: dict[str, Any] = {
        "run_plan_code": run_plan_code,
        "scheme_code": scheme_code,
        "biz_date": biz_date,
        "run_context": {
            **(dict(run_context) if isinstance(run_context, dict) else {}),
            "trigger_type": trigger_mode,
            "entry_mode": "dataset",
        },
    }
    output = await app.ainvoke(
        {
            "messages": [],
            "auth_token": auth_token,
            "recon_ctx": initial_ctx,
        }
    )
    return dict(output) if isinstance(output, dict) else {}
```

- [ ] **Step 4: Let graph load a synthetic run plan from scheme code**

In `finance-agents/data-agent/graphs/recon/auto_scheme_run/nodes.py`, add this helper above `load_run_plan_node`:

```python
async def _load_scheme_only_run_plan(
    *,
    auth_token: str,
    scheme_code: str,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    scheme_result = await call_mcp_tool(
        "execution_scheme_get",
        {"auth_token": auth_token, "scheme_code": scheme_code},
    )
    if not bool(scheme_result.get("success")):
        return {}, None
    scheme = _safe_dict(scheme_result.get("scheme"))
    run_plan = {
        "plan_code": "",
        "plan_name": str(scheme.get("scheme_name") or scheme.get("name") or scheme_code),
        "scheme_code": scheme_code,
        "schedule_type": "manual_trigger",
        "schedule_expr": "",
        "biz_date_offset": "same_day",
        "is_enabled": True,
        "input_bindings_json": [],
        "channel_config_id": "",
        "owner_mapping_json": {},
    }
    return run_plan, scheme
```

Then replace the first missing-plan branch in `load_run_plan_node` with:

```python
    if not run_plan_code:
        scheme_code = str(ctx.get("scheme_code") or "").strip()
        if scheme_code:
            run_plan, scheme = await _load_scheme_only_run_plan(
                auth_token=auth_token,
                scheme_code=scheme_code,
            )
            if run_plan:
                ctx["run_plan_code"] = ""
                ctx["run_plan"] = run_plan
                ctx["scheme_code"] = scheme_code
                if scheme:
                    ctx["scheme"] = scheme
                return {"recon_ctx": ctx}
        ctx["failed_stage"] = "config"
        ctx["failed_reason"] = "缺少 scheme_code"
        return {"recon_ctx": ctx}
```

- [ ] **Step 5: Skip run-plan disabled validation for scheme-only runs**

In `validate_run_plan_node`, replace the disabled check with:

```python
    if str(run_plan.get("plan_code") or "").strip() and run_plan.get("is_enabled") is False:
        ctx["failed_stage"] = "config"
        ctx["failed_reason"] = "运行计划已停用"
        return {"recon_ctx": ctx}
```

This preserves scheduler behavior while making Enterprise AI independent of run-plan enablement.

- [ ] **Step 6: Add range execution service**

Append to `finance-agents/data-agent/graphs/recon/scheme_execution_service.py`:

```python
from graphs.recon.auto_scheme_run import run_auto_scheme_run_graph


def _run_success(ctx: dict[str, Any]) -> bool:
    run = _safe_dict(ctx.get("execution_run_record"))
    status = _text(run.get("execution_status"), ctx.get("execution_status"))
    failed_stage = _text(ctx.get("failed_stage"), run.get("failed_stage"))
    return status == "success" and not failed_stage


def _business_safe_failure_reason(reason: str) -> str:
    blocked_phrases = ["自动采集", "浏览器采集任务已创建", "队列", "run_plan_code", "execution_run_plan"]
    if any(item in reason for item in blocked_phrases):
        return "请求时间范围内的数据不完整，未执行对账。本次不会发起采集。"
    return reason or "对账执行失败"


async def execute_scheme_range(
    *,
    auth_token: str,
    scheme_code: str,
    date_range: dict[str, Any],
    trigger_mode: str = "enterprise_ai",
    run_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_range = normalize_date_range(date_range)
    readiness = await check_scheme_readiness(
        auth_token=auth_token,
        scheme_code=scheme_code,
        date_range=normalized_range,
    )
    if not bool(readiness.get("success")):
        return readiness
    if not bool(readiness.get("ready")):
        return {
            "success": False,
            "status": "data_incomplete",
            "error": "请求时间范围内的数据不完整，未执行对账",
            "readiness": readiness,
        }

    base_context = {
        **(dict(run_context) if isinstance(run_context, dict) else {}),
        "source": "enterprise_ai_chat",
        "skip_collection": True,
        "collection_policy": "skip",
        "date_range": normalized_range,
        "coverage": readiness,
    }
    runs: list[dict[str, Any]] = []
    for biz_date in iter_dates(normalized_range):
        graph_output = await run_auto_scheme_run_graph(
            auth_token=auth_token,
            run_plan_code="",
            scheme_code=scheme_code,
            biz_date=biz_date,
            trigger_mode=trigger_mode,
            run_context={**base_context, "biz_date": biz_date},
        )
        ctx = _safe_dict(graph_output.get("recon_ctx"))
        run = _safe_dict(ctx.get("execution_run_record"))
        runs.append(
            {
                "biz_date": biz_date,
                "success": _run_success(ctx),
                "failed_stage": _text(ctx.get("failed_stage"), run.get("failed_stage")),
                "failed_reason": _business_safe_failure_reason(_text(ctx.get("failed_reason"), run.get("failed_reason"))),
                "run": run,
                "summary": _safe_dict(run.get("recon_result_summary_json") or ctx.get("recon_result_summary_json")),
            }
        )

    success = all(item["success"] for item in runs)
    failed = [item for item in runs if not item["success"]]
    return {
        "success": success,
        "status": "success" if success else "failed",
        "scheme_code": scheme_code,
        "date_range": normalized_range,
        "readiness": readiness,
        "runs": runs,
        "error": "" if success else "部分日期对账未完成",
        "failed_runs": failed,
        "as_of_ts": datetime.now(timezone.utc).isoformat(),
    }
```

- [ ] **Step 7: Add data-agent execution endpoint**

In `finance-agents/data-agent/graphs/recon/auto_run_api.py`, extend imports:

```python
from graphs.recon.scheme_execution_service import (
    check_scheme_readiness,
    execute_scheme_range,
    list_scheme_manifest,
)
```

Add model:

```python
class SchemeRunRequest(BaseModel):
    date_range: SchemeDateRange
    trigger_mode: str = "enterprise_ai"
    run_context: dict[str, Any] = Field(default_factory=dict)
```

Add endpoint next to the readiness endpoint:

```python
@router.post("/schemes/{scheme_code}/run")
async def run_reconciliation_scheme(
    scheme_code: str,
    body: SchemeRunRequest,
    authorization: Optional[str] = Header(None),
) -> dict[str, Any]:
    auth_token = _extract_auth_token(authorization)
    return await execute_scheme_range(
        auth_token=auth_token,
        scheme_code=scheme_code,
        date_range=body.date_range.model_dump(),
        trigger_mode=body.trigger_mode,
        run_context=body.run_context,
    )
```

- [ ] **Step 8: Add API test for run endpoint**

Append to `finance-agents/data-agent/tests/recon/test_scheme_execution_api.py`:

```python
def test_scheme_run_endpoint(monkeypatch) -> None:
    async def fake_execute(auth_token: str, scheme_code: str, date_range: dict, trigger_mode: str, run_context: dict) -> dict:
        assert auth_token == "token"
        assert scheme_code == "scheme_bokuan_pdd"
        assert trigger_mode == "enterprise_ai"
        assert run_context["source"] == "enterprise_ai_chat"
        return {"success": True, "status": "success", "runs": []}

    monkeypatch.setattr(auto_run_api, "execute_scheme_range", fake_execute)

    response = _client().post(
        "/recon/schemes/scheme_bokuan_pdd/run",
        headers={"authorization": "Bearer token"},
        json={
            "date_range": {"start": "2026-06-10", "end_exclusive": "2026-06-11"},
            "trigger_mode": "enterprise_ai",
            "run_context": {"source": "enterprise_ai_chat"},
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "success"
```

- [ ] **Step 9: Run scheme execution tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
source .venv/bin/activate
pytest finance-agents/data-agent/tests/recon/test_scheme_execution_service.py finance-agents/data-agent/tests/recon/test_auto_scheme_run_scheme_only.py finance-agents/data-agent/tests/recon/test_scheme_execution_api.py -v
```

Expected: all tests pass.

- [ ] **Step 10: Commit Task 3**

Run:

```bash
git add finance-agents/data-agent/graphs/recon/scheme_execution_service.py finance-agents/data-agent/graphs/recon/auto_scheme_run/routers.py finance-agents/data-agent/graphs/recon/auto_scheme_run/nodes.py finance-agents/data-agent/graphs/recon/auto_run_api.py finance-agents/data-agent/tests/recon/test_scheme_execution_service.py finance-agents/data-agent/tests/recon/test_auto_scheme_run_scheme_only.py finance-agents/data-agent/tests/recon/test_scheme_execution_api.py
git commit -m "feat: execute reconciliation schemes from date ranges"
```

## Task 4: Add Enterprise AI Internal Reconciliation Tools

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/dataAgentClient.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/internalRoutes.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/internalServer.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/index.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/reconInternalRoutes.test.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/reconSessionContext.test.ts`

- [ ] **Step 1: Write failing tests for internal routes**

Create `finance-agents/enterprise_ai_assistant/tests/reconInternalRoutes.test.ts`:

```typescript
import express from 'express';
import request from 'supertest';
import { describe, expect, it, vi } from 'vitest';

import { mountReconciliationInternalRoutes } from '../src/capabilities/reconciliation/internalRoutes.js';

describe('reconciliation internal routes', () => {
  it('requires a valid session token and forwards company-scoped scheme run requests', async () => {
    const client = {
      listSchemes: vi.fn(),
      checkReadiness: vi.fn(),
      runScheme: vi.fn().mockResolvedValue({ success: true, status: 'success', runs: [] }),
      getRun: vi.fn(),
    };
    const app = express();
    app.use(express.json());
    mountReconciliationInternalRoutes(app, {
      client,
      verifySessionToken: async ({ sessionId, token }) => (
        sessionId === 'session_1' && token === 'token'
          ? { id: 'session_1', companyId: 'company_1', workDir: '/tmp/work' }
          : null
      ),
    });

    const response = await request(app)
      .post('/internal/capabilities/recon/run-scheme')
      .set('authorization', 'Bearer token')
      .send({
        session_id: 'session_1',
        run_id: 'chat_run_1',
        scheme_code: 'scheme_bokuan_pdd',
        date_range: { start: '2026-06-10', end_exclusive: '2026-06-11' },
        question: '将博宽拼多多店铺6-10订单与账单进行对账',
      });

    expect(response.status).toBe(200);
    expect(response.body.success).toBe(true);
    expect(client.runScheme).toHaveBeenCalledWith({
      companyId: 'company_1',
      schemeCode: 'scheme_bokuan_pdd',
      dateRange: { start: '2026-06-10', endExclusive: '2026-06-11' },
      runContext: {
        source: 'enterprise_ai_chat',
        skip_collection: true,
        collection_policy: 'skip',
        question: '将博宽拼多多店铺6-10订单与账单进行对账',
        enterprise_ai_session_id: 'session_1',
        enterprise_ai_run_id: 'chat_run_1',
      },
    });
  });

  it('rejects invalid session tokens', async () => {
    const app = express();
    app.use(express.json());
    mountReconciliationInternalRoutes(app, {
      client: {
        listSchemes: vi.fn(),
        checkReadiness: vi.fn(),
        runScheme: vi.fn(),
        getRun: vi.fn(),
      },
      verifySessionToken: async () => null,
    });

    const response = await request(app)
      .post('/internal/capabilities/recon/check-readiness')
      .set('authorization', 'Bearer bad')
      .send({
        session_id: 'session_1',
        scheme_code: 'scheme_bokuan_pdd',
        date_range: { start: '2026-06-10', end_exclusive: '2026-06-11' },
      });

    expect(response.status).toBe(401);
  });
});
```

- [ ] **Step 2: Run the route test and verify missing module failure**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- reconInternalRoutes.test.ts
```

Expected: fails because the internal route module does not exist.

- [ ] **Step 3: Implement the data-agent client**

Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/dataAgentClient.ts`:

```typescript
export interface ReconDateRange {
  start: string;
  endExclusive: string;
}

export interface ReconClientRunInput {
  companyId: string;
  schemeCode: string;
  dateRange: ReconDateRange;
  runContext: Record<string, unknown>;
}

export interface ReconClientReadinessInput {
  companyId: string;
  schemeCode: string;
  dateRange: ReconDateRange;
}

export interface ReconDataAgentClient {
  listSchemes(input: { companyId: string }): Promise<Record<string, unknown>>;
  checkReadiness(input: ReconClientReadinessInput): Promise<Record<string, unknown>>;
  runScheme(input: ReconClientRunInput): Promise<Record<string, unknown>>;
  getRun(input: { companyId: string; runId: string }): Promise<Record<string, unknown>>;
}

export function createReconDataAgentClient(input: {
  baseUrl: string;
  authTokenProvider: (companyId: string) => Promise<string>;
  fetchImpl?: typeof fetch;
}): ReconDataAgentClient {
  const fetchImpl = input.fetchImpl ?? fetch;

  async function call(path: string, companyId: string, init: RequestInit = {}): Promise<Record<string, unknown>> {
    const token = await input.authTokenProvider(companyId);
    const response = await fetchImpl(`${input.baseUrl}${path}`, {
      ...init,
      headers: {
        'content-type': 'application/json',
        authorization: `Bearer ${token}`,
        ...(init.headers || {}),
      },
    });
    const data = await response.json() as Record<string, unknown>;
    if (!response.ok || data.success === false) {
      throw new Error(String(data.error || '对账服务调用失败'));
    }
    return data;
  }

  return {
    listSchemes: ({ companyId }) => call('/recon/schemes/manifest', companyId),
    checkReadiness: ({ companyId, schemeCode, dateRange }) => call(
      `/recon/schemes/${encodeURIComponent(schemeCode)}/readiness`,
      companyId,
      {
        method: 'POST',
        body: JSON.stringify({
          date_range: {
            start: dateRange.start,
            end_exclusive: dateRange.endExclusive,
          },
        }),
      },
    ),
    runScheme: ({ companyId, schemeCode, dateRange, runContext }) => call(
      `/recon/schemes/${encodeURIComponent(schemeCode)}/run`,
      companyId,
      {
        method: 'POST',
        body: JSON.stringify({
          date_range: {
            start: dateRange.start,
            end_exclusive: dateRange.endExclusive,
          },
          trigger_mode: 'enterprise_ai',
          run_context: runContext,
        }),
      },
    ),
    getRun: ({ companyId, runId }) => call(
      `/recon/runs/${encodeURIComponent(runId)}`,
      companyId,
    ),
  };
}
```

- [ ] **Step 4: Implement internal routes**

Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/internalRoutes.ts`:

```typescript
import type express from 'express';
import { z } from 'zod';

import type { ReconDataAgentClient } from './dataAgentClient.js';

interface SessionAuthResult {
  id: string;
  companyId: string;
  workDir: string;
}

export interface ReconciliationInternalRouteDeps {
  client: ReconDataAgentClient;
  verifySessionToken(input: { sessionId: string; token: string }): Promise<SessionAuthResult | null>;
}

const dateRangeSchema = z.object({
  start: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  end_exclusive: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
});

const sessionSchema = z.object({
  session_id: z.string().min(1),
});

const schemeSchema = sessionSchema.extend({
  scheme_code: z.string().min(1),
  date_range: dateRangeSchema,
});

const runSchemeSchema = schemeSchema.extend({
  run_id: z.string().min(1),
  question: z.string().optional().default(''),
});

function extractBearerToken(header: string | undefined): string {
  const match = /^Bearer\s+(.+)$/i.exec(header || '');
  return match ? match[1].trim() : '';
}

function toDateRange(value: z.infer<typeof dateRangeSchema>) {
  return { start: value.start, endExclusive: value.end_exclusive };
}

async function authorize(
  deps: ReconciliationInternalRouteDeps,
  req: express.Request,
  sessionId: string,
): Promise<SessionAuthResult | null> {
  const token = extractBearerToken(req.header('authorization'));
  if (!token) {
    return null;
  }
  return deps.verifySessionToken({ sessionId, token });
}

export function mountReconciliationInternalRoutes(
  app: express.Express,
  deps: ReconciliationInternalRouteDeps,
): void {
  app.get('/internal/capabilities/recon/schemes', async (req, res) => {
    const parsed = sessionSchema.safeParse(req.query);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '对账方案请求格式不正确' });
      return;
    }
    const session = await authorize(deps, req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    const result = await deps.client.listSchemes({ companyId: session.companyId });
    res.json(result);
  });

  app.post('/internal/capabilities/recon/check-readiness', async (req, res) => {
    const parsed = schemeSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '对账数据检查请求格式不正确' });
      return;
    }
    const session = await authorize(deps, req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    const result = await deps.client.checkReadiness({
      companyId: session.companyId,
      schemeCode: parsed.data.scheme_code,
      dateRange: toDateRange(parsed.data.date_range),
    });
    res.json(result);
  });

  app.post('/internal/capabilities/recon/run-scheme', async (req, res) => {
    const parsed = runSchemeSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '对账执行请求格式不正确' });
      return;
    }
    const session = await authorize(deps, req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    const result = await deps.client.runScheme({
      companyId: session.companyId,
      schemeCode: parsed.data.scheme_code,
      dateRange: toDateRange(parsed.data.date_range),
      runContext: {
        source: 'enterprise_ai_chat',
        skip_collection: true,
        collection_policy: 'skip',
        question: parsed.data.question,
        enterprise_ai_session_id: parsed.data.session_id,
        enterprise_ai_run_id: parsed.data.run_id,
      },
    });
    res.json(result);
  });

  app.get('/internal/capabilities/recon/runs/:run_id', async (req, res) => {
    const parsed = sessionSchema.safeParse(req.query);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '对账运行查询请求格式不正确' });
      return;
    }
    const session = await authorize(deps, req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    const result = await deps.client.getRun({
      companyId: session.companyId,
      runId: String(req.params.run_id || ''),
    });
    res.json(result);
  });
}
```

- [ ] **Step 5: Wire internal routes into `createInternalServer`**

In `finance-agents/enterprise_ai_assistant/src/internalServer.ts`, add import:

```typescript
import {
  mountReconciliationInternalRoutes,
  type ReconciliationInternalRouteDeps,
} from './capabilities/reconciliation/internalRoutes.js';
```

Extend `InternalServerDeps`:

```typescript
  reconciliation?: ReconciliationInternalRouteDeps['client'];
```

Inside `createInternalServer`, after `authorize` is declared and before file routes:

```typescript
  if (deps.reconciliation) {
    mountReconciliationInternalRoutes(app, {
      client: deps.reconciliation,
      verifySessionToken: deps.verifySessionToken,
    });
  }
```

- [ ] **Step 6: Wire the data-agent client in production bootstrap**

In `finance-agents/enterprise_ai_assistant/src/index.ts`, replace the legacy import:

```typescript
import { createHttpReconExecutionClient } from './reconciliation/reconExecutionClient.js';
```

with:

```typescript
import jwt from 'jsonwebtoken';

import { createReconDataAgentClient } from './capabilities/reconciliation/dataAgentClient.js';
```

Replace:

```typescript
  const reconExecutionClient = createHttpReconExecutionClient({
    baseUrl: config.dataAgentBaseUrl,
  });
```

with:

```typescript
  const reconciliationClient = createReconDataAgentClient({
    baseUrl: config.dataAgentBaseUrl,
    authTokenProvider: async (companyId: string) => {
      const issuedAt = Math.floor(Date.now() / 1000);
      return jwt.sign(
        {
          sub: `enterprise-ai:${companyId}`,
          username: 'enterprise-ai',
          role: 'system',
          company_id: companyId,
          department_id: null,
          iat: issuedAt,
          exp: issuedAt + 2 * 60 * 60,
        },
        config.jwtSecret,
        { algorithm: 'HS256' },
      );
    },
  });
```

Remove `reconExecutionClient` from `createServer(...)` and add `reconciliation: reconciliationClient` to `createInternalServer(...)`:

```typescript
  const internalApp = createInternalServer({
    verifySessionToken: ({ sessionId, token }) => sessionStore.verifySessionToken(sessionId, token),
    queryGateway,
    reconciliation: reconciliationClient,
    fileWorkbench: {
      artifactRoot: config.artifactRoot,
      downloadTokenTtlHours: config.downloadTokenTtlHours,
      publicBaseUrl: config.publicBaseUrl,
    },
    artifactRepository: artifactRepository || undefined,
    logger,
  });
```

- [ ] **Step 7: Write failing test for `tools/recon.mjs`**

Create `finance-agents/enterprise_ai_assistant/tests/reconSessionContext.test.ts`:

```typescript
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { describe, expect, it } from 'vitest';

import { writeSessionContext } from '../src/sessions/contextWriter.js';

describe('reconciliation session context', () => {
  it('writes a recon tool and instructions beside query and file workbench tools', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-recon-'));
    try {
      await writeSessionContext({
        workspace: { sessionId: 'session_1', workDir },
        question: '将博宽拼多多店铺6-10订单与账单进行对账',
        internalUrl: 'http://127.0.0.1:9010',
      });

      const context = await readFile(join(workDir, 'context.md'), 'utf-8');
      const tool = await readFile(join(workDir, 'tools/recon.mjs'), 'utf-8');

      expect(context).toContain('Reconciliation Capability');
      expect(context).toContain('Do not trigger collection');
      expect(tool).toContain('listSchemes');
      expect(tool).toContain('/internal/capabilities/recon/run-scheme');
      expect(tool).toContain('/internal/capabilities/recon/runs/');
    } finally {
      await rm(workDir, { recursive: true, force: true });
    }
  });
});
```

- [ ] **Step 8: Implement `tools/recon.mjs` writer**

In `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`, add this constant after `FILE_WORKBENCH_TOOL`:

```typescript
const RECON_TOOL = `import { pathToFileURL } from 'node:url';

async function call(path, body = {}, method = 'POST') {
  const url = new URL(\`\${process.env.ENTERPRISE_AI_INTERNAL_URL}\${path}\`);
  const init = {
    method,
    headers: {
      'content-type': 'application/json',
      authorization: \`Bearer \${process.env.ENTERPRISE_AI_SESSION_TOKEN}\`,
    },
  };
  if (method === 'GET') {
    url.searchParams.set('session_id', process.env.ENTERPRISE_AI_SESSION_ID);
  } else {
    init.body = JSON.stringify({
      session_id: process.env.ENTERPRISE_AI_SESSION_ID,
      ...body,
    });
  }
  const response = await fetch(url, init);
  const data = await response.json();
  if (!response.ok || data.success === false) {
    throw new Error(data.error || 'Reconciliation call failed');
  }
  return data;
}

export const recon = {
  listSchemes: () => call('/internal/capabilities/recon/schemes', {}, 'GET'),
  checkReadiness: (input) => call('/internal/capabilities/recon/check-readiness', input),
  runScheme: (input) => call('/internal/capabilities/recon/run-scheme', {
    run_id: process.env.ENTERPRISE_AI_RUN_ID,
    ...input,
  }),
  getRun: (runId) => call(\`/internal/capabilities/recon/runs/\${encodeURIComponent(runId)}\`, {}, 'GET'),
};

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const command = process.argv[2];
  const raw = process.argv[3] || '{}';
  const input = JSON.parse(raw);
  const commands = {
    'list-schemes': () => recon.listSchemes(),
    'check-readiness': () => recon.checkReadiness(input),
    'run-scheme': () => recon.runScheme(input),
    'get-run': () => recon.getRun(input.run_id),
  };
  if (!commands[command]) {
    console.error('Usage: node tools/recon.mjs <list-schemes|check-readiness|run-scheme|get-run> [json]');
    process.exit(2);
  }
  commands[command]()
    .then((result) => console.log(JSON.stringify(result, null, 2)))
    .catch((error) => {
      console.error(error instanceof Error ? error.message : String(error));
      process.exit(1);
    });
}
`;
```

Add reconciliation instructions to `CONTEXT_MD`:

```markdown
# Reconciliation Capability

For execution-style reconciliation requests, use `tools/recon.mjs`.
List configured schemes, match by shop/platform/channel/business口径, check readiness for the exact requested date range, then run the scheme only if readiness is complete.
Do not trigger collection, do not mention queue IDs, and do not invent one-off reconciliation logic when no configured scheme matches.
```

Add this write call in `writeSessionContext`:

```typescript
    writeFile(join(toolsDir, 'recon.mjs'), RECON_TOOL, 'utf-8'),
```

- [ ] **Step 9: Run Enterprise AI internal-tool tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- reconInternalRoutes.test.ts reconSessionContext.test.ts
```

Expected: all tests pass.

- [ ] **Step 10: Commit Task 4**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/dataAgentClient.ts finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/internalRoutes.ts finance-agents/enterprise_ai_assistant/src/internalServer.ts finance-agents/enterprise_ai_assistant/src/index.ts finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts finance-agents/enterprise_ai_assistant/tests/reconInternalRoutes.test.ts finance-agents/enterprise_ai_assistant/tests/reconSessionContext.test.ts
git commit -m "feat: add enterprise ai reconciliation tools"
```

## Task 5: Add Capability Router And Reconciliation Runtime

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/capabilities/types.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/capabilities/registry.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/intent.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/runtime.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/presentation.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/server.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/reconIntent.test.ts`
- Create: `finance-agents/enterprise_ai_assistant/tests/reconPresentation.test.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/chatReconciliationServer.test.ts`

- [ ] **Step 1: Write failing intent tests**

Create `finance-agents/enterprise_ai_assistant/tests/reconIntent.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import { classifyReconciliationIntent, extractChineseDateRange } from '../src/capabilities/reconciliation/intent.js';

describe('reconciliation intent', () => {
  it('matches execution-style reconciliation requests', () => {
    const result = classifyReconciliationIntent('将博宽拼多多店铺6-10订单与账单进行对账');
    expect(result.matched).toBe(true);
    expect(result.confidence).toBeGreaterThanOrEqual(0.8);
  });

  it('does not hijack informational reconciliation questions', () => {
    const result = classifyReconciliationIntent('八爪鱼电商的对账能力有什么优缺点，怎么收费');
    expect(result.matched).toBe(false);
  });

  it('extracts same-year single-day ranges from 6-10', () => {
    const range = extractChineseDateRange('将博宽拼多多店铺6-10订单与账单进行对账', new Date('2026-07-07T00:00:00+08:00'));
    expect(range).toEqual({ start: '2026-06-10', endExclusive: '2026-06-11' });
  });

  it('extracts same-day ranges from 7-7', () => {
    const range = extractChineseDateRange('将万游店铺7-7订单与账单进行对账', new Date('2026-07-07T00:00:00+08:00'));
    expect(range).toEqual({ start: '2026-07-07', endExclusive: '2026-07-08' });
  });
});
```

- [ ] **Step 2: Implement generic capability types and registry**

Create `finance-agents/enterprise_ai_assistant/src/capabilities/types.ts`:

```typescript
export interface CapabilityMatch {
  matched: boolean;
  confidence: number;
  reason: string;
}

export interface CapabilityContext {
  companyId: string;
  sessionId: string;
  runId: string;
  question: string;
}

export interface EnterpriseCapability {
  key: string;
  classify(input: { question: string; now: Date }): CapabilityMatch;
  buildPrompt(input: { context: CapabilityContext; now: Date }): string;
}
```

Create `finance-agents/enterprise_ai_assistant/src/capabilities/registry.ts`:

```typescript
import type { EnterpriseCapability } from './types.js';

export function selectCapability(input: {
  capabilities: EnterpriseCapability[];
  question: string;
  now: Date;
}): EnterpriseCapability | null {
  const matches = input.capabilities
    .map((capability) => ({ capability, match: capability.classify({ question: input.question, now: input.now }) }))
    .filter((item) => item.match.matched)
    .sort((a, b) => b.match.confidence - a.match.confidence);
  return matches[0]?.capability ?? null;
}
```

- [ ] **Step 3: Implement conservative intent and date parsing**

Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/intent.ts`:

```typescript
import type { CapabilityMatch } from '../types.js';

export interface ReconDateRange {
  start: string;
  endExclusive: string;
}

function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

function dateOnly(year: number, month: number, day: number): string {
  return `${year}-${pad2(month)}-${pad2(day)}`;
}

function addDays(date: Date, days: number): string {
  const copy = new Date(date.getTime());
  copy.setDate(copy.getDate() + days);
  return dateOnly(copy.getFullYear(), copy.getMonth() + 1, copy.getDate());
}

export function extractChineseDateRange(question: string, now: Date): ReconDateRange | null {
  const full = /(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})[日号]?(?:\s*(?:至|到|-)\s*(?:(\d{4})[年/-])?(\d{1,2})[月/-](\d{1,2})[日号]?)?/.exec(question);
  if (full) {
    const startYear = Number(full[1]);
    const startMonth = Number(full[2]);
    const startDay = Number(full[3]);
    const endYear = Number(full[4] || full[1]);
    const endMonth = Number(full[5] || full[2]);
    const endDay = Number(full[6] || full[3]);
    const end = new Date(endYear, endMonth - 1, endDay);
    return {
      start: dateOnly(startYear, startMonth, startDay),
      endExclusive: addDays(end, 1),
    };
  }

  const monthDay = /(?:^|[^\d])(\d{1,2})-(\d{1,2})(?:[^\d]|$)/.exec(question);
  if (monthDay) {
    const month = Number(monthDay[1]);
    const day = Number(monthDay[2]);
    const start = new Date(now.getFullYear(), month - 1, day);
    return {
      start: dateOnly(now.getFullYear(), month, day),
      endExclusive: addDays(start, 1),
    };
  }

  const monthOnly = /(\d{4})?年?(\d{1,2})月/.exec(question);
  if (monthOnly) {
    const year = Number(monthOnly[1] || now.getFullYear());
    const month = Number(monthOnly[2]);
    return {
      start: dateOnly(year, month, 1),
      endExclusive: month === 12 ? dateOnly(year + 1, 1, 1) : dateOnly(year, month + 1, 1),
    };
  }

  return null;
}

export function classifyReconciliationIntent(question: string): CapabilityMatch {
  const text = question.trim();
  const hasReconVerb = /(对账|核对|核账|校对)/.test(text);
  const hasExecutionVerb = /(将|把|帮我|跑|执行|进行|开始|查一下|核对)/.test(text);
  const hasReconObjects = /(订单|账单|收支|资金|流水|回款|结算)/.test(text);
  const informational = /(怎么|如何|为什么|优缺点|收费|价格|方案怎么|配置|是什么|介绍|能不能)/.test(text);
  if (!hasReconVerb || informational) {
    return { matched: false, confidence: 0, reason: 'not execution reconciliation' };
  }
  if (hasExecutionVerb && hasReconObjects) {
    return { matched: true, confidence: 0.9, reason: 'execution reconciliation request' };
  }
  return { matched: false, confidence: 0.3, reason: 'ambiguous reconciliation wording' };
}
```

- [ ] **Step 4: Run intent tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- reconIntent.test.ts
```

Expected: all tests pass.

- [ ] **Step 5: Write and implement presentation helpers**

Create `finance-agents/enterprise_ai_assistant/tests/reconPresentation.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import { formatReadinessFailure, formatRunSummary } from '../src/capabilities/reconciliation/presentation.js';

describe('reconciliation presentation', () => {
  it('formats missing side dates without collection wording', () => {
    const answer = formatReadinessFailure({
      scheme_name: '博宽拼多多订单账单对账',
      date_range: { start: '2026-06-10', end_exclusive: '2026-06-11' },
      sides: [
        { side: 'left', display_name: '博宽拼多多订单', missing_dates: ['2026-06-10'], available_dates: [] },
        { side: 'right', display_name: '博宽拼多多账单', missing_dates: [], available_dates: ['2026-06-10'] },
      ],
    });

    expect(answer).toContain('暂时不能核对 2026-06-10 至 2026-06-10');
    expect(answer).toContain('博宽拼多多订单缺 2026-06-10 的数据');
    expect(answer).not.toContain('自动采集');
    expect(answer).not.toContain('队列');
  });

  it('formats successful range summary', () => {
    const answer = formatRunSummary({
      scheme_name: '博宽拼多多订单账单对账',
      date_range: { start: '2026-06-10', end_exclusive: '2026-06-11' },
      as_of_ts: '2026-07-07T10:00:00.000Z',
      runs: [
        { biz_date: '2026-06-10', success: true, run: { anomaly_count: 2 }, summary: { diff_amount_total: '12.34' } },
      ],
    });

    expect(answer).toContain('最终答案：');
    expect(answer).toContain('博宽拼多多订单账单对账');
    expect(answer).toContain('差异金额 12.34');
    expect(answer).toContain('异常 2 笔');
  });
});
```

Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/presentation.ts`:

```typescript
interface DateRangeSnake {
  start: string;
  end_exclusive: string;
}

function inclusiveEnd(endExclusive: string): string {
  const date = new Date(`${endExclusive}T00:00:00+08:00`);
  date.setDate(date.getDate() - 1);
  return date.toISOString().slice(0, 10);
}

export function formatReadinessFailure(input: {
  scheme_name?: string;
  date_range: DateRangeSnake;
  sides: Array<{ side: string; display_name: string; missing_dates: string[]; available_dates: string[] }>;
}): string {
  const end = inclusiveEnd(input.date_range.end_exclusive);
  const lines = [`暂时不能核对 ${input.date_range.start} 至 ${end}。`];
  for (const side of input.sides) {
    if (side.missing_dates.length > 0) {
      lines.push(`${side.display_name}缺 ${side.missing_dates.join('、')} 的数据。`);
    } else {
      lines.push(`${side.display_name}已有该时间范围的数据。`);
    }
  }
  lines.push('本次只执行核对，不会发起采集。请等数据采集完成后再核对。');
  return lines.join('\n');
}

export function formatRunSummary(input: {
  scheme_name?: string;
  date_range: DateRangeSnake;
  as_of_ts?: string;
  runs: Array<{ biz_date: string; success: boolean; run?: Record<string, unknown>; summary?: Record<string, unknown> }>;
}): string {
  const end = inclusiveEnd(input.date_range.end_exclusive);
  const anomalyCount = input.runs.reduce((sum, item) => sum + Number(item.run?.anomaly_count || 0), 0);
  const diffAmount = input.runs.reduce((sum, item) => sum + Number(item.summary?.diff_amount_total || 0), 0);
  const lines = [
    `最终答案：${input.scheme_name || '对账方案'}已完成 ${input.date_range.start} 至 ${end} 的核对。`,
    `数据截止时间：${input.as_of_ts || '本次执行时点'}。`,
    `结果摘要：差异金额 ${diffAmount.toFixed(2)}，异常 ${anomalyCount} 笔。`,
  ];
  if (anomalyCount > 0) {
    lines.push('建议下一步查看差异明细，优先处理订单侧有记录但账单侧缺失、账单侧有扣款但订单侧无法匹配的项目。');
  }
  return lines.join('\n');
}
```

- [ ] **Step 6: Implement reconciliation capability prompt builder**

Create `finance-agents/enterprise_ai_assistant/src/capabilities/reconciliation/runtime.ts`:

```typescript
import type { EnterpriseCapability } from '../types.js';
import { classifyReconciliationIntent, extractChineseDateRange } from './intent.js';

export function createReconciliationCapability(): EnterpriseCapability {
  return {
    key: 'reconciliation',
    classify: ({ question }) => classifyReconciliationIntent(question),
    buildPrompt: ({ context, now }) => {
      const dateRange = extractChineseDateRange(context.question, now);
      const dateHint = dateRange
        ? `\nNormalized date range hint: ${dateRange.start} to ${dateRange.endExclusive} (end exclusive).`
        : '\nNo reliable date range was found. Ask the user for an exact date range before listing schemes or running reconciliation.';
      return `You are handling an execution-style reconciliation request.

User request:
${context.question}
${dateHint}

Use tools/recon.mjs, not SQL, to execute reconciliation.

Required process:
1. If the date range is missing or ambiguous, ask for the exact reconciliation time range and stop.
2. Call recon.listSchemes().
3. Choose a configured scheme by business meaning: shop, platform, channel, and reconciliation scope. Do not use scheduled run plans.
4. If multiple schemes match, ask the user to choose by business name and stop.
5. If no scheme matches, explain that no configured scheme matches and show a short list of likely configured schemes.
6. Call recon.checkReadiness({ scheme_code, date_range }).
7. If any side is missing data, answer with missing side and missing dates. Do not run the scheme.
8. If data is complete, call recon.runScheme({ scheme_code, date_range, question: original user request }).
9. Final answer must include scheme name, exact date range, data cutoff, difference amount, anomaly count, and next action.

Forbidden in user-facing answers:
- Do not say queue task id.
- Do not say run_plan_code, execution_run_plan, or graph node.
- Do not say automatic collection has started or is waiting.
- Do not invent reconciliation logic when no configured scheme exists.`;
    },
  };
}
```

- [ ] **Step 7: Replace deterministic shortcut in `server.ts` with agent-routed capability execution**

In `finance-agents/enterprise_ai_assistant/src/server.ts`, remove imports for `answerChatReconciliation` and add imports for registry and reconciliation capability:

```typescript
import { selectCapability } from './capabilities/registry.js';
import { createReconciliationCapability } from './capabilities/reconciliation/runtime.js';
```

Replace the existing `answerChatReconciliation` block after `stream.stage({ stage: 'understanding', text: '正在理解业务问题' });` with:

```typescript
      const selectedCapability = selectCapability({
        capabilities: [
          createReconciliationCapability(),
        ],
        question: parsed.data.message,
        now: new Date(),
      });
```

Then change the normal runtime prompt setup from:

```typescript
      const prepared = await sessionStore.prepareSessionQuestion?.({
        session,
        question: parsed.data.message,
      });
```

to:

```typescript
      const runtimeQuestion = selectedCapability
        ? selectedCapability.buildPrompt({
            context: {
              companyId: user.companyId,
              sessionId: session.id,
              runId,
              question: parsed.data.message,
            },
            now: new Date(),
          })
        : parsed.data.message;

      if (selectedCapability) {
        stream.stage({ stage: 'running', text: '正在进入对账能力' });
      }

      const prepared = await sessionStore.prepareSessionQuestion?.({
        session,
        question: runtimeQuestion,
      });
```

Change the runtime call from:

```typescript
        prompt: parsed.data.message,
```

to:

```typescript
        prompt: runtimeQuestion,
```

Extend the runtime environment from:

```typescript
        env: {
          ENTERPRISE_AI_SESSION_TOKEN: session.sessionToken,
        },
```

to:

```typescript
        env: {
          ENTERPRISE_AI_INTERNAL_URL: deps.config.internalUrl,
          ENTERPRISE_AI_SESSION_ID: session.id,
          ENTERPRISE_AI_RUN_ID: runId,
          ENTERPRISE_AI_SESSION_TOKEN: session.sessionToken,
        },
```

When persisting the assistant metadata near the end of `server.ts`, set execution mode from the selected capability:

```typescript
execution_mode: selectedCapability ? `capability:${selectedCapability.key}` : 'agent',
```

This keeps semantic scheme selection and execution inside the normal agent loop while the router only decides that the request is execution-style reconciliation.

- [ ] **Step 8: Update server regression test**

Modify `finance-agents/enterprise_ai_assistant/tests/chatReconciliationServer.test.ts` so it no longer expects `execution_mode: 'deterministic_reconciliation'`. The key assertion should be:

```typescript
expect(savedAssistantMessage.metadata.execution_mode).toBe('capability:reconciliation');
expect(savedAssistantMessage.content).not.toContain('队列任务');
expect(savedAssistantMessage.content).not.toContain('自动采集');
```

Add a second test in the same file:

```typescript
it('falls through to normal runtime for informational reconciliation questions', async () => {
  const response = await postChatMessage('八爪鱼电商的对账能力有什么优缺点');

  expect(response.text).not.toContain('没有找到已配置的对账方案');
  expect(runtimeRunSpy).toHaveBeenCalled();
});
```

- [ ] **Step 9: Run Enterprise AI capability tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- reconIntent.test.ts reconPresentation.test.ts chatReconciliationServer.test.ts
npm run build
```

Expected: tests pass and TypeScript build passes.

- [ ] **Step 10: Commit Task 5**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/capabilities finance-agents/enterprise_ai_assistant/src/server.ts finance-agents/enterprise_ai_assistant/tests/reconIntent.test.ts finance-agents/enterprise_ai_assistant/tests/reconPresentation.test.ts finance-agents/enterprise_ai_assistant/tests/chatReconciliationServer.test.ts
git commit -m "feat: route chat reconciliation through capability runtime"
```

## Task 6: Remove Run-Plan-Based Chat Reconciliation Behavior

**Files:**
- Modify or delete: `finance-agents/enterprise_ai_assistant/src/reconciliation/chatReconciliation.ts`
- Modify or delete: `finance-agents/enterprise_ai_assistant/src/reconciliation/reconExecutionClient.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/chatReconciliation.test.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/reconExecutionClient.test.ts`

- [ ] **Step 1: Confirm no production import remains**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
rg -n "answerChatReconciliation|deterministic_reconciliation|run_plan_code.*chat|execution_run_plan.*chat" finance-agents/enterprise_ai_assistant/src finance-agents/enterprise_ai_assistant/tests
```

Expected: only tests for legacy quarantine remain. No production file should call `answerChatReconciliation`.

- [ ] **Step 2: Quarantine legacy deterministic module**

If no production code imports `src/reconciliation/chatReconciliation.ts`, rename the test file to legacy coverage or delete the module and tests in the same commit. The preferred small change is:

```bash
git mv finance-agents/enterprise_ai_assistant/tests/chatReconciliation.test.ts finance-agents/enterprise_ai_assistant/tests/chatReconciliation.legacy.test.ts
```

Then change the first `describe` title in that test to:

```typescript
describe('legacy deterministic chat reconciliation helper', () => {
```

- [ ] **Step 3: Add a guard test proving server does not expose legacy wording**

In `finance-agents/enterprise_ai_assistant/tests/chatReconciliationServer.test.ts`, add:

```typescript
it('does not return run-plan task wording for chat reconciliation', async () => {
  const response = await postChatMessage('将博宽拼多多店铺6-10订单与账单进行对账');

  expect(response.text).not.toContain('当前可执行任务：');
  expect(response.text).not.toContain('对账任务已进入执行队列');
  expect(response.text).not.toContain('运行计划');
});
```

- [ ] **Step 4: Run legacy-removal tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- chatReconciliationServer.test.ts chatReconciliation.legacy.test.ts reconExecutionClient.test.ts
npm run build
```

Expected: production server tests pass, and no TypeScript import points at deleted legacy code.

- [ ] **Step 5: Commit Task 6**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/reconciliation finance-agents/enterprise_ai_assistant/tests/chatReconciliationServer.test.ts finance-agents/enterprise_ai_assistant/tests/chatReconciliation.legacy.test.ts finance-agents/enterprise_ai_assistant/tests/reconExecutionClient.test.ts
git commit -m "refactor: quarantine legacy chat reconciliation shortcut"
```

## Task 7: Full Verification And Service Restart

**Files:**
- No new files.
- Verification covers finance-mcp, data-agent, and Enterprise AI assistant.

- [ ] **Step 1: Run focused Python tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
source .venv/bin/activate
pytest finance-mcp/tests/test_execution_runs_enterprise_ai_trigger.py -v
pytest finance-agents/data-agent/tests/recon/test_scheme_execution_service.py finance-agents/data-agent/tests/recon/test_scheme_execution_api.py finance-agents/data-agent/tests/recon/test_auto_scheme_run_scheme_only.py -v
```

Expected: all focused Python tests pass.

- [ ] **Step 2: Run focused Enterprise AI tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- reconIntent.test.ts reconPresentation.test.ts reconInternalRoutes.test.ts reconSessionContext.test.ts chatReconciliationServer.test.ts
npm run build
```

Expected: all focused Vitest tests pass and TypeScript emits no type errors.

- [ ] **Step 3: Run broader impacted regression tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
source .venv/bin/activate
pytest finance-mcp/tests/test_unified_mcp_execution_routes.py finance-mcp/tests/test_execution_scheme_dataset_hydration.py finance-agents/data-agent/tests/recon/test_auto_run_api_plan_bindings.py finance-agents/data-agent/tests/recon/test_browser_waiting_data_flow.py -v
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- internalFileWorkbench.test.ts queryGateway.test.ts claudeAgentRuntime.test.ts
```

Expected: existing execution routes, scheme hydration, run-plan bindings, waiting-data flow, internal tools, query gateway, and runtime tests pass.

- [ ] **Step 4: Search for forbidden user-facing wording**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
rg -n "自动采集已触发|等待自动采集|队列任务|当前可执行任务：|execution_run_plan|run_plan_code" finance-agents/enterprise_ai_assistant/src finance-agents/enterprise_ai_assistant/tests
```

Expected: no matches in new reconciliation capability user-facing strings. Matches inside legacy quarantine tests are acceptable only if the assertion is `not.toContain(...)`.

- [ ] **Step 5: Restart services after code changes**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
./START_ALL_SERVICES.sh
```

Expected: finance-web, finance-mcp, data-agent, and Enterprise AI services restart without errors.

- [ ] **Step 6: Manual smoke checks**

Use the running Enterprise AI UI and test these prompts:

```text
将博宽拼多多店铺6-10订单与账单进行对账
将万游店铺7-7订单与账单进行对账
八爪鱼电商的对账能力有什么优缺点
```

Expected:

- The first two prompts enter reconciliation only if an execution scheme matches.
- If data is incomplete, the answer names missing order/bill/fund sides and dates, and says it will not trigger collection.
- If data is complete, the answer summarizes the scheme, exact date range, data cutoff, difference amount, and anomaly count.
- The third prompt uses normal Enterprise AI Q&A and does not try to execute reconciliation.

- [ ] **Step 7: Commit final verification notes if code changed during verification**

If verification changes files, commit those files:

```bash
git add finance-mcp finance-agents/data-agent finance-agents/enterprise_ai_assistant
git commit -m "test: verify enterprise ai reconciliation capability"
```

If no files changed, do not create an empty commit.
