from __future__ import annotations

import sys
from pathlib import Path

FINANCE_MCP_ROOT = Path(__file__).resolve().parents[1]
if str(FINANCE_MCP_ROOT) not in sys.path:
    sys.path.insert(0, str(FINANCE_MCP_ROOT))

from auth import db as auth_db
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


def _trigger_constraint_def(trigger_types: list[str]) -> str:
    allowed = ", ".join(f"'{item}'" for item in trigger_types)
    return f"CHECK (((trigger_type)::text = ANY (ARRAY[{allowed}])))"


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
    sql = (
        FINANCE_MCP_ROOT
        / "auth"
        / "migrations"
        / "055_execution_runs_trigger_type_enterprise_ai.sql"
    ).read_text(encoding="utf-8")

    for trigger_type in ["chat", "schedule", "api", "manual", "rerun", "enterprise_ai"]:
        assert f"('{trigger_type}'::character varying)::text" in sql


def test_trigger_schema_guard_noops_when_execution_runs_table_missing(monkeypatch) -> None:
    monkeypatch.setattr(auth_db, "_EXECUTION_RUN_TRIGGER_TYPES_SCHEMA_READY", False)
    monkeypatch.setattr(auth_db, "_table_exists", lambda table_name: False)
    monkeypatch.setattr(
        auth_db,
        "_constraint_definition",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("missing execution_runs table must short-circuit constraint lookup")
        ),
    )
    monkeypatch.setattr(
        auth_db,
        "apply_migration_file",
        lambda filename: (_ for _ in ()).throw(
            AssertionError("missing execution_runs table must not run migrations")
        ),
    )

    assert auth_db.ensure_execution_run_trigger_types_schema() == []


def test_trigger_schema_guard_returns_empty_and_caches_when_already_current(monkeypatch) -> None:
    expected_types = ["chat", "schedule", "api", "manual", "rerun", "enterprise_ai"]
    applied: list[str] = []

    monkeypatch.setattr(auth_db, "_EXECUTION_RUN_TRIGGER_TYPES_SCHEMA_READY", False)
    monkeypatch.setattr(auth_db, "_table_exists", lambda table_name: table_name == "execution_runs")
    monkeypatch.setattr(
        auth_db,
        "_constraint_definition",
        lambda *args, **kwargs: _trigger_constraint_def(expected_types),
    )
    monkeypatch.setattr(auth_db, "apply_migration_file", applied.append)

    assert auth_db.ensure_execution_run_trigger_types_schema() == []
    assert applied == []
    assert auth_db._EXECUTION_RUN_TRIGGER_TYPES_SCHEMA_READY is True

    monkeypatch.setattr(
        auth_db,
        "_constraint_definition",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("ready cache should avoid repeated constraint lookup")
        ),
    )
    assert auth_db.ensure_execution_run_trigger_types_schema() == []


def test_trigger_schema_guard_returns_applied_migration_name(monkeypatch) -> None:
    expected_types = ["chat", "schedule", "api", "manual", "rerun", "enterprise_ai"]
    migration_name = "055_execution_runs_trigger_type_enterprise_ai.sql"
    applied: list[str] = []
    definitions = iter(
        [
            _trigger_constraint_def(["chat", "schedule", "api", "manual", "rerun"]),
            _trigger_constraint_def(expected_types),
        ]
    )

    monkeypatch.setattr(auth_db, "_EXECUTION_RUN_TRIGGER_TYPES_SCHEMA_READY", False)
    monkeypatch.setattr(auth_db, "_table_exists", lambda table_name: table_name == "execution_runs")
    monkeypatch.setattr(
        auth_db,
        "_constraint_definition",
        lambda *args, **kwargs: next(definitions),
    )
    monkeypatch.setattr(auth_db, "apply_migration_file", applied.append)

    assert auth_db.ensure_execution_run_trigger_types_schema() == [migration_name]
    assert applied == [migration_name]
    assert auth_db._EXECUTION_RUN_TRIGGER_TYPES_SCHEMA_READY is True
