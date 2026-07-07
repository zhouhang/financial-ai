from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import jwt
import yaml
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from data_agent_client import (
    finalize_daily_recon_digest,
    sync_pending_todo_exceptions,
    trigger_diff_digestion_sweep,
    trigger_run_plan,
)
from mcp_client import (
    aclose_mcp_session,
    browser_sync_job_reap_stale_agents,
    data_source_scheduler_list_collection_plans,
    data_source_trigger_dataset_collection,
    execution_scheduler_get_slot_run,
    execution_scheduler_list_run_plans,
    recon_queue_fail_expired_waiting,
    recon_queue_fail_failed_collection_waiting,
    recon_queue_reclaim_stale,
    recon_queue_requeue_ready_waiting,
)

logger = logging.getLogger(__name__)

_WEEKDAY_MAP = {
    "MON": "mon",
    "TUE": "tue",
    "WED": "wed",
    "THU": "thu",
    "FRI": "fri",
    "SAT": "sat",
    "SUN": "sun",
}


@dataclass(slots=True)
class FinanceCronConfig:
    timezone: str = "Asia/Shanghai"
    refresh_interval_seconds: int = 30
    plan_page_size: int = 200
    misfire_grace_seconds: int = 60
    todo_sync_interval_seconds: int = 300
    reaper_interval_seconds: int = 30
    reaper_stale_after_seconds: int = 180
    digest_finalize_interval_seconds: int = 300
    digest_biz_date_offset_days: int = -1
    sweep_digestion_enabled: bool = True
    sweep_digestion_hour: int = 3
    digestion_window_days: int = 15


def load_cron_config(path: Path | None = None) -> FinanceCronConfig:
    data: dict[str, Any] = {}
    if path and path.exists():
        with path.open("r", encoding="utf-8") as file:
            data = yaml.safe_load(file) or {}

    scheduler = dict(data.get("scheduler") or {})
    return FinanceCronConfig(
        timezone=str(
            os.getenv("RECON_SCHEDULER_TIMEZONE")
            or scheduler.get("timezone")
            or "Asia/Shanghai"
        ),
        refresh_interval_seconds=max(
            int(
                os.getenv("FINANCE_CRON_REFRESH_INTERVAL_SECONDS")
                or scheduler.get("refresh_interval_seconds")
                or 30
            ),
            5,
        ),
        plan_page_size=max(
            int(
                os.getenv("FINANCE_CRON_PLAN_PAGE_SIZE")
                or scheduler.get("plan_page_size")
                or 200
            ),
            1,
        ),
        misfire_grace_seconds=max(
            int(
                os.getenv("FINANCE_CRON_MISFIRE_GRACE_SECONDS")
                or scheduler.get("misfire_grace_seconds")
                or 60
            ),
            1,
        ),
        todo_sync_interval_seconds=max(
            int(
                os.getenv("FINANCE_CRON_TODO_SYNC_INTERVAL_SECONDS")
                or scheduler.get("todo_sync_interval_seconds")
                or 300
            ),
            30,
        ),
        reaper_interval_seconds=max(
            5,
            int(scheduler.get("reaper_interval_seconds") or 30),
        ),
        reaper_stale_after_seconds=max(
            30,
            int(scheduler.get("reaper_stale_after_seconds") or 180),
        ),
        digest_finalize_interval_seconds=max(
            60,
            int(
                os.getenv("FINANCE_CRON_DIGEST_FINALIZE_INTERVAL_SECONDS")
                or scheduler.get("digest_finalize_interval_seconds")
                or 300
            ),
        ),
        digest_biz_date_offset_days=int(
            os.getenv("FINANCE_CRON_DIGEST_BIZ_DATE_OFFSET_DAYS")
            or scheduler.get("digest_biz_date_offset_days")
            or -1
        ),
        sweep_digestion_enabled=str(
            os.getenv("FINANCE_CRON_SWEEP_DIGESTION_ENABLED")
            if os.getenv("FINANCE_CRON_SWEEP_DIGESTION_ENABLED") is not None
            else scheduler.get("sweep_digestion_enabled", "true")
        ).strip().lower() not in ("false", "0", "no", "off"),
        sweep_digestion_hour=min(
            23,
            max(
                0,
                int(
                    os.getenv("FINANCE_CRON_SWEEP_DIGESTION_HOUR")
                    or scheduler.get("sweep_digestion_hour")
                    or 3
                ),
            ),
        ),
        digestion_window_days=max(
            1,
            int(
                os.getenv("FINANCE_CRON_DIGESTION_WINDOW_DAYS")
                or scheduler.get("digestion_window_days")
                or 15
            ),
        ),
    )


def _as_text(value: Any) -> str:
    return str(value or "").strip()


def _parse_hhmm(expr: str) -> tuple[int, int] | None:
    text = _as_text(expr)
    try:
        hour_text, minute_text = text.split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
    except (ValueError, TypeError):
        return None
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return None
    return hour, minute


def _parse_weekly_expr(expr: str) -> tuple[str, int, int] | None:
    parts = _as_text(expr).split()
    if len(parts) != 2:
        return None
    weekday = _WEEKDAY_MAP.get(parts[0].upper())
    hhmm = _parse_hhmm(parts[1])
    if weekday is None or hhmm is None:
        return None
    return weekday, hhmm[0], hhmm[1]


def _parse_monthly_expr(expr: str) -> tuple[int, int, int] | None:
    parts = _as_text(expr).split()
    if len(parts) != 2:
        return None
    try:
        day = int(parts[0])
    except ValueError:
        return None
    hhmm = _parse_hhmm(parts[1])
    if hhmm is None or day < 1 or day > 31:
        return None
    return day, hhmm[0], hhmm[1]


def build_schedule_slot(schedule_type: str, due_at: datetime) -> str:
    return f"{schedule_type}:{due_at.strftime('%Y-%m-%dT%H:%M')}"


def create_scheduler_auth_token(*, company_id: str = "") -> str:
    jwt_secret = os.getenv("JWT_SECRET", "tally-secret-change-in-production")
    now = datetime.now(timezone.utc)
    payload = {
        "sub": f"finance-cron:{company_id or 'system'}",
        "username": "finance-cron",
        "role": "system",
        "company_id": company_id or None,
        "department_id": None,
        "iat": now,
        "exp": now + timedelta(minutes=30),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, jwt_secret, algorithm="HS256")


def build_job_id(plan: dict[str, Any]) -> str:
    return f"run-plan:{_as_text(plan.get('company_id'))}:{_as_text(plan.get('plan_code'))}"


def build_collection_job_id(plan: dict[str, Any]) -> str:
    return ":".join(
        [
            "collection",
            _as_text(plan.get("company_id")),
            _as_text(plan.get("source_id")),
            _as_text(plan.get("dataset_id")) or _as_text(plan.get("resource_key")),
        ]
    )


def build_plan_signature(plan: dict[str, Any]) -> str:
    return "|".join(
        [
            _as_text(plan.get("company_id")),
            _as_text(plan.get("plan_code")),
            _as_text(plan.get("schedule_type")),
            _as_text(plan.get("schedule_expr")),
        ]
    )


def build_collection_signature(plan: dict[str, Any]) -> str:
    return "|".join(
        [
            _as_text(plan.get("company_id")),
            _as_text(plan.get("source_id")),
            _as_text(plan.get("dataset_id")),
            _as_text(plan.get("resource_key")),
            _as_text(plan.get("schedule_type")),
            _as_text(plan.get("schedule_expr")),
            _as_text(plan.get("date_field")),
            _as_text(plan.get("date_param")),
            _as_text(plan.get("lookback_days")),
            _as_text(plan.get("force_recollect")),
            _as_text(plan.get("ready_after")),
            _as_text(plan.get("window_minutes")),
            _as_text(plan.get("retry_until")),
            _as_text(plan.get("priority")),
        ]
    )


def build_trigger_from_plan(plan: dict[str, Any], *, tz: ZoneInfo) -> CronTrigger | None:
    schedule_type = _as_text(plan.get("schedule_type")).lower()
    schedule_expr = _as_text(plan.get("schedule_expr"))

    if schedule_type == "manual_trigger":
        return None
    if schedule_type == "daily":
        hhmm = _parse_hhmm(schedule_expr)
        if hhmm is None:
            return None
        return CronTrigger(hour=hhmm[0], minute=hhmm[1], timezone=tz)
    if schedule_type == "weekly":
        parsed = _parse_weekly_expr(schedule_expr)
        if parsed is None:
            return None
        weekday, hour, minute = parsed
        return CronTrigger(day_of_week=weekday, hour=hour, minute=minute, timezone=tz)
    if schedule_type == "monthly":
        parsed = _parse_monthly_expr(schedule_expr)
        if parsed is None:
            return None
        day, hour, minute = parsed
        return CronTrigger(day=day, hour=hour, minute=minute, timezone=tz)
    if schedule_type == "cron":
        try:
            return CronTrigger.from_crontab(schedule_expr, timezone=tz)
        except ValueError:
            return None
    return None


def _as_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return default


def _add_minutes(hhmm: tuple[int, int], offset_minutes: int) -> tuple[int, int]:
    total = min(hhmm[0] * 60 + hhmm[1] + max(0, offset_minutes), (24 * 60) - 1)
    return total // 60, total % 60


def stable_collection_spread_minutes(plan: dict[str, Any]) -> int:
    window_minutes = _as_int(plan.get("window_minutes"), default=0, minimum=0, maximum=1440)
    if window_minutes <= 1:
        return 0
    identity = "|".join(
        [
            _as_text(plan.get("company_id")),
            _as_text(plan.get("source_id")),
            _as_text(plan.get("dataset_id")),
        ]
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return int(digest[:12], 16) % window_minutes


def build_collection_trigger_from_plan(plan: dict[str, Any], *, tz: ZoneInfo) -> CronTrigger | None:
    schedule_type = _as_text(plan.get("schedule_type")).lower()
    if schedule_type != "daily":
        return build_trigger_from_plan(plan, tz=tz)
    ready_after = _as_text(plan.get("ready_after")) or _as_text(plan.get("schedule_expr"))
    hhmm = _parse_hhmm(ready_after)
    if hhmm is None:
        return None
    hour, minute = _add_minutes(hhmm, stable_collection_spread_minutes(plan))
    return CronTrigger(hour=hour, minute=minute, timezone=tz)


def collection_lookback_dates(*, due_at: datetime, lookback_days: int) -> list[str]:
    days = _as_int(lookback_days, default=1, minimum=1, maximum=31)
    anchor_date = (due_at - timedelta(days=1)).date()
    return [(anchor_date - timedelta(days=offset)).isoformat() for offset in range(days)]


class FinanceCronSchedulerService:
    def __init__(self, config: FinanceCronConfig) -> None:
        self.config = config
        self.timezone = ZoneInfo(config.timezone)
        self.scheduler = AsyncIOScheduler(timezone=self.timezone)
        self._plan_signatures: dict[str, str] = {}
        self._collection_plan_signatures: dict[str, str] = {}
        self._inflight_slots: set[tuple[str, str, str]] = set()
        self._inflight_collection_slots: set[tuple[str, str, str, str]] = set()

    async def start(self) -> None:
        self.scheduler.add_job(
            self.refresh_run_plans,
            trigger="interval",
            seconds=self.config.refresh_interval_seconds,
            id="refresh-run-plans",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=self.config.misfire_grace_seconds,
        )
        self.scheduler.add_job(
            self.refresh_collection_plans,
            trigger="interval",
            seconds=self.config.refresh_interval_seconds,
            id="refresh-collection-plans",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=self.config.misfire_grace_seconds,
        )
        self.scheduler.add_job(
            self.sync_pending_todo_exceptions_job,
            trigger="interval",
            seconds=self.config.todo_sync_interval_seconds,
            id="sync-pending-todo-exceptions",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=self.config.misfire_grace_seconds,
        )
        self.scheduler.add_job(
            self.run_reaper_cycle,
            trigger="interval",
            seconds=self.config.reaper_interval_seconds,
            id="recon-browser-reaper",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=self.config.misfire_grace_seconds,
        )
        self.scheduler.add_job(
            self.finalize_daily_digest_job,
            trigger="interval",
            seconds=self.config.digest_finalize_interval_seconds,
            id="finalize-daily-recon-digests",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=self.config.misfire_grace_seconds,
        )
        if self.config.sweep_digestion_enabled:
            self.scheduler.add_job(
                self.sweep_diff_digestion_job,
                trigger="cron",
                hour=self.config.sweep_digestion_hour,
                minute=0,
                id="sweep-diff-digestion",
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=self.config.misfire_grace_seconds,
            )
        self.scheduler.start()
        await self._safe_initial_refresh("运行计划", self.refresh_run_plans)
        await self._safe_initial_refresh("采集计划", self.refresh_collection_plans)
        logger.info(
            "[finance-cron] 已启动 APScheduler: timezone=%s refresh_interval_seconds=%s",
            self.config.timezone,
            self.config.refresh_interval_seconds,
        )

    async def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        await aclose_mcp_session()

    async def _safe_initial_refresh(self, name: str, refresh_func: Any) -> None:
        delays_seconds = (0.0, 2.0, 5.0)
        total_attempts = len(delays_seconds)
        for attempt, delay_seconds in enumerate(delays_seconds, start=1):
            if delay_seconds > 0:
                await asyncio.sleep(delay_seconds)
            try:
                await refresh_func()
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[finance-cron] 初始刷新%s失败: attempt=%s/%s error=%s",
                    name,
                    attempt,
                    total_attempts,
                    exc,
                )
        logger.warning(
            "[finance-cron] 初始刷新%s仍失败，调度器保持运行并等待后续周期自动恢复",
            name,
        )

    async def sync_pending_todo_exceptions_job(self) -> None:
        """周期性同步钉钉待办完成状态，回写异常处理状态。

        钉钉待办完成不会主动回调本系统，需调度器周期拉取。用 system 级 token
        触发 data-agent，跨公司处理；data-agent 侧按批次的 company_id 限定写范围。
        """
        scheduler_token = create_scheduler_auth_token()
        try:
            result = await sync_pending_todo_exceptions(
                scheduler_token,
                limit=self.config.plan_page_size,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[finance-cron] 同步待办状态异常: error=%s", exc)
            return
        if bool(result.get("success")):
            completed = int(result.get("completed") or 0)
            updated = int(result.get("updated_count") or 0)
            if completed or updated:
                logger.info(
                    "[finance-cron] 待办状态同步完成: completed=%s updated=%s",
                    completed,
                    updated,
                )
        else:
            logger.warning(
                "[finance-cron] 待办状态同步失败: error=%s",
                result.get("error"),
            )

    async def run_reaper_cycle(self) -> None:
        """Independent recon/browser reaper net (relocated from the browser-agent).

        Order matters: reap stale-agent running jobs first so the just-failed jobs are
        cascaded by fail_failed in the same cycle.
        """
        token = create_scheduler_auth_token()
        steps = (
            ("reap_stale_agents", lambda: browser_sync_job_reap_stale_agents(
                token, stale_after_seconds=self.config.reaper_stale_after_seconds)),
            ("fail_failed", lambda: recon_queue_fail_failed_collection_waiting(token)),
            ("requeue_ready", lambda: recon_queue_requeue_ready_waiting(token)),
            ("reclaim_stale_recon", lambda: recon_queue_reclaim_stale(token, timeout_minutes=15)),
            ("fail_expired", lambda: recon_queue_fail_expired_waiting(token)),
        )
        for label, call in steps:
            try:
                result = await call()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[finance-cron] reaper 步骤异常: step=%s error=%s", label, exc)
                continue
            if isinstance(result, dict) and result.get("success") is False:
                logger.warning(
                    "[finance-cron] reaper 步骤失败: step=%s error=%s",
                    label,
                    result.get("error"),
                )

    async def finalize_daily_digest_job(self) -> None:
        """Best-effort company-level digest finalizer.

        Worker success triggers the same finalizer immediately. This interval job
        is the compensation path for service restarts or missed worker callbacks.
        """
        scheduler_token = create_scheduler_auth_token()
        try:
            plans = await self._load_enabled_run_plans(scheduler_token)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[finance-cron] 日报兜底扫描加载计划失败: error=%s", exc)
            return

        company_ids = sorted({_as_text(plan.get("company_id")) for plan in plans if _as_text(plan.get("company_id"))})
        if not company_ids:
            return
        biz_date = (
            datetime.now(self.timezone).date()
            + timedelta(days=self.config.digest_biz_date_offset_days)
        ).isoformat()

        for company_id in company_ids:
            company_token = create_scheduler_auth_token(company_id=company_id)
            try:
                result = await finalize_daily_recon_digest(
                    company_token,
                    company_id=company_id,
                    biz_date=biz_date,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[finance-cron] 日报兜底扫描异常: company_id=%s biz_date=%s error=%s",
                    company_id,
                    biz_date,
                    exc,
                )
                continue
            if bool(result.get("success")):
                ready = int(result.get("ready_count") or 0)
                delivered = int(result.get("delivered_count") or 0)
                blocked = int(result.get("blocked_count") or 0)
                if ready or delivered:
                    logger.info(
                        "[finance-cron] 日报兜底完成: company_id=%s biz_date=%s ready=%s delivered=%s blocked=%s",
                        company_id,
                        biz_date,
                        ready,
                        delivered,
                        blocked,
                    )
            else:
                logger.warning(
                    "[finance-cron] 日报兜底失败: company_id=%s biz_date=%s error=%s",
                    company_id,
                    biz_date,
                    result.get("error"),
                )

    async def sweep_diff_digestion_job(self) -> None:
        """凌晨回填消化:对最近 window_days 天仍有 open 差异的历史 run 重判一次。

        解决 source_only 永不关闭(结算账单后到)。逐公司触发 data-agent,
        data-agent 侧 find_active 去重 + 复用 resolve 路径,对所有对账任务统一生效。
        """
        if not self.config.sweep_digestion_enabled:
            return
        scheduler_token = create_scheduler_auth_token()
        try:
            plans = await self._load_enabled_run_plans(scheduler_token)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[finance-cron] 回填消化扫描加载计划失败: error=%s", exc)
            return
        company_ids = sorted(
            {_as_text(plan.get("company_id")) for plan in plans if _as_text(plan.get("company_id"))}
        )
        if not company_ids:
            return
        since_date = (
            datetime.now(self.timezone).date()
            - timedelta(days=self.config.digestion_window_days)
        ).isoformat()
        for company_id in company_ids:
            company_token = create_scheduler_auth_token(company_id=company_id)
            try:
                result = await trigger_diff_digestion_sweep(
                    company_token,
                    since_date=since_date,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[finance-cron] 回填消化扫描异常: company_id=%s since=%s error=%s",
                    company_id,
                    since_date,
                    exc,
                )
                continue
            if bool(result.get("success")):
                enqueued = int(result.get("enqueued") or 0)
                if enqueued:
                    logger.info(
                        "[finance-cron] 回填消化扫描: company_id=%s since=%s scanned=%s enqueued=%s skipped=%s",
                        company_id,
                        since_date,
                        result.get("scanned"),
                        enqueued,
                        result.get("skipped"),
                    )
            else:
                logger.warning(
                    "[finance-cron] 回填消化扫描失败: company_id=%s since=%s error=%s",
                    company_id,
                    since_date,
                    result.get("error"),
                )

    async def refresh_run_plans(self) -> None:
        scheduler_token = create_scheduler_auth_token()
        plans = await self._load_enabled_run_plans(scheduler_token)

        active_job_ids: set[str] = set()
        for plan in plans:
            job_id = build_job_id(plan)
            signature = build_plan_signature(plan)
            trigger = build_trigger_from_plan(plan, tz=self.timezone)
            if trigger is None:
                self._remove_plan_job(job_id)
                continue

            active_job_ids.add(job_id)
            existing_job = self.scheduler.get_job(job_id)
            if existing_job and self._plan_signatures.get(job_id) == signature:
                continue

            self.scheduler.add_job(
                self.execute_run_plan_job,
                trigger=trigger,
                id=job_id,
                replace_existing=True,
                kwargs={
                    "company_id": _as_text(plan.get("company_id")),
                    "run_plan_code": _as_text(plan.get("plan_code")),
                    "schedule_type": _as_text(plan.get("schedule_type")),
                    "schedule_expr": _as_text(plan.get("schedule_expr")),
                },
                coalesce=True,
                max_instances=1,
                misfire_grace_time=self.config.misfire_grace_seconds,
            )
            self._plan_signatures[job_id] = signature

        for job_id in list(self._plan_signatures.keys()):
            if job_id == "refresh-run-plans":
                continue
            if job_id not in active_job_ids:
                self._remove_plan_job(job_id)

    async def execute_run_plan_job(
        self,
        *,
        company_id: str,
        run_plan_code: str,
        schedule_type: str,
        schedule_expr: str,
    ) -> None:
        company_id = _as_text(company_id)
        run_plan_code = _as_text(run_plan_code)
        if not company_id or not run_plan_code:
            return

        due_at = datetime.now(self.timezone).replace(second=0, microsecond=0)
        schedule_slot = build_schedule_slot(schedule_type, due_at)
        slot_key = (company_id, run_plan_code, schedule_slot)
        if slot_key in self._inflight_slots:
            return

        self._inflight_slots.add(slot_key)
        try:
            scheduler_token = create_scheduler_auth_token()
            exists_result = await execution_scheduler_get_slot_run(
                scheduler_token,
                company_id=company_id,
                plan_code=run_plan_code,
                schedule_slot=schedule_slot,
            )
            if not bool(exists_result.get("success")):
                logger.warning(
                    "[finance-cron] 查询调度窗口失败: run_plan_code=%s error=%s",
                    run_plan_code,
                    exists_result.get("error"),
                )
                return
            if bool(exists_result.get("exists")):
                return

            company_token = create_scheduler_auth_token(company_id=company_id)
            result = await trigger_run_plan(
                company_token,
                run_plan_code=run_plan_code,
                trigger_mode="schedule",
                run_context={
                    "schedule_slot": schedule_slot,
                    "scheduler_time_zone": self.config.timezone,
                    "scheduler_triggered_at": due_at.isoformat(),
                    "schedule_type": schedule_type,
                    "schedule_expr": schedule_expr,
                    "operator": "finance-cron",
                },
            )
            if bool(result.get("success")):
                logger.info(
                    "[finance-cron] 运行计划触发成功: run_plan_code=%s schedule_slot=%s",
                    run_plan_code,
                    schedule_slot,
                )
                return
            logger.warning(
                "[finance-cron] 运行计划触发失败: run_plan_code=%s schedule_slot=%s error=%s",
                run_plan_code,
                schedule_slot,
                result.get("error"),
            )
        finally:
            self._inflight_slots.discard(slot_key)

    async def _load_enabled_run_plans(self, scheduler_token: str) -> list[dict[str, Any]]:
        offset = 0
        plans: list[dict[str, Any]] = []
        while True:
            result = await execution_scheduler_list_run_plans(
                scheduler_token,
                limit=self.config.plan_page_size,
                offset=offset,
            )
            if not bool(result.get("success")):
                raise RuntimeError(str(result.get("error") or "查询运行计划失败"))
            batch = [item for item in (result.get("run_plans") or []) if isinstance(item, dict)]
            plans.extend(batch)
            if len(batch) < self.config.plan_page_size:
                break
            offset += self.config.plan_page_size
        return plans

    def _remove_plan_job(self, job_id: str) -> None:
        with suppress_job_lookup_error():
            self.scheduler.remove_job(job_id)
        self._plan_signatures.pop(job_id, None)

    async def refresh_collection_plans(self) -> None:
        scheduler_token = create_scheduler_auth_token()
        result = await data_source_scheduler_list_collection_plans(
            scheduler_token,
            limit=self.config.plan_page_size,
        )
        if not bool(result.get("success")):
            raise RuntimeError(str(result.get("error") or "查询数据集采集计划失败"))
        plans = [item for item in (result.get("collection_plans") or []) if isinstance(item, dict)]

        active_job_ids: set[str] = set()
        for plan in plans:
            job_id = build_collection_job_id(plan)
            signature = build_collection_signature(plan)
            trigger = build_collection_trigger_from_plan(plan, tz=self.timezone)
            if trigger is None:
                self._remove_collection_job(job_id)
                continue

            active_job_ids.add(job_id)
            existing_job = self.scheduler.get_job(job_id)
            if existing_job and self._collection_plan_signatures.get(job_id) == signature:
                continue

            self.scheduler.add_job(
                self.execute_collection_job,
                trigger=trigger,
                id=job_id,
                replace_existing=True,
                kwargs={
                    "company_id": _as_text(plan.get("company_id")),
                    "source_id": _as_text(plan.get("source_id")),
                    "dataset_id": _as_text(plan.get("dataset_id")),
                    "resource_key": _as_text(plan.get("resource_key")),
                    "schedule_type": _as_text(plan.get("schedule_type")),
                    "schedule_expr": _as_text(plan.get("schedule_expr")),
                    "lookback_days": _as_int(
                        plan.get("lookback_days"), default=1, minimum=1, maximum=31
                    ),
                    "force_recollect": _as_bool(plan.get("force_recollect"), default=False),
                    "retry_until": _as_text(plan.get("retry_until")),
                    "date_param": _as_text(plan.get("date_param")) or "biz_date",
                },
                coalesce=True,
                max_instances=1,
                misfire_grace_time=self.config.misfire_grace_seconds,
            )
            self._collection_plan_signatures[job_id] = signature

        for job_id in list(self._collection_plan_signatures.keys()):
            if job_id not in active_job_ids:
                self._remove_collection_job(job_id)

    async def execute_collection_job(
        self,
        *,
        company_id: str,
        source_id: str,
        dataset_id: str,
        resource_key: str,
        schedule_type: str,
        schedule_expr: str,
        lookback_days: int = 1,
        force_recollect: bool = False,
        retry_until: str = "",
        date_param: str = "biz_date",
    ) -> None:
        company_id = _as_text(company_id)
        source_id = _as_text(source_id)
        dataset_id = _as_text(dataset_id)
        resource_key = _as_text(resource_key)
        if not company_id or not source_id or not dataset_id:
            return

        due_at = datetime.now(self.timezone).replace(second=0, microsecond=0)
        schedule_slot = build_schedule_slot(schedule_type, due_at)
        slot_key = (company_id, source_id, dataset_id, schedule_slot)
        if slot_key in self._inflight_collection_slots:
            return

        self._inflight_collection_slots.add(slot_key)
        try:
            company_token = create_scheduler_auth_token(company_id=company_id)
            for biz_date in collection_lookback_dates(
                due_at=due_at, lookback_days=lookback_days
            ):
                idempotency_key = f"collection:{source_id}:{dataset_id}:{schedule_slot}:{biz_date}"
                params: dict[str, Any] = {
                    "schedule_slot": schedule_slot,
                    "schedule_expr": schedule_expr,
                    "scheduler_time_zone": self.config.timezone,
                    "scheduler_triggered_at": due_at.isoformat(),
                    "date_param": date_param or "biz_date",
                }
                if retry_until:
                    params["retry_until"] = retry_until
                if force_recollect:
                    params["force_collection"] = True
                    params["skip_recent_success_reuse"] = True

                result = await data_source_trigger_dataset_collection(
                    company_token,
                    source_id=source_id,
                    dataset_id=dataset_id,
                    resource_key=resource_key,
                    biz_date=biz_date,
                    trigger_mode="schedule",
                    idempotency_key=idempotency_key,
                    params=params,
                )
                if bool(result.get("success")):
                    logger.info(
                        "[finance-cron] 数据集采集触发成功: source_id=%s dataset_id=%s biz_date=%s reused=%s",
                        source_id,
                        dataset_id,
                        biz_date,
                        result.get("reused"),
                    )
                    continue
                logger.warning(
                    "[finance-cron] 数据集采集触发失败: source_id=%s dataset_id=%s biz_date=%s error=%s",
                    source_id,
                    dataset_id,
                    biz_date,
                    result.get("error"),
                )
        finally:
            self._inflight_collection_slots.discard(slot_key)

    def _remove_collection_job(self, job_id: str) -> None:
        with suppress_job_lookup_error():
            self.scheduler.remove_job(job_id)
        self._collection_plan_signatures.pop(job_id, None)


class suppress_job_lookup_error:
    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type, exc, tb) -> bool:
        from apscheduler.jobstores.base import JobLookupError

        return exc_type is not None and issubclass(exc_type, JobLookupError)
