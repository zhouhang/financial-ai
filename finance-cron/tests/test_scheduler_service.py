from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

spec = importlib.util.spec_from_file_location(
    "finance_cron_scheduler_service",
    PROJECT_ROOT / "scheduler_service.py",
)
assert spec and spec.loader
scheduler_service = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = scheduler_service
spec.loader.exec_module(scheduler_service)


def test_build_trigger_from_plan_daily_weekly_monthly():
    tz = scheduler_service.ZoneInfo("Asia/Shanghai")

    daily = scheduler_service.build_trigger_from_plan(
        {"schedule_type": "daily", "schedule_expr": "09:30"},
        tz=tz,
    )
    weekly = scheduler_service.build_trigger_from_plan(
        {"schedule_type": "weekly", "schedule_expr": "MON 10:15"},
        tz=tz,
    )
    monthly = scheduler_service.build_trigger_from_plan(
        {"schedule_type": "monthly", "schedule_expr": "15 08:05"},
        tz=tz,
    )

    assert daily is not None
    assert weekly is not None
    assert monthly is not None
    assert "hour='9'" in str(daily)
    assert "day_of_week='mon'" in str(weekly)
    assert "day='15'" in str(monthly)


def test_two_hour_cron_trigger_is_supported():
    tz = scheduler_service.ZoneInfo("Asia/Shanghai")
    trigger = scheduler_service.build_trigger_from_plan(
        {"schedule_type": "cron", "schedule_expr": "0 */2 * * *"},
        tz=tz,
    )

    assert trigger is not None


def test_invalid_cron_trigger_returns_none():
    tz = scheduler_service.ZoneInfo("Asia/Shanghai")
    trigger = scheduler_service.build_trigger_from_plan(
        {"schedule_type": "cron", "schedule_expr": "not a cron"},
        tz=tz,
    )

    assert trigger is None


def test_refresh_run_plans_registers_jobs(monkeypatch):
    service = scheduler_service.FinanceCronSchedulerService(
        scheduler_service.FinanceCronConfig(refresh_interval_seconds=30)
    )

    async def fake_load_enabled_run_plans(scheduler_token: str):
        return [
            {
                "company_id": "company_001",
                "plan_code": "plan_daily",
                "schedule_type": "daily",
                "schedule_expr": "09:30",
            },
            {
                "company_id": "company_001",
                "plan_code": "plan_manual",
                "schedule_type": "manual_trigger",
                "schedule_expr": "",
            },
        ]

    monkeypatch.setattr(service, "_load_enabled_run_plans", fake_load_enabled_run_plans)
    asyncio.run(service.refresh_run_plans())

    job_ids = {job.id for job in service.scheduler.get_jobs()}
    assert "run-plan:company_001:plan_daily" in job_ids
    assert "run-plan:company_001:plan_manual" not in job_ids


def test_sync_pending_todo_exceptions_job_calls_data_agent(monkeypatch):
    captured = {}

    monkeypatch.setattr(
        scheduler_service, "create_scheduler_auth_token", lambda **kwargs: "scheduler-token"
    )

    async def fake_sync(auth_token, *, limit=200, max_age_days=30, **kwargs):
        captured["auth_token"] = auth_token
        captured["limit"] = limit
        return {"success": True, "completed": 2, "updated_count": 5}

    monkeypatch.setattr(scheduler_service, "sync_pending_todo_exceptions", fake_sync)

    service = scheduler_service.FinanceCronSchedulerService(
        scheduler_service.FinanceCronConfig(refresh_interval_seconds=30)
    )
    asyncio.run(service.sync_pending_todo_exceptions_job())

    assert captured["auth_token"] == "scheduler-token"
    assert captured["limit"] >= 1


def test_finalize_daily_digest_job_calls_data_agent_once_per_company(monkeypatch):
    calls: list[dict[str, object]] = []

    async def fake_load_enabled_run_plans(scheduler_token: str):
        return [
            {"company_id": "company_001", "plan_code": "plan_a"},
            {"company_id": "company_001", "plan_code": "plan_b"},
            {"company_id": "company_002", "plan_code": "plan_c"},
        ]

    async def fake_finalize(auth_token: str, *, company_id: str, biz_date: str, **kwargs):
        calls.append({"auth_token": auth_token, "company_id": company_id, "biz_date": biz_date})
        return {"success": True, "ready_count": 1, "delivered_count": 1, "blocked_count": 0}

    monkeypatch.setattr(scheduler_service, "create_scheduler_auth_token", lambda **kwargs: f"token:{kwargs.get('company_id', 'system')}")
    monkeypatch.setattr(scheduler_service, "finalize_daily_recon_digest", fake_finalize)

    service = scheduler_service.FinanceCronSchedulerService(
        scheduler_service.FinanceCronConfig(
            refresh_interval_seconds=30,
            digest_biz_date_offset_days=-1,
        )
    )
    monkeypatch.setattr(service, "_load_enabled_run_plans", fake_load_enabled_run_plans)

    asyncio.run(service.finalize_daily_digest_job())

    assert [call["company_id"] for call in calls] == ["company_001", "company_002"]
    assert calls[0]["auth_token"] == "token:company_001"
    assert calls[1]["auth_token"] == "token:company_002"


def test_execute_run_plan_job_avoids_duplicate_slot(monkeypatch):
    triggered: list[tuple[str, str]] = []
    existing_slots: set[str] = set()

    async def fake_get_slot_run(
        auth_token: str,
        *,
        company_id: str,
        plan_code: str,
        schedule_slot: str,
    ):
        return {
            "success": True,
            "exists": schedule_slot in existing_slots,
        }

    async def fake_trigger_run_plan(
        auth_token: str,
        *,
        run_plan_code: str,
        biz_date: str = "",
        trigger_mode: str = "schedule",
        run_context: dict | None = None,
    ):
        schedule_slot = str((run_context or {}).get("schedule_slot") or "")
        existing_slots.add(schedule_slot)
        triggered.append((run_plan_code, schedule_slot))
        return {"success": True}

    monkeypatch.setattr(scheduler_service, "execution_scheduler_get_slot_run", fake_get_slot_run)
    monkeypatch.setattr(scheduler_service, "trigger_run_plan", fake_trigger_run_plan)

    async def _run() -> None:
        service = scheduler_service.FinanceCronSchedulerService(
            scheduler_service.FinanceCronConfig(refresh_interval_seconds=30)
        )
        await service.execute_run_plan_job(
            company_id="company_001",
            run_plan_code="plan_001",
            schedule_type="daily",
            schedule_expr="09:30",
        )
        await service.execute_run_plan_job(
            company_id="company_001",
            run_plan_code="plan_001",
            schedule_type="daily",
            schedule_expr="09:30",
        )

    asyncio.run(_run())

    assert len(triggered) == 1
    assert triggered[0][0] == "plan_001"


def test_execute_collection_job_passes_slot_idempotency_key(monkeypatch):
    triggered: list[dict[str, object]] = []

    async def fake_trigger_collection(auth_token: str, **kwargs: object):
        triggered.append({"auth_token": auth_token, **kwargs})
        return {"success": True}

    monkeypatch.setattr(
        scheduler_service,
        "data_source_trigger_dataset_collection",
        fake_trigger_collection,
    )

    async def _run() -> None:
        service = scheduler_service.FinanceCronSchedulerService(
            scheduler_service.FinanceCronConfig(refresh_interval_seconds=30)
        )
        await service.execute_collection_job(
            company_id="company_001",
            source_id="source_001",
            dataset_id="dataset_001",
            resource_key="taobao_order_lines:shop_001",
            schedule_type="cron",
            schedule_expr="0 */2 * * *",
        )

    asyncio.run(_run())

    assert len(triggered) == 1
    call = triggered[0]
    schedule_slot = str((call["params"] or {}).get("schedule_slot"))
    assert call["idempotency_key"] == (
        f"collection:source_001:dataset_001:{schedule_slot}:{call['biz_date']}"
    )


def test_build_collection_trigger_spreads_daily_schedule_stably():
    tz = scheduler_service.ZoneInfo("Asia/Shanghai")
    plan = {
        "company_id": "company_001",
        "source_id": "source_001",
        "dataset_id": "dataset_001",
        "schedule_type": "daily",
        "schedule_expr": "10:30",
        "ready_after": "10:30",
        "window_minutes": 180,
    }

    trigger_a = scheduler_service.build_collection_trigger_from_plan(plan, tz=tz)
    trigger_b = scheduler_service.build_collection_trigger_from_plan(plan, tz=tz)

    assert trigger_a is not None
    assert str(trigger_a) == str(trigger_b)
    assert "hour=" in str(trigger_a)
    assert "minute=" in str(trigger_a)


def test_collection_daily_spread_clamps_at_end_of_day(monkeypatch):
    tz = scheduler_service.ZoneInfo("Asia/Shanghai")
    monkeypatch.setattr(
        scheduler_service,
        "stable_collection_spread_minutes",
        lambda plan: 120,
    )

    trigger = scheduler_service.build_collection_trigger_from_plan(
        {
            "company_id": "company_001",
            "source_id": "source_001",
            "dataset_id": "dataset_001",
            "schedule_type": "daily",
            "schedule_expr": "23:30",
            "ready_after": "23:30",
            "window_minutes": 180,
        },
        tz=tz,
    )

    assert trigger is not None
    assert "hour='23'" in str(trigger)
    assert "minute='59'" in str(trigger)


def test_refresh_collection_plans_skips_invalid_cron_without_raising(monkeypatch):
    service = scheduler_service.FinanceCronSchedulerService(
        scheduler_service.FinanceCronConfig(refresh_interval_seconds=30)
    )

    async def fake_collection_plans(scheduler_token: str, *, limit: int):
        return {
            "success": True,
            "collection_plans": [
                {
                    "company_id": "company_001",
                    "source_id": "source_001",
                    "dataset_id": "dataset_001",
                    "resource_key": "orders",
                    "schedule_type": "cron",
                    "schedule_expr": "not a cron",
                }
            ],
        }

    monkeypatch.setattr(
        scheduler_service,
        "data_source_scheduler_list_collection_plans",
        fake_collection_plans,
    )

    asyncio.run(service.refresh_collection_plans())

    assert service.scheduler.get_jobs() == []


def test_collection_signature_includes_policy_fields():
    signature = scheduler_service.build_collection_signature(
        {
            "company_id": "company_001",
            "source_id": "source_001",
            "dataset_id": "dataset_001",
            "resource_key": "orders@1",
            "schedule_type": "daily",
            "schedule_expr": "10:30",
            "date_param": "biz_date",
            "lookback_days": 15,
            "force_recollect": True,
            "ready_after": "10:30",
            "window_minutes": 180,
            "retry_until": "19:00",
            "priority": 80,
        }
    )

    assert "15" in signature
    assert "True" in signature
    assert "19:00" in signature
    assert "180" in signature


def test_execute_collection_job_expands_lookback_and_force_flags(monkeypatch):
    triggered: list[dict[str, object]] = []

    async def fake_trigger_collection(auth_token: str, **kwargs: object):
        triggered.append({"auth_token": auth_token, **kwargs})
        return {"success": True}

    monkeypatch.setattr(
        scheduler_service,
        "data_source_trigger_dataset_collection",
        fake_trigger_collection,
    )

    async def _run() -> None:
        service = scheduler_service.FinanceCronSchedulerService(
            scheduler_service.FinanceCronConfig(refresh_interval_seconds=30)
        )
        await service.execute_collection_job(
            company_id="company_001",
            source_id="source_001",
            dataset_id="dataset_001",
            resource_key="douyin-orders@1",
            schedule_type="daily",
            schedule_expr="10:30",
            lookback_days=3,
            force_recollect=True,
            retry_until="19:00",
            date_param="biz_date",
        )

    asyncio.run(_run())

    assert len(triggered) == 3
    biz_dates = [str(call["biz_date"]) for call in triggered]
    assert biz_dates == sorted(biz_dates, reverse=True)
    assert len(set(biz_dates)) == 3
    for call in triggered:
        params = call["params"]
        assert call["idempotency_key"] == (
            f"collection:source_001:dataset_001:{params['schedule_slot']}:{call['biz_date']}"
        )
        assert params["force_collection"] is True
        assert params["skip_recent_success_reuse"] is True
        assert params["retry_until"] == "19:00"


def test_sweep_diff_digestion_job_calls_per_company_with_window(monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    calls: list[dict[str, object]] = []

    async def fake_load_enabled_run_plans(scheduler_token: str):
        return [
            {"company_id": "company_001", "plan_code": "plan_a"},
            {"company_id": "company_001", "plan_code": "plan_b"},
            {"company_id": "company_002", "plan_code": "plan_c"},
        ]

    async def fake_sweep(auth_token: str, *, since_date: str):
        calls.append({"auth_token": auth_token, "since_date": since_date})
        return {"success": True, "scanned": 3, "enqueued": 2, "skipped": 1}

    monkeypatch.setattr(
        scheduler_service,
        "create_scheduler_auth_token",
        lambda **kwargs: f"token:{kwargs.get('company_id', 'system')}",
    )
    monkeypatch.setattr(scheduler_service, "trigger_diff_digestion_sweep", fake_sweep)

    service = scheduler_service.FinanceCronSchedulerService(
        scheduler_service.FinanceCronConfig(
            sweep_digestion_enabled=True,
            digestion_window_days=15,
        )
    )
    monkeypatch.setattr(service, "_load_enabled_run_plans", fake_load_enabled_run_plans)

    asyncio.run(service.sweep_diff_digestion_job())

    # 每公司一次,token 公司隔离
    assert [call["auth_token"] for call in calls] == ["token:company_001", "token:company_002"]
    # since_date = 今天(Asia/Shanghai) - window_days
    expected = (
        datetime.now(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=15)
    ).isoformat()
    assert all(call["since_date"] == expected for call in calls)


def test_sweep_diff_digestion_job_disabled_does_nothing(monkeypatch):
    calls: list[int] = []

    async def fake_sweep(auth_token: str, *, since_date: str):
        calls.append(1)
        return {"success": True}

    monkeypatch.setattr(scheduler_service, "trigger_diff_digestion_sweep", fake_sweep)

    service = scheduler_service.FinanceCronSchedulerService(
        scheduler_service.FinanceCronConfig(sweep_digestion_enabled=False)
    )

    asyncio.run(service.sweep_diff_digestion_job())

    assert calls == []
