from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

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
