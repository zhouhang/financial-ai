"""execution_* MCP 工具。

提供以下能力：
1. execution_schemes CRUD
2. execution_run_plans CRUD
3. execution_runs CRUD（更新仅支持状态与结果字段）
4. execution_run_exceptions CRUD
5. proc/recon 草稿试跑
"""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import psycopg2
import psycopg2.extras
from mcp import Tool

from auth import db as auth_db
from auth import recon_digest_detail_db, recon_digest_finalizer_db
from auth.jwt_utils import get_user_from_token
from auth.recon_digest_token import (
    build_recon_digest_token,
    verify_recon_digest_token,
    verify_recon_run_exceptions_token,
)
from security_utils import resolve_upload_file_path
from tools.execution_exception_detail_hydration import hydrate_execution_exception_details
from tools.recon_rollup_meta import enrich_plan_meta_with_rollup, has_enabled_rollup
from tools.rule_schema import validate_rule_record


_ALLOWED_SCHEME_TYPES = {"recon"}
_ALLOWED_SCHEDULE_TYPES = {"manual_trigger", "daily", "weekly", "monthly", "cron"}
_ALLOWED_TRIGGER_TYPES = {"chat", "schedule", "api", "manual", "rerun", "enterprise_ai"}
_ALLOWED_ENTRY_MODES = {"file", "dataset"}
_ALLOWED_EXECUTION_STATUS = {"running", "success", "failed"}
_ALLOWED_BINDING_SCOPES = {"execution_scheme", "execution_run_plan", "recon_scheme", "recon_task"}
_DEFAULT_RECON_OUTPUT_SHEETS = {
    "summary": "核对汇总",
    "source_only": "源文件独有",
    "target_only": "目标文件独有",
    "matched_with_diff": "差异记录",
}
logger = logging.getLogger(__name__)


def _load_recon_rule_for_scheme(scheme: dict[str, Any]) -> dict[str, Any]:
    recon_rule_code = _as_text(scheme.get("recon_rule_code"))
    if recon_rule_code:
        from tools.rules import get_rule

        rule_row = get_rule(recon_rule_code)
        rule = rule_row.get("rule") if isinstance(rule_row, dict) else None
        if isinstance(rule, dict):
            return rule
    scheme_meta_json = _safe_dict(scheme.get("scheme_meta_json"))
    return _safe_dict(scheme_meta_json.get("recon_rule_json"))


def _plan_meta_with_inferred_rollup(
    *,
    plan_name: str,
    schedule_type: str,
    plan_meta_json: dict[str, Any] | None,
    scheme: dict[str, Any],
    input_bindings_json: list[dict[str, Any]] | None,
    is_enabled: bool,
) -> tuple[dict[str, Any], str]:
    meta, warnings = enrich_plan_meta_with_rollup(
        plan_name=plan_name,
        schedule_type=schedule_type,
        plan_meta_json=plan_meta_json,
        recon_rule=_load_recon_rule_for_scheme(scheme),
        input_bindings_json=input_bindings_json,
    )
    if is_enabled and schedule_type == "daily" and not has_enabled_rollup(meta):
        meta["rollup"] = {
            "enabled": False,
            "warning": warnings[0] if warnings else "日报 rollup 配置缺失",
        }
    return meta, ""


def create_tools() -> list[Tool]:
    return [
        Tool(
            name="execution_scheme_list",
            description="查询执行方案列表。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "include_disabled": {"type": "boolean"},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_scheme_get",
            description="查询单个执行方案（按 scheme_id 或 scheme_code）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "scheme_id": {"type": "string"},
                    "scheme_code": {"type": "string"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_scheme_create",
            description="创建执行方案。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "scheme_name": {"type": "string"},
                    "scheme_code": {"type": "string"},
                    "scheme_type": {"type": "string"},
                    "description": {"type": "string"},
                    "file_rule_code": {"type": "string"},
                    "proc_rule_code": {"type": "string"},
                    "recon_rule_code": {"type": "string"},
                    "scheme_meta_json": {"type": "object"},
                    "dataset_bindings_json": {"type": "array"},
                    "is_enabled": {"type": "boolean"},
                },
                "required": ["auth_token", "scheme_name"],
            },
        ),
        Tool(
            name="execution_scheme_update",
            description="更新执行方案。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "scheme_id": {"type": "string"},
                    "scheme_name": {"type": "string"},
                    "scheme_type": {"type": "string"},
                    "description": {"type": "string"},
                    "file_rule_code": {"type": "string"},
                    "proc_rule_code": {"type": "string"},
                    "recon_rule_code": {"type": "string"},
                    "scheme_meta_json": {"type": "object"},
                    "dataset_bindings_json": {"type": "array"},
                    "is_enabled": {"type": "boolean"},
                },
                "required": ["auth_token", "scheme_id"],
            },
        ),
        Tool(
            name="execution_scheme_delete",
            description="停用执行方案。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "scheme_id": {"type": "string"},
                },
                "required": ["auth_token", "scheme_id"],
            },
        ),
        Tool(
            name="execution_dataset_binding_replace",
            description="覆盖写入数据集绑定（同 scope+code 下未提交的旧绑定将停用）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "binding_scope": {"type": "string"},
                    "binding_code": {"type": "string"},
                    "binding_name": {"type": "string"},
                    "bindings": {"type": "array"},
                },
                "required": ["auth_token", "binding_scope", "binding_code", "bindings"],
            },
        ),
        Tool(
            name="execution_dataset_binding_list",
            description="查询数据集绑定。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "binding_scope": {"type": "string"},
                    "binding_code": {"type": "string"},
                    "status": {"type": "string"},
                },
                "required": ["auth_token", "binding_scope", "binding_code"],
            },
        ),
        Tool(
            name="execution_dataset_binding_touch_usage",
            description="更新绑定使用统计（usage_count 与 last_used_at）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "binding_scope": {"type": "string"},
                    "binding_code": {"type": "string"},
                    "role_code": {"type": "string"},
                    "data_source_id": {"type": "string"},
                    "resource_key": {"type": "string"},
                },
                "required": ["auth_token", "binding_scope", "binding_code"],
            },
        ),
        Tool(
            name="execution_run_plan_list",
            description="查询执行运行计划列表。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "scheme_code": {"type": "string"},
                    "scheme_id": {"type": "string"},
                    "include_disabled": {"type": "boolean"},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_run_plan_get",
            description="查询单个执行运行计划（按 plan_id 或 plan_code）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "plan_id": {"type": "string"},
                    "run_plan_id": {"type": "string"},
                    "plan_code": {"type": "string"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_scheduler_list_run_plans",
            description="供内部调度器查询全部启用中的运行计划。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_run_exception_list_pending_todo_batches",
            description="供内部调度器查询仍待处理且已建钉钉待办的异常批次（按 run+owner+todo 去重）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "limit": {"type": "integer"},
                    "max_age_days": {"type": "integer"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_scheduler_get_slot_run",
            description="供内部调度器按 company_id + plan_code + schedule_slot 查询是否已触发。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "company_id": {"type": "string"},
                    "plan_code": {"type": "string"},
                    "schedule_slot": {"type": "string"},
                },
                "required": ["auth_token", "company_id", "plan_code", "schedule_slot"],
            },
        ),
        Tool(
            name="execution_run_plan_create",
            description="创建执行运行计划。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "plan_name": {"type": "string"},
                    "plan_code": {"type": "string"},
                    "scheme_code": {"type": "string"},
                    "schedule_type": {"type": "string"},
                    "schedule_expr": {"type": "string"},
                    "biz_date_offset": {"type": "string"},
                    "input_bindings_json": {"type": "array"},
                    "dataset_bindings_json": {"type": "array"},
                    "channel_config_id": {"type": "string"},
                    "owner_mapping_json": {"type": "object"},
                    "plan_meta_json": {"type": "object"},
                    "is_enabled": {"type": "boolean"},
                },
                "required": ["auth_token", "plan_name", "scheme_code"],
            },
        ),
        Tool(
            name="execution_run_plan_update",
            description="更新执行运行计划。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "plan_id": {"type": "string"},
                    "run_plan_id": {"type": "string"},
                    "plan_name": {"type": "string"},
                    "scheme_code": {"type": "string"},
                    "schedule_type": {"type": "string"},
                    "schedule_expr": {"type": "string"},
                    "biz_date_offset": {"type": "string"},
                    "input_bindings_json": {"type": "array"},
                    "dataset_bindings_json": {"type": "array"},
                    "channel_config_id": {"type": "string"},
                    "owner_mapping_json": {"type": "object"},
                    "plan_meta_json": {"type": "object"},
                    "is_enabled": {"type": "boolean"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_run_plan_delete",
            description="停用执行运行计划。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "plan_id": {"type": "string"},
                    "run_plan_id": {"type": "string"},
                    "plan_code": {"type": "string"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_run_list",
            description="查询执行记录列表。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "scheme_code": {"type": "string"},
                    "scheme_id": {"type": "string"},
                    "plan_code": {"type": "string"},
                    "run_plan_id": {"type": "string"},
                    "keyword": {"type": "string"},
                    "started_at_from": {"type": "string"},
                    "started_at_to": {"type": "string"},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_run_get",
            description="查询单个执行记录（按 run_id 或 run_code）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "run_id": {"type": "string"},
                    "run_code": {"type": "string"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_run_create",
            description="创建执行记录。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "run_code": {"type": "string"},
                    "scheme_code": {"type": "string"},
                    "plan_code": {"type": "string"},
                    "scheme_type": {"type": "string"},
                    "trigger_type": {"type": "string"},
                    "entry_mode": {"type": "string"},
                    "execution_status": {"type": "string"},
                    "failed_stage": {"type": "string"},
                    "failed_reason": {"type": "string"},
                    "run_context_json": {"type": "object"},
                    "source_snapshot_json": {"type": "object"},
                    "subtasks_json": {"type": "array"},
                    "proc_result_json": {"type": "object"},
                    "recon_result_summary_json": {"type": "object"},
                    "artifacts_json": {"type": "object"},
                    "anomaly_count": {"type": "integer"},
                    "started_at_now": {"type": "boolean"},
                    "finished_at_now": {"type": "boolean"},
                },
                "required": ["auth_token", "scheme_code"],
            },
        ),
        Tool(
            name="execution_run_update",
            description="更新执行记录。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "run_id": {"type": "string"},
                    "execution_status": {"type": "string"},
                    "failed_stage": {"type": "string"},
                    "failed_reason": {"type": "string"},
                    "run_context_json": {"type": "object"},
                    "source_snapshot_json": {"type": "object"},
                    "subtasks_json": {"type": "array"},
                    "proc_result_json": {"type": "object"},
                    "recon_result_summary_json": {"type": "object"},
                    "artifacts_json": {"type": "object"},
                    "anomaly_count": {"type": "integer"},
                    "started_at_now": {"type": "boolean"},
                    "finished_at_now": {"type": "boolean"},
                    "restart_started_at_now": {"type": "boolean"},
                    "reset_finished_at": {"type": "boolean"},
                },
                "required": ["auth_token", "run_id"],
            },
        ),
        Tool(
            name="execution_run_delete",
            description="删除执行记录，并级联清理该运行记录下的异常。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "run_id": {"type": "string"},
                },
                "required": ["auth_token", "run_id"],
            },
        ),
        Tool(
            name="execution_run_exceptions",
            description="按 run_id 查询执行异常列表。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "run_id": {"type": "string"},
                    "run_code": {"type": "string"},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="execution_run_public_exception_bundle",
            description="公开只读查询一次执行运行及其异常明细，用于钉钉分享链接。",
            inputSchema={
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "owner_identifier": {"type": "string"},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                },
                "required": ["run_id"],
            },
        ),
        Tool(
            name="recon_digest_public_bundle",
            description="公开 token 查询对账日报详情页 bundle。",
            inputSchema={
                "type": "object",
                "properties": {
                    "token": {"type": "string"},
                    "view": {"type": "string", "enum": ["boss", "finance"]},
                    "line_limit": {"type": "integer"},
                },
                "required": ["token", "view"],
            },
        ),
        Tool(
            name="recon_digest_public_export",
            description="公开 token 导出财务详情页差异底稿（取全量，不受展示截断影响）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "token": {"type": "string"},
                    "view": {"type": "string", "enum": ["finance"]},
                    "recon_type": {"type": "string"},
                },
                "required": ["token", "view"],
            },
        ),
        Tool(
            name="recon_digest_detail_link_create",
            description="为已生成 digest 创建老板/财务详情页公开链接 token。",
            inputSchema={
                "type": "object",
                "properties": {
                    "digest_id": {"type": "string"},
                    "auth_token": {"type": "string"},
                    "view": {"type": "string", "enum": ["boss", "finance"]},
                    "biz_date": {"type": "string"},
                    "domain": {"type": "string"},
                    "ttl_seconds": {"type": "integer"},
                    "public_base_url": {"type": "string"},
                },
                "required": ["auth_token", "digest_id", "view", "biz_date", "domain"],
            },
        ),
        Tool(
            name="recon_digest_subscription_upsert",
            description="创建或更新老板/财务对账日报订阅。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "company_id": {"type": "string"},
                    "subscription_id": {"type": "string"},
                    "domain": {"type": "string"},
                    "view": {"type": "string", "enum": ["boss", "finance"]},
                    "period": {"type": "string"},
                    "scope": {"type": "object"},
                    "channel_config_id": {"type": "string"},
                    "target_type": {"type": "string"},
                    "recipient_json": {"type": "object"},
                    "conversation_id": {"type": "string"},
                    "send_window": {"type": "object"},
                    "failure_recipients": {"type": "array"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["auth_token", "view"],
            },
        ),
        Tool(
            name="recon_digest_subscription_list",
            description="查询老板/财务对账日报订阅。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "company_id": {"type": "string"},
                    "period": {"type": "string"},
                    "view": {"type": "string"},
                },
                "required": ["auth_token"],
            },
        ),
        Tool(
            name="recon_digest_finalize_daily",
            description="按公司+业务日执行对账日报完整性闸门并幂等生成 digest。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "company_id": {"type": "string"},
                    "biz_date": {"type": "string"},
                    "view": {"type": "string"},
                    "dry_run": {"type": "boolean"},
                },
                "required": ["auth_token", "biz_date"],
            },
        ),
        Tool(
            name="recon_digest_delivery_record",
            description="记录对账日报投递结果并更新 digest delivered 状态。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "company_id": {"type": "string"},
                    "digest_id": {"type": "string"},
                    "subscription_id": {"type": "string"},
                    "view": {"type": "string"},
                    "status": {"type": "string"},
                    "reason": {"type": "string"},
                    "error": {"type": "string"},
                    "message_id": {"type": "string"},
                    "detail_url": {"type": "string"},
                    "raw_result": {"type": "object"},
                },
                "required": ["auth_token", "digest_id", "subscription_id", "view", "status"],
            },
        ),
        Tool(
            name="execution_run_exception_get",
            description="查询单个执行异常。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "exception_id": {"type": "string"},
                },
                "required": ["auth_token", "exception_id"],
            },
        ),
        Tool(
            name="execution_run_exception_clear_by_run",
            description="删除指定执行记录下的异常派生数据，用于原地重试成功后写入新异常前清理旧异常。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "run_id": {"type": "string"},
                },
                "required": ["auth_token", "run_id"],
            },
        ),
        Tool(
            name="execution_run_exception_create",
            description="创建或幂等更新执行异常。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "run_id": {"type": "string"},
                    "scheme_code": {"type": "string"},
                    "anomaly_key": {"type": "string"},
                    "anomaly_type": {"type": "string"},
                    "summary": {"type": "string"},
                    "detail_json": {"type": "object"},
                    "owner_name": {"type": "string"},
                    "owner_identifier": {"type": "string"},
                    "owner_contact_json": {"type": "object"},
                    "reminder_status": {"type": "string"},
                    "processing_status": {"type": "string"},
                    "fix_status": {"type": "string"},
                    "latest_feedback": {"type": "string"},
                    "feedback_json": {"type": "object"},
                    "is_closed": {"type": "boolean"},
                },
                "required": ["auth_token", "run_id", "anomaly_key", "anomaly_type", "summary"],
            },
        ),
        Tool(
            name="execution_run_exception_bulk_create",
            description="批量创建或幂等更新执行异常（高性能批量接口，内部每1000条一批）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "run_id": {"type": "string"},
                    "scheme_code": {"type": "string"},
                    "exceptions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "anomaly_key": {"type": "string"},
                                "anomaly_type": {"type": "string"},
                                "summary": {"type": "string"},
                                "detail_json": {"type": "object"},
                                "owner_name": {"type": "string"},
                                "owner_identifier": {"type": "string"},
                                "owner_contact_json": {"type": "object"},
                                "reminder_status": {"type": "string"},
                                "processing_status": {"type": "string"},
                                "fix_status": {"type": "string"},
                                "latest_feedback": {"type": "string"},
                                "feedback_json": {"type": "object"},
                                "is_closed": {"type": "boolean"},
                            },
                            "required": ["anomaly_key", "anomaly_type", "summary"],
                        },
                    },
                },
                "required": ["auth_token", "run_id", "exceptions"],
            },
        ),
        Tool(
            name="execution_run_exception_update",
            description="更新执行异常。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "exception_id": {"type": "string"},
                    "owner_name": {"type": "string"},
                    "owner_identifier": {"type": "string"},
                    "owner_contact_json": {"type": "object"},
                    "reminder_status": {"type": "string"},
                    "processing_status": {"type": "string"},
                    "fix_status": {"type": "string"},
                    "latest_feedback": {"type": "string"},
                    "feedback_json": {"type": "object"},
                    "is_closed": {"type": "boolean"},
                },
                "required": ["auth_token", "exception_id"],
            },
        ),
        Tool(
            name="execution_run_exception_bulk_update_by_owner",
            description="按 run_id + owner_identifier 批量更新执行异常状态。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "company_id": {"type": "string"},
                    "run_id": {"type": "string"},
                    "owner_identifier": {"type": "string"},
                    "reminder_status": {"type": "string"},
                    "processing_status": {"type": "string"},
                    "fix_status": {"type": "string"},
                    "latest_feedback": {"type": "string"},
                    "feedback_json": {"type": "object"},
                },
                "required": ["auth_token", "run_id"],
            },
        ),
        Tool(
            name="recon_diff_digestion",
            description=(
                "差异消化:对历史对账 run 的未关闭异常,用当前全量两侧数据重判,"
                "resolved 关闭/reclassified 改类型/kept +轮次,并原地更新该 run 的 summary。"
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "worker_token": {"type": "string"},
                    "run_id": {"type": "string"},
                },
                "required": ["worker_token", "run_id"],
            },
        ),
        Tool(
            name="execution_proc_draft_trial",
            description="proc 草稿试跑（规则结构校验 + steps 运行验证，不落库）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "proc_rule_json": {"type": "object"},
                    "input_plan_json": {"type": "object"},
                    "uploaded_files": {"type": "array"},
                    "sample_datasets": {"type": "array"},
                },
                "required": ["auth_token", "proc_rule_json"],
            },
        ),
        Tool(
            name="execution_recon_draft_trial",
            description="recon 草稿试跑（规则结构校验 + 真实对账试跑，不落库）。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "recon_rule_json": {"type": "object"},
                    "validated_inputs": {"type": "array"},
                    "sample_datasets": {"type": "array"},
                },
                "required": ["auth_token", "recon_rule_json"],
            },
        ),
        Tool(
            name="execution_proc_rule_compatibility_check",
            description="检查 proc 规则与当前样例数据集结构是否兼容。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "proc_rule_json": {"type": "object"},
                    "sample_datasets": {"type": "array"},
                },
                "required": ["auth_token", "proc_rule_json"],
            },
        ),
        Tool(
            name="execution_recon_rule_compatibility_check",
            description="检查 recon 规则与当前整理后样例数据结构是否兼容。",
            inputSchema={
                "type": "object",
                "properties": {
                    "auth_token": {"type": "string"},
                    "recon_rule_json": {"type": "object"},
                    "sample_datasets": {"type": "array"},
                },
                "required": ["auth_token", "recon_rule_json"],
            },
        ),
    ]


def _dict_or_empty(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


async def handle_tool_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        if name == "execution_scheme_list":
            return _scheme_list(arguments)
        if name == "execution_scheme_get":
            return _scheme_get(arguments)
        if name == "execution_scheme_create":
            return _scheme_create(arguments)
        if name == "execution_scheme_update":
            return _scheme_update(arguments)
        if name == "execution_scheme_delete":
            return _scheme_delete(arguments)
        if name == "execution_dataset_binding_replace":
            return _dataset_binding_replace(arguments)
        if name == "execution_dataset_binding_list":
            return _dataset_binding_list(arguments)
        if name == "execution_dataset_binding_touch_usage":
            return _dataset_binding_touch_usage(arguments)
        if name == "execution_run_plan_list":
            return _plan_list(arguments)
        if name == "execution_run_plan_get":
            return _plan_get(arguments)
        if name == "execution_scheduler_list_run_plans":
            return _scheduler_list_run_plans(arguments)
        if name == "execution_scheduler_get_slot_run":
            return _scheduler_get_slot_run(arguments)
        if name == "execution_run_plan_create":
            return _plan_create(arguments)
        if name == "execution_run_plan_update":
            return _plan_update(arguments)
        if name == "execution_run_plan_delete":
            return _plan_delete(arguments)
        if name == "execution_run_list":
            return _run_list(arguments)
        if name == "execution_run_get":
            return _run_get(arguments)
        if name == "execution_run_create":
            return _run_create(arguments)
        if name == "execution_run_update":
            return _run_update(arguments)
        if name == "execution_run_delete":
            return _run_delete(arguments)
        if name == "execution_run_exceptions":
            return _run_exceptions(arguments)
        if name == "execution_run_public_exception_bundle":
            return _run_public_exception_bundle(arguments)
        if name == "recon_digest_public_bundle":
            return _recon_digest_public_bundle(arguments)
        if name == "recon_digest_public_export":
            return _recon_digest_public_export(arguments)
        if name == "recon_digest_detail_link_create":
            return _recon_digest_detail_link_create(arguments)
        if name == "recon_digest_subscription_upsert":
            return _recon_digest_subscription_upsert(arguments)
        if name == "recon_digest_subscription_list":
            return _recon_digest_subscription_list(arguments)
        if name == "recon_digest_finalize_daily":
            return _recon_digest_finalize_daily(arguments)
        if name == "recon_digest_delivery_record":
            return _recon_digest_delivery_record(arguments)
        if name == "execution_run_exception_get":
            return _exception_get(arguments)
        if name == "execution_run_exception_clear_by_run":
            return _run_exception_clear_by_run(arguments)
        if name == "execution_run_exception_create":
            return _exception_create(arguments)
        if name == "execution_run_exception_bulk_create":
            return _exception_bulk_create(arguments)
        if name == "execution_run_exception_update":
            return _exception_update(arguments)
        if name == "execution_run_exception_bulk_update_by_owner":
            return _exception_bulk_update_by_owner(arguments)
        if name == "execution_run_exception_list_pending_todo_batches":
            return _scheduler_list_pending_todo_batches(arguments)
        if name == "recon_diff_digestion":
            return _handle_recon_diff_digestion(arguments)
        if name == "execution_proc_draft_trial":
            return _proc_draft_trial(arguments)
        if name == "execution_recon_draft_trial":
            return _recon_draft_trial(arguments)
        if name == "execution_proc_rule_compatibility_check":
            return _proc_rule_compatibility_check(arguments)
        if name == "execution_recon_rule_compatibility_check":
            return _recon_rule_compatibility_check(arguments)
        return {"success": False, "error": f"未知工具: {name}"}
    except ValueError as exc:
        return {"success": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"execution 工具调用失败: {exc}"}


def _require_user(auth_token: str) -> dict[str, Any]:
    token = str(auth_token or "").strip()
    if not token:
        raise ValueError("未提供认证 token，请先登录")
    user = get_user_from_token(token)
    if not user:
        raise ValueError("token 无效或已过期，请重新登录")
    if not user.get("company_id"):
        raise ValueError("当前用户未绑定公司")
    return user


def _require_scheduler_user(auth_token: str) -> dict[str, Any]:
    token = str(auth_token or "").strip()
    if not token:
        raise ValueError("未提供认证 token")
    user = get_user_from_token(token)
    if not user:
        raise ValueError("token 无效或已过期")
    role = str(user.get("role") or "").strip().lower()
    if role not in {"system", "scheduler"}:
        raise ValueError("当前 token 无权限执行调度器内部调用")
    return user


def _resolve_write_company_id(auth_token: str, explicit_company_id: str = "") -> str:
    """解析批量写操作的目标公司。

    - 普通用户：强制使用 token 内的 company_id，忽略入参，杜绝跨租户写。
    - 调度器/系统 token（无公司绑定）：使用入参 company_id（由调度端按批次提供）。
    """
    token = str(auth_token or "").strip()
    if not token:
        raise ValueError("未提供认证 token，请先登录")
    user = get_user_from_token(token)
    if not user:
        raise ValueError("token 无效或已过期，请重新登录")
    role = str(user.get("role") or "").strip().lower()
    if role in {"system", "scheduler"}:
        company_id = str(explicit_company_id or user.get("company_id") or "").strip()
        if not company_id:
            raise ValueError("调度器调用缺少 company_id")
        return company_id
    company_id = str(user.get("company_id") or "").strip()
    if not company_id:
        raise ValueError("当前用户未绑定公司")
    return company_id


def _safe_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _safe_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _flatten_input_plan_entries(input_plan_json: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(input_plan_json, dict):
        return []
    datasets = input_plan_json.get("datasets")
    if isinstance(datasets, list):
        return [item for item in datasets if isinstance(item, dict)]
    entries: list[dict[str, Any]] = []
    for plan in _safe_list(input_plan_json.get("plans")):
        if isinstance(plan, dict):
            entries.extend([item for item in _safe_list(plan.get("datasets")) if isinstance(item, dict)])
    return entries


def _resolve_sample_origin(value: Any, *, fallback: str) -> str:
    origin = _as_text(value).lower()
    return origin or fallback


def _normalize_recon_output_rule(rule_json: dict[str, Any]) -> dict[str, Any]:
    normalized_rule = copy.deepcopy(rule_json)
    rules = normalized_rule.get("rules")
    if not isinstance(rules, list):
        return normalized_rule

    for item in rules:
        if not isinstance(item, dict):
            continue
        output = item.get("output")
        if not isinstance(output, dict):
            output = {}
            item["output"] = output
        sheets = output.get("sheets")
        output["sheets"] = _normalize_recon_output_sheets(sheets)
    return normalized_rule


def _normalize_recon_output_sheets(raw_sheets: Any) -> dict[str, dict[str, Any]]:
    if isinstance(raw_sheets, list):
        enabled_keys: set[str] = set()
        custom_names: dict[str, str] = {}
        for item in raw_sheets:
            if isinstance(item, str):
                key = item.strip()
                if key in _DEFAULT_RECON_OUTPUT_SHEETS:
                    enabled_keys.add(key)
                continue
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or item.get("type") or item.get("sheet") or item.get("name") or "").strip()
            if key not in _DEFAULT_RECON_OUTPUT_SHEETS:
                continue
            enabled_keys.add(key)
            custom_name = str(item.get("name") or "").strip()
            if custom_name:
                custom_names[key] = custom_name
        normalized = {
            key: {
                "name": custom_names.get(key, default_name),
                "enabled": key in enabled_keys,
            }
            for key, default_name in _DEFAULT_RECON_OUTPUT_SHEETS.items()
        }
    else:
        config_dict = raw_sheets if isinstance(raw_sheets, dict) else {}
        normalized = {}
        for key, default_name in _DEFAULT_RECON_OUTPUT_SHEETS.items():
            raw_item = config_dict.get(key)
            if isinstance(raw_item, str):
                normalized[key] = {"name": raw_item.strip() or default_name, "enabled": True}
                continue
            if raw_item is False:
                normalized[key] = {"name": default_name, "enabled": False}
                continue
            raw_dict = raw_item if isinstance(raw_item, dict) else {}
            normalized[key] = {
                "name": str(raw_dict.get("name") or "").strip() or default_name,
                "enabled": bool(raw_dict.get("enabled", True)),
            }
    if not any(bool(item.get("enabled")) for item in normalized.values()):
        normalized["summary"] = {"name": _DEFAULT_RECON_OUTPUT_SHEETS["summary"], "enabled": True}
    return normalized


def _as_text(value: Any) -> str:
    return str(value or "").strip()


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = _as_text(value).lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return default


def _as_int(value: Any, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = default
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def _normalize_optional_uuid(value: Any) -> str | None:
    text = _as_text(value)
    return text or None


def _is_nullish_scalar(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except Exception:
        return False


def _preview_value(value: Any) -> str | int | float | None:
    if hasattr(value, "item") and not isinstance(value, (str, bytes, bytearray)):
        try:
            value = value.item()
        except Exception:
            pass
    if _is_nullish_scalar(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime().isoformat(sep=" ")
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return float(round(value, 6))
    return str(value)


def _rows_to_preview_rows(rows: list[dict[str, Any]], *, limit: int | None = 3) -> list[dict[str, Any]]:
    preview_rows: list[dict[str, Any]] = []
    selected_rows = rows if limit is None else rows[:limit]
    for raw_row in selected_rows:
        row = _safe_dict(raw_row)
        preview_rows.append({str(key): _preview_value(value) for key, value in row.items()})
    return preview_rows


def _dataframe_to_preview_rows(df: pd.DataFrame, *, limit: int | None = 3) -> list[dict[str, Any]]:
    selected_df = df if limit is None else df.head(limit)
    records = selected_df.to_dict(orient="records")
    return _rows_to_preview_rows([_safe_dict(item) for item in records], limit=None)


def _rows_to_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    normalized_rows: list[dict[str, Any]] = []
    column_order: list[str] = []
    for raw_row in rows:
        if not isinstance(raw_row, dict):
            continue
        normalized_row: dict[str, Any] = {}
        for key, value in raw_row.items():
            column_name = str(key)
            normalized_row[column_name] = value
            if column_name not in column_order:
                column_order.append(column_name)
        normalized_rows.append(normalized_row)
    if not normalized_rows:
        return pd.DataFrame()
    return pd.DataFrame(normalized_rows).reindex(columns=column_order)


def _read_preview_dataframe(file_path: str) -> pd.DataFrame:
    path = resolve_upload_file_path(file_path)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        try:
            return pd.read_csv(path, encoding="utf-8-sig")
        except UnicodeDecodeError:
            import chardet

            with open(path, "rb") as file:
                encoding = chardet.detect(file.read()).get("encoding", "gbk")
            return pd.read_csv(path, encoding=encoding)
    if suffix in {".xlsx", ".xls", ".xlsm", ".xlsb"}:
        return pd.read_excel(path, dtype=object)
    raise ValueError(f"不支持的试跑输入文件格式: {suffix}")


def _read_output_dataframe(file_path: str) -> pd.DataFrame:
    path = Path(file_path)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(path, encoding="utf-8-sig")
    if suffix in {".xlsx", ".xls", ".xlsm", ".xlsb"}:
        return pd.read_excel(path, dtype=object)
    raise ValueError(f"不支持的试跑输出文件格式: {suffix}")


def _infer_preview_side(value: Any) -> str:
    text = _as_text(value).lower()
    if text.startswith("right"):
        return "right"
    if text.startswith("left"):
        return "left"
    return "left"


def _format_trial_errors(errors: list[Any]) -> list[dict[str, Any]]:
    formatted: list[dict[str, Any]] = []
    for item in errors:
        if isinstance(item, dict):
            formatted.append(item)
        elif item is not None:
            formatted.append({"message": _as_text(item)})
    return formatted


def _extract_dataset_semantic_profile(item: dict[str, Any]) -> dict[str, Any]:
    direct_profile = _safe_dict(item.get("semantic_profile"))
    if direct_profile:
        return direct_profile
    for container_key in ("meta", "metadata", "dataset_meta"):
        container = _safe_dict(item.get(container_key))
        profile = _safe_dict(container.get("semantic_profile"))
        if profile:
            return profile
    return {}


def _normalize_label_map(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, str] = {}
    for raw_name, display_name in raw.items():
        key = _as_text(raw_name).strip()
        if not key:
            continue
        display = _as_text(display_name).strip() or key
        normalized[key] = display
    return normalized


def _build_dataset_field_label_map(item: dict[str, Any]) -> dict[str, str]:
    profile = _extract_dataset_semantic_profile(item)
    field_label_map: dict[str, str] = {}
    field_label_map.update(_normalize_label_map(profile.get("field_label_map")))
    field_label_map.update(_normalize_label_map(item.get("field_label_map")))

    candidate_fields: list[dict[str, Any]] = []
    for key in ("fields", "semantic_fields"):
        candidate_fields.extend(
            field
            for field in _safe_list(item.get(key))
            if isinstance(field, dict)
        )
    candidate_fields.extend(
        field
        for field in _safe_list(profile.get("fields"))
        if isinstance(field, dict)
    )
    for field in candidate_fields:
        raw_name = _as_text(
            field.get("raw_name")
            or field.get("field_name")
            or field.get("name")
            or field.get("key")
        ).strip()
        if not raw_name:
            continue
        display_name = _as_text(
            field.get("display_name")
            or field.get("display_name_zh")
            or field.get("label")
            or field_label_map.get(raw_name)
        ).strip()
        if display_name:
            field_label_map[raw_name] = display_name
        else:
            field_label_map.setdefault(raw_name, raw_name)

    for row in _safe_list(item.get("sample_rows"))[:3]:
        if not isinstance(row, dict):
            continue
        for key in row.keys():
            raw_name = _as_text(key).strip()
            if raw_name:
                field_label_map.setdefault(raw_name, raw_name)
    return field_label_map


def _schema_summary_has_fields(schema_summary: Any) -> bool:
    summary = _safe_dict(schema_summary)
    for key in ("columns", "fields", "semantic_fields"):
        for item in _safe_list(summary.get(key)):
            item_dict = _safe_dict(item)
            if _as_text(
                item_dict.get("name")
                or item_dict.get("column_name")
                or item_dict.get("raw_name")
                or item_dict.get("field_name")
                or item_dict.get("key")
            ):
                return True
    technical_keys = {"storage", "source_type", "dataset_source_type", "loader", "source"}
    return any(key not in technical_keys for key in summary.keys())


def _normalized_text_list(value: Any) -> list[str]:
    return [text for text in (_as_text(item) for item in _safe_list(value)) if text]


def _dataset_key_fields(dataset_row: dict[str, Any]) -> list[str]:
    profile = _extract_dataset_semantic_profile(dataset_row)
    for container in (
        profile,
        _safe_dict(dataset_row.get("meta")),
        _safe_dict(dataset_row.get("schema_summary")),
        _safe_dict(dataset_row.get("extract_config")),
    ):
        fields = _normalized_text_list(container.get("key_fields"))
        if fields:
            return fields
    return []


def _infer_source_kind_from_dataset(dataset_row: dict[str, Any]) -> str:
    for container_key in ("extract_config", "meta", "schema_summary"):
        container = _safe_dict(dataset_row.get(container_key))
        registration_kind = _as_text(container.get("registration_kind")).lower()
        source_type = _as_text(container.get("source_type") or container.get("dataset_source_type")).lower()
        storage = _as_text(container.get("storage")).lower()
        if registration_kind == "browser_playbook" or source_type == "browser_collection_records":
            return "browser_playbook"
        if storage == "platform_order_lines" or storage == "platform_alipay_bill_lines":
            return "platform_oauth"
    return ""


def _resolve_dataset_for_scheme_binding(
    *,
    company_id: str,
    binding: dict[str, Any],
    cache_by_id: dict[str, dict[str, Any] | None],
    cache_by_source_resource: dict[tuple[str, str], dict[str, Any] | None],
) -> dict[str, Any] | None:
    dataset_id = _as_text(binding.get("dataset_id") or binding.get("id"))
    if dataset_id:
        if dataset_id not in cache_by_id:
            cache_by_id[dataset_id] = auth_db.get_unified_data_source_dataset_by_id(
                company_id=company_id,
                dataset_id=dataset_id,
            )
        dataset = cache_by_id.get(dataset_id)
        if dataset:
            return dataset

    data_source_id = _as_text(binding.get("data_source_id") or binding.get("source_id"))
    if not data_source_id:
        return None
    resource_candidates: list[str] = []
    for value in (binding.get("resource_key"), binding.get("table_name"), binding.get("dataset_code")):
        resource_key = _as_text(value)
        if resource_key and resource_key not in resource_candidates:
            resource_candidates.append(resource_key)

    for resource_key in resource_candidates:
        cache_key = (data_source_id, resource_key)
        if cache_key not in cache_by_source_resource:
            cache_by_source_resource[cache_key] = auth_db.get_unified_data_source_dataset_by_source_resource(
                company_id=company_id,
                data_source_id=data_source_id,
                resource_key=resource_key,
            )
        dataset = cache_by_source_resource.get(cache_key)
        if dataset:
            return dataset
    return None


def _hydrate_scheme_binding_with_current_dataset(
    *,
    company_id: str,
    raw_binding: Any,
    cache_by_id: dict[str, dict[str, Any] | None],
    cache_by_source_resource: dict[tuple[str, str], dict[str, Any] | None],
) -> Any:
    if not isinstance(raw_binding, dict):
        return raw_binding
    binding = copy.deepcopy(raw_binding)
    dataset = _resolve_dataset_for_scheme_binding(
        company_id=company_id,
        binding=binding,
        cache_by_id=cache_by_id,
        cache_by_source_resource=cache_by_source_resource,
    )
    if not dataset:
        return binding

    current_schema = _safe_dict(dataset.get("schema_summary"))
    existing_schema = _safe_dict(binding.get("schema_summary") or binding.get("schemaSummary"))
    if current_schema and (_schema_summary_has_fields(current_schema) or not _schema_summary_has_fields(existing_schema)):
        binding["schema_summary"] = current_schema

    current_extract_config = _safe_dict(dataset.get("extract_config"))
    if current_extract_config:
        binding["extract_config"] = {
            **current_extract_config,
            **_safe_dict(binding.get("extract_config") or binding.get("extractConfig")),
        }

    current_label_map = _build_dataset_field_label_map(dataset)
    existing_label_map = _normalize_label_map(binding.get("field_label_map"))
    if current_label_map or existing_label_map:
        binding["field_label_map"] = {**current_label_map, **existing_label_map}

    if not _normalized_text_list(binding.get("key_fields")):
        key_fields = _dataset_key_fields(dataset)
        if key_fields:
            binding["key_fields"] = key_fields

    semantic_profile = _extract_dataset_semantic_profile(dataset)
    fill_if_missing = {
        "dataset_id": dataset.get("id"),
        "dataset_name": dataset.get("dataset_name"),
        "business_name": semantic_profile.get("business_name") or dataset.get("dataset_name"),
        "data_source_id": dataset.get("data_source_id"),
        "dataset_code": dataset.get("dataset_code"),
        "resource_key": dataset.get("resource_key"),
        "dataset_kind": dataset.get("dataset_kind"),
        "source_kind": _infer_source_kind_from_dataset(dataset),
    }
    for key, value in fill_if_missing.items():
        if _as_text(value) and not _as_text(binding.get(key)):
            binding[key] = value

    return binding


def _hydrate_execution_scheme_dataset_snapshots(company_id: str, item: dict[str, Any]) -> dict[str, Any]:
    """Refresh scheme dataset snapshots from the current dataset catalog."""
    hydrated = copy.deepcopy(item)
    scheme_meta = _safe_dict(hydrated.get("scheme_meta_json"))
    if not scheme_meta:
        return hydrated

    cache_by_id: dict[str, dict[str, Any] | None] = {}
    cache_by_source_resource: dict[tuple[str, str], dict[str, Any] | None] = {}

    def hydrate_rows(rows: Any) -> list[Any]:
        return [
            _hydrate_scheme_binding_with_current_dataset(
                company_id=company_id,
                raw_binding=row,
                cache_by_id=cache_by_id,
                cache_by_source_resource=cache_by_source_resource,
            )
            for row in _safe_list(rows)
        ]

    dataset_bindings = _safe_dict(scheme_meta.get("dataset_bindings"))
    if dataset_bindings:
        hydrated_bindings = copy.deepcopy(dataset_bindings)
        for side in ("left", "right"):
            if isinstance(dataset_bindings.get(side), list):
                hydrated_bindings[side] = hydrate_rows(dataset_bindings.get(side))
        scheme_meta["dataset_bindings"] = hydrated_bindings

    for key in ("left_sources", "right_sources"):
        if isinstance(scheme_meta.get(key), list):
            scheme_meta[key] = hydrate_rows(scheme_meta.get(key))

    hydrated["scheme_meta_json"] = scheme_meta
    return hydrated


def _build_proc_trial_inputs(
    *,
    uploaded_files: list[dict[str, Any]],
    sample_datasets: list[dict[str, Any]],
    input_plan_json: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, pd.DataFrame], list[dict[str, Any]], list[str], str | None]:
    validated_files: list[dict[str, Any]] = []
    preloaded_frames: dict[str, pd.DataFrame] = {}
    source_samples: list[dict[str, Any]] = []
    warnings: list[str] = []
    temp_input_dir: str | None = None

    for item in uploaded_files:
        file_path = _as_text(item.get("file_path"))
        table_name = _as_text(item.get("table_name"))
        if not file_path or not table_name:
            continue
        file_name = _as_text(item.get("file_name")) or Path(file_path).name
        validated_files.append(
            {
                "file_name": file_name,
                "file_path": file_path,
                "table_name": table_name,
            }
        )
        preview_rows: list[dict[str, Any]] = []
        try:
            preview_rows = _dataframe_to_preview_rows(_read_preview_dataframe(file_path))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"读取上传文件 {file_name} 抽样失败：{exc}")
        source_samples.append(
            {
                "side": _infer_preview_side(item.get("side") or table_name),
                "table_name": table_name,
                "display_name": _as_text(item.get("display_name") or file_name or table_name),
                "source_id": _as_text(item.get("source_id") or file_name or table_name),
                "sample_origin": "uploaded_file",
                "rows": preview_rows,
            }
        )

    dataset_rows = [item for item in sample_datasets if isinstance(item, dict)]
    input_plan_entries = _flatten_input_plan_entries(input_plan_json or {})
    if dataset_rows and input_plan_entries:
        _append_input_plan_sample_frames(
            entries=input_plan_entries,
            dataset_rows=dataset_rows,
            preloaded_frames=preloaded_frames,
            source_samples=source_samples,
            warnings=warnings,
        )
        return validated_files, preloaded_frames, source_samples, warnings, temp_input_dir

    if dataset_rows:
        for index, item in enumerate(dataset_rows, start=1):
            table_name = _as_text(
                item.get("table_name")
                or item.get("resource_key")
                or item.get("dataset_code")
                or item.get("dataset_name")
                or item.get("source_id")
            )
            if not table_name:
                warnings.append(f"第 {index} 个样本数据集缺少 table_name，已跳过。")
                continue
            sample_rows = [
                _safe_dict(row)
                for row in _safe_list(item.get("sample_rows"))
                if isinstance(row, dict)
            ]
            if not sample_rows:
                warnings.append(f"{table_name} 未提供 sample_rows，已跳过。")
                continue
            if table_name in preloaded_frames:
                warnings.append(f"{table_name} 提供了多份样例数据，已使用最后一份。")
            preloaded_frames[table_name] = _rows_to_dataframe(sample_rows)
            snapshot_id = _as_text(item.get("snapshot_id"))
            field_label_map = _build_dataset_field_label_map(item)
            display_name = _as_text(
                item.get("business_name")
                or item.get("display_name")
                or item.get("dataset_name")
                or table_name
            )
            source_samples.append(
                {
                    "side": _infer_preview_side(item.get("side") or table_name),
                    "table_name": table_name,
                    "display_name": display_name,
                    "source_id": _as_text(item.get("source_id") or item.get("source_key") or table_name),
                    "sample_origin": _resolve_sample_origin(item.get("sample_origin"), fallback="sample_rows"),
                    **({"snapshot_id": snapshot_id} if snapshot_id else {}),
                    "field_label_map": field_label_map,
                    "columns_label_map": field_label_map,
                    "column_display_map": field_label_map,
                    "rows": _rows_to_preview_rows(sample_rows, limit=None),
                }
            )

    return validated_files, preloaded_frames, source_samples, warnings, temp_input_dir


def _append_input_plan_sample_frames(
    *,
    entries: list[dict[str, Any]],
    dataset_rows: list[dict[str, Any]],
    preloaded_frames: dict[str, pd.DataFrame],
    source_samples: list[dict[str, Any]],
    warnings: list[str],
) -> None:
    rows_by_table = {
        _sample_dataset_table_name(item): item
        for item in dataset_rows
        if _sample_dataset_table_name(item)
    }
    frames_by_alias: dict[tuple[str, str], list[dict[str, Any]]] = {}
    pending = list(entries)
    while pending:
        progressed = False
        next_pending: list[dict[str, Any]] = []
        for entry in pending:
            target_table = _as_text(entry.get("target_table")).strip()
            alias = _as_text(entry.get("alias")).strip()
            table_name = _as_text(entry.get("table")).strip()
            read_mode = _as_text(entry.get("read_mode") or "base").strip()
            sample_item = rows_by_table.get(table_name)
            if not target_table or not alias or not table_name or sample_item is None:
                warnings.append(f"input_plan 样例缺少数据集: {target_table}.{alias}({table_name})")
                progressed = True
                continue
            sample_rows = [
                _safe_dict(row)
                for row in _safe_list(sample_item.get("sample_rows"))
                if isinstance(row, dict)
            ]
            if read_mode == "by_key_set":
                depends_on_alias = _as_text(entry.get("depends_on_alias")).strip()
                dependency_key = (target_table, depends_on_alias)
                if dependency_key not in frames_by_alias:
                    next_pending.append(entry)
                    continue
                sample_rows = _filter_sample_rows_by_key_pairs(
                    rows=sample_rows,
                    dependency_rows=frames_by_alias[dependency_key],
                    key_pairs=_normalize_plan_key_pairs(entry),
                )

            preloaded_frames[_input_plan_frame_key(target_table, alias, table_name)] = _rows_to_dataframe(sample_rows)
            frames_by_alias[(target_table, alias)] = sample_rows
            _append_source_sample_from_dataset(
                sample_item=sample_item,
                table_name=table_name,
                alias=alias,
                target_table=target_table,
                rows=sample_rows,
                source_samples=source_samples,
            )
            progressed = True
        if not progressed:
            unresolved = ", ".join(f"{item.get('target_table')}.{item.get('alias')}" for item in next_pending)
            warnings.append(f"input_plan 样例存在无法解析的依赖: {unresolved}")
            return
        pending = next_pending


def _sample_dataset_table_name(item: dict[str, Any]) -> str:
    return _as_text(
        item.get("table_name")
        or item.get("resource_key")
        or item.get("dataset_code")
        or item.get("dataset_name")
        or item.get("source_id")
    ).strip()


def _append_source_sample_from_dataset(
    *,
    sample_item: dict[str, Any],
    table_name: str,
    alias: str,
    target_table: str,
    rows: list[dict[str, Any]],
    source_samples: list[dict[str, Any]],
) -> None:
    snapshot_id = _as_text(sample_item.get("snapshot_id"))
    field_label_map = _build_dataset_field_label_map(sample_item)
    display_name = _as_text(
        sample_item.get("business_name")
        or sample_item.get("display_name")
        or sample_item.get("dataset_name")
        or table_name
    )
    source_samples.append(
        {
            "side": _infer_preview_side(sample_item.get("side") or target_table),
            "table_name": table_name,
            "display_name": display_name,
            "source_id": _as_text(sample_item.get("source_id") or sample_item.get("source_key") or table_name),
            "sample_origin": "input_plan_preview",
            "input_plan_alias": alias,
            "input_plan_target_table": target_table,
            **({"snapshot_id": snapshot_id} if snapshot_id else {}),
            "field_label_map": field_label_map,
            "columns_label_map": field_label_map,
            "column_display_map": field_label_map,
            "rows": _rows_to_preview_rows(rows, limit=None),
        }
    )


def _input_plan_frame_key(target_table: str, alias: str, table_name: str) -> str:
    return f"__input_plan__::{target_table}::{alias}::{table_name}"


def _normalize_plan_key_pairs(entry: dict[str, Any]) -> list[dict[str, str]]:
    pairs = [
        {
            "from_field": _as_text(item.get("from_field")).strip(),
            "to_field": _as_text(item.get("to_field")).strip(),
        }
        for item in _safe_list(entry.get("key_pairs"))
        if isinstance(item, dict)
    ]
    if not pairs:
        from_field = _as_text(entry.get("key_from_field")).strip()
        to_field = _as_text(entry.get("key_to_field")).strip()
        if from_field and to_field:
            pairs.append({"from_field": from_field, "to_field": to_field})
    return [item for item in pairs if item["from_field"] and item["to_field"]]


def _filter_sample_rows_by_key_pairs(
    *,
    rows: list[dict[str, Any]],
    dependency_rows: list[dict[str, Any]],
    key_pairs: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if not rows or not dependency_rows or not key_pairs:
        return []
    key_set = {
        tuple(_normalize_trial_key(row.get(pair["from_field"])) for pair in key_pairs)
        for row in dependency_rows
    }
    return [
        row
        for row in rows
        if tuple(_normalize_trial_key(row.get(pair["to_field"])) for pair in key_pairs) in key_set
    ]


def _normalize_trial_key(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _extract_schema_field_names(item: dict[str, Any]) -> list[str]:
    names: list[str] = []
    schema_summary = item.get("schema_summary")
    if isinstance(schema_summary, dict):
        columns = schema_summary.get("columns")
        if isinstance(columns, list):
            for column in columns:
                column_dict = _safe_dict(column)
                name = _as_text(column_dict.get("name") or column_dict.get("column_name"))
                if name:
                    names.append(name)
        elif isinstance(columns, dict):
            names.extend(_as_text(key) for key in columns.keys() if _as_text(key))
        else:
            names.extend(_as_text(key) for key in schema_summary.keys() if _as_text(key) != "columns")
    if names:
        return list(dict.fromkeys(names))

    sample_rows = [row for row in _safe_list(item.get("sample_rows")) if isinstance(row, dict)]
    if not sample_rows:
        return []
    discovered: list[str] = []
    for row in sample_rows[:3]:
        for key in row.keys():
            field_name = _as_text(key)
            if field_name and field_name not in discovered:
                discovered.append(field_name)
    return discovered


def _build_observed_fields_by_side(sample_datasets: list[dict[str, Any]]) -> dict[str, list[str]]:
    observed: dict[str, list[str]] = {
        "left": [],
        "right": [],
        "source": [],
        "target": [],
    }
    for item in sample_datasets:
        side = _infer_preview_side(item.get("side") or item.get("table_name"))
        fields = _extract_schema_field_names(item)
        if side == "right":
            buckets = ("right", "target")
        else:
            buckets = ("left", "source")
        for bucket in buckets:
            for field_name in fields:
                if field_name not in observed[bucket]:
                    observed[bucket].append(field_name)
    return observed


def _extract_proc_required_fields(rule_json: dict[str, Any]) -> dict[str, list[str]]:
    required: dict[str, list[str]] = {"left": [], "right": []}
    alias_to_side: dict[str, str] = {}

    def add_field(side: str, field_name: Any) -> None:
        normalized_side = "right" if _infer_preview_side(side) == "right" else "left"
        field_text = _as_text(field_name)
        if field_text and field_text not in required[normalized_side]:
            required[normalized_side].append(field_text)

    def add_field_from_alias(alias: Any, field_name: Any, default_side: str) -> None:
        alias_side = alias_to_side.get(_as_text(alias)) or default_side
        add_field(alias_side, field_name)

    def walk_value_node(side: str, value_node: Any) -> None:
        value_dict = _safe_dict(value_node)
        source = _safe_dict(value_dict.get("source"))
        add_field_from_alias(source.get("alias"), source.get("field"), side)
        for binding in _safe_dict(value_dict.get("bindings")).values():
            binding_dict = _safe_dict(binding)
            binding_source = _safe_dict(binding_dict.get("source"))
            add_field_from_alias(binding_source.get("alias"), binding_source.get("field"), side)

    for step in _safe_list(rule_json.get("steps")):
        step_dict = _safe_dict(step)
        side = _infer_preview_side(step_dict.get("target_table"))
        for source in _safe_list(step_dict.get("sources")):
            source_dict = _safe_dict(source)
            alias = _as_text(source_dict.get("alias"))
            if alias:
                alias_to_side[alias] = side
        for match_source in _safe_list(_safe_dict(step_dict.get("match")).get("sources")):
            match_source_dict = _safe_dict(match_source)
            alias = match_source_dict.get("alias")
            for key in _safe_list(match_source_dict.get("keys")):
                add_field_from_alias(alias, _safe_dict(key).get("field"), side)
                add_field_from_alias(alias, _safe_dict(key).get("source_field"), side)
        reference_filter = _safe_dict(step_dict.get("reference_filter"))
        add_field_from_alias(reference_filter.get("source_alias"), reference_filter.get("source_field"), side)
        for key in _safe_list(reference_filter.get("keys")):
            key_dict = _safe_dict(key)
            add_field_from_alias(reference_filter.get("source_alias"), key_dict.get("source_field"), side)
        filter_config = step_dict.get("filter")
        if isinstance(filter_config, list):
            for item in filter_config:
                item_dict = _safe_dict(item)
                add_field_from_alias(item_dict.get("source_alias"), item_dict.get("field"), side)
        else:
            add_field_from_alias(_safe_dict(filter_config).get("source_alias"), _safe_dict(filter_config).get("field"), side)
        for aggregate in _safe_list(step_dict.get("aggregate")):
            aggregate_dict = _safe_dict(aggregate)
            source_alias = aggregate_dict.get("source_alias")
            for group_by in _safe_list(aggregate_dict.get("group_by")):
                add_field_from_alias(source_alias, _safe_dict(group_by).get("field"), side)
            for aggregation in _safe_list(aggregate_dict.get("aggregations")):
                add_field_from_alias(source_alias, _safe_dict(aggregation).get("field"), side)
        for mapping in _safe_list(step_dict.get("mappings")):
            walk_value_node(side, _safe_dict(mapping).get("value"))
            for binding in _safe_dict(mapping).get("bindings", {}).values():
                binding_dict = _safe_dict(binding)
                binding_source = _safe_dict(binding_dict.get("source"))
                add_field_from_alias(binding_source.get("alias"), binding_source.get("field"), side)
        dynamic_mappings = _safe_dict(step_dict.get("dynamic_mappings"))
        for mapping in _safe_list(dynamic_mappings.get("mappings")):
            walk_value_node(side, _safe_dict(mapping).get("value"))
    return required


def _extract_recon_required_fields(rule_json: dict[str, Any]) -> dict[str, list[str]]:
    required: dict[str, list[str]] = {"source": [], "target": []}

    def add_field(bucket: str, field_name: Any) -> None:
        normalized_bucket = "target" if bucket == "target" else "source"
        field_text = _as_text(field_name)
        if field_text and field_text not in required[normalized_bucket]:
            required[normalized_bucket].append(field_text)

    for item in _safe_list(rule_json.get("rules")):
        item_dict = _safe_dict(item)
        recon = _safe_dict(item_dict.get("recon") or item_dict.get("reconciliation_config"))
        key_columns = _safe_dict(recon.get("key_columns"))
        for mapping in _safe_list(key_columns.get("mappings")):
            mapping_dict = _safe_dict(mapping)
            add_field("source", mapping_dict.get("source_field"))
            add_field("target", mapping_dict.get("target_field"))
        transformations = _safe_dict(key_columns.get("transformations"))
        for field_name in _safe_dict(transformations.get("source")).keys():
            add_field("source", field_name)
        for field_name in _safe_dict(transformations.get("target")).keys():
            add_field("target", field_name)
        for compare in _safe_list(_safe_dict(recon.get("compare_columns")).get("columns")):
            compare_dict = _safe_dict(compare)
            add_field("source", compare_dict.get("source_column"))
            add_field("target", compare_dict.get("target_column"))
        aggregation = _safe_dict(recon.get("aggregation"))
        group_by = aggregation.get("group_by")
        if isinstance(group_by, dict):
            group_by = [group_by]
        for group in _safe_list(group_by):
            group_dict = _safe_dict(group)
            add_field("source", group_dict.get("source_field"))
            add_field("target", group_dict.get("target_field"))
        aggregations = aggregation.get("aggregations")
        if isinstance(aggregations, dict):
            aggregations = [aggregations]
        for agg in _safe_list(aggregations):
            agg_dict = _safe_dict(agg)
            add_field("source", agg_dict.get("source_field"))
            add_field("target", agg_dict.get("target_field"))
        source_column_mapping = _safe_dict(_safe_dict(item_dict.get("source_file")).get("column_mapping")).get("mappings")
        target_column_mapping = _safe_dict(_safe_dict(item_dict.get("target_file")).get("column_mapping")).get("mappings")
        if isinstance(source_column_mapping, dict):
            for field_name in source_column_mapping.keys():
                add_field("source", field_name)
        if isinstance(target_column_mapping, dict):
            for field_name in target_column_mapping.keys():
                add_field("target", field_name)
    return required


def _build_field_compatibility_report(
    *,
    normalized_rule: dict[str, Any],
    expected_kind: str,
    required_fields: dict[str, list[str]],
    observed_fields: dict[str, list[str]],
) -> dict[str, Any]:
    issues: list[str] = []
    missing_fields: dict[str, list[str]] = {}
    for bucket, required in required_fields.items():
        observed = observed_fields.get(bucket, [])
        missing = [field for field in required if field not in observed]
        if missing:
            missing_fields[bucket] = missing
            label = "左侧" if bucket in {"left", "source"} else "右侧"
            issues.append(f"{label}缺少字段：{'、'.join(missing)}")
    compatible = len(issues) == 0
    kind_label = "数据整理规则" if expected_kind == "proc_steps" else "对账规则"
    return {
        "success": True,
        "compatible": compatible,
        "status": "compatible" if compatible else "incompatible",
        "message": (
            f"{kind_label}与当前样例数据结构兼容。"
            if compatible
            else f"{kind_label}与当前样例数据结构不兼容，请补齐缺失字段或重新生成。"
        ),
        "issues": issues,
        "missing_fields": missing_fields,
        "required_fields": required_fields,
        "observed_fields": observed_fields,
        "normalized_rule": normalized_rule,
    }


def _build_recon_trial_inputs(
    *,
    validated_inputs: list[dict[str, Any]],
    sample_datasets: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, pd.DataFrame], list[dict[str, Any]], list[str], str | None]:
    normalized_inputs: list[dict[str, Any]] = []
    preloaded_frames: dict[str, pd.DataFrame] = {}
    source_samples: list[dict[str, Any]] = []
    warnings: list[str] = []
    temp_input_dir: str | None = None

    for item in validated_inputs:
        item_dict = _safe_dict(item)
        table_name = _as_text(item_dict.get("table_name"))
        input_type = _as_text(item_dict.get("input_type")).lower()
        if not table_name or input_type not in {"file", "dataset"}:
            continue
        if input_type == "file":
            file_path = _as_text(item_dict.get("file_path"))
            if not file_path:
                continue
            normalized_inputs.append({
                "table_name": table_name,
                "input_type": "file",
                "file_path": file_path,
            })
            preview_rows: list[dict[str, Any]] = []
            try:
                preview_rows = _dataframe_to_preview_rows(_read_preview_dataframe(file_path))
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"读取试跑文件 {Path(file_path).name} 抽样失败：{exc}")
            source_samples.append(
                {
                    "side": _infer_preview_side(item_dict.get("side") or table_name),
                    "table_name": table_name,
                    "display_name": _as_text(item_dict.get("display_name") or Path(file_path).name or table_name),
                    "sample_origin": "uploaded_file",
                    "rows": preview_rows,
                }
            )
            continue
        dataset_ref = _safe_dict(item_dict.get("dataset_ref"))
        normalized_inputs.append(
            {
                "table_name": table_name,
                "input_type": "dataset",
                "dataset_ref": dataset_ref,
            }
        )
        source_samples.append(
            {
                "side": _infer_preview_side(item_dict.get("side") or table_name),
                "table_name": table_name,
                "display_name": _as_text(item_dict.get("display_name") or table_name),
                "sample_origin": _resolve_sample_origin(
                    item_dict.get("sample_origin") or dataset_ref.get("sample_origin"),
                    fallback="sample_rows",
                ),
                "rows": [],
            }
        )

    _, dataset_frames, dataset_samples, dataset_warnings, temp_input_dir = _build_proc_trial_inputs(
        uploaded_files=[],
        sample_datasets=sample_datasets,
    )
    warnings.extend(dataset_warnings)
    source_samples.extend(dataset_samples)
    for item in dataset_samples:
        table_name = _as_text(item.get("table_name"))
        if not table_name:
            continue
        normalized_inputs.append(
            {
                "table_name": table_name,
                "input_type": "inline",
                "display_name": _as_text(item.get("display_name") or table_name),
            }
        )
    preloaded_frames.update(dataset_frames)

    return normalized_inputs, preloaded_frames, source_samples, warnings, temp_input_dir


def _resolve_recon_trial_input_to_df(
    input_item: dict[str, Any],
    *,
    rule_id: str,
    table_name: str,
    preloaded_frames: dict[str, pd.DataFrame],
) -> tuple[pd.DataFrame, str]:
    input_type = _as_text(input_item.get("input_type")).lower()
    resolved_table_name = _as_text(input_item.get("table_name")) or table_name
    if input_type == "inline":
        frame = preloaded_frames.get(resolved_table_name)
        if frame is None:
            raise ValueError(f"[{rule_id}] 内存样例缺少表 {resolved_table_name}")
        return frame.copy(), _as_text(input_item.get("display_name") or resolved_table_name)

    from recon.mcp_server import recon_tool

    return recon_tool._resolve_input_to_df(input_item, rule_id, table_name)  # noqa: SLF001


def _pick_plan_id(arguments: dict[str, Any]) -> str:
    return _as_text(arguments.get("plan_id") or arguments.get("run_plan_id"))


def _resolve_scheme_code(company_id: str, arguments: dict[str, Any]) -> tuple[str | None, str | None]:
    scheme_code = _as_text(arguments.get("scheme_code"))
    if scheme_code:
        return scheme_code, None
    scheme_id = _as_text(arguments.get("scheme_id"))
    if not scheme_id:
        return None, None
    scheme = auth_db.get_execution_scheme(company_id=company_id, scheme_id=scheme_id)
    if not scheme:
        return None, "scheme_id 对应方案不存在"
    return _as_text(scheme.get("scheme_code")), None


def _resolve_plan_code(company_id: str, arguments: dict[str, Any]) -> tuple[str | None, str | None]:
    plan_code = _as_text(arguments.get("plan_code"))
    if plan_code:
        return plan_code, None
    plan_id = _pick_plan_id(arguments)
    if not plan_id:
        return None, None
    plan = auth_db.get_execution_run_plan(company_id=company_id, plan_id=plan_id)
    if not plan:
        return None, "run_plan_id 对应运行计划不存在"
    return _as_text(plan.get("plan_code")), None


def _normalize_binding_scope(value: Any) -> str:
    scope = _as_text(value).lower()
    if not scope:
        raise ValueError("binding_scope 不能为空")
    if scope not in _ALLOWED_BINDING_SCOPES:
        raise ValueError(f"binding_scope 取值非法，可选：{', '.join(sorted(_ALLOWED_BINDING_SCOPES))}")
    return scope


def _normalize_dataset_binding_item(
    raw: Any,
    *,
    index: int,
    fallback_name: str,
) -> dict[str, Any] | None:
    item = _safe_dict(raw)
    source_id = _as_text(item.get("data_source_id") or item.get("source_id"))
    resource_key = _as_text(item.get("resource_key") or item.get("dataset_code") or item.get("table_name"))
    if not source_id or not resource_key:
        return None
    role_code = _as_text(item.get("role_code") or item.get("role") or f"source_{index}")
    query = _safe_dict(item.get("query"))
    filter_config = _safe_dict(item.get("filter_config"))
    if query:
        filter_config = {
            **filter_config,
            "query": query,
        }
    mapping_config = _safe_dict(item.get("mapping_config"))
    for key in (
        "table_name",
        "dataset_code",
        "dataset_source_type",
        "side",
        "source_kind",
        "provider_code",
        "dataset_id",
        "input_plan_key",
        "input_plan_alias",
        "input_plan_read_mode",
        "input_plan_target_table",
    ):
        value = item.get(key)
        if value is None:
            continue
        text = _as_text(value)
        if text:
            mapping_config[key] = text
    if "input_plan_apply_biz_date_filter" in item:
        mapping_config["input_plan_apply_biz_date_filter"] = _as_bool(
            item.get("input_plan_apply_biz_date_filter"),
            True,
        )
    if "is_required" not in item and "required" in item:
        item["is_required"] = item.get("required")
    return {
        "data_source_id": source_id,
        "resource_key": resource_key,
        "role_code": role_code,
        "binding_name": _as_text(item.get("binding_name") or item.get("name") or fallback_name),
        "is_required": _as_bool(item.get("is_required"), True),
        "priority": _as_int(item.get("priority"), index, minimum=1, maximum=1000000),
        "filter_config": filter_config,
        "mapping_config": mapping_config,
        "status": _as_text(item.get("status") or "active") or "active",
    }


def _replace_dataset_bindings_for_scope(
    *,
    company_id: str,
    binding_scope: str,
    binding_code: str,
    binding_name: str,
    bindings: list[dict[str, Any]],
) -> dict[str, Any]:
    normalized_bindings: list[dict[str, Any]] = []
    for idx, raw in enumerate(bindings, start=1):
        normalized = _normalize_dataset_binding_item(
            raw,
            index=idx,
            fallback_name=binding_name,
        )
        if normalized is not None:
            normalized_bindings.append(normalized)

    existing_bindings = auth_db.list_unified_dataset_bindings(
        company_id=company_id,
        binding_scope=binding_scope,
        binding_code=binding_code,
        status=None,
    )
    existing_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in existing_bindings:
        item_dict = _safe_dict(item)
        key = (
            _as_text(item_dict.get("data_source_id")),
            _as_text(item_dict.get("resource_key") or "default"),
            _as_text(item_dict.get("role_code")),
        )
        if key[0] and key[2]:
            existing_map[key] = item_dict

    desired_keys: set[tuple[str, str, str]] = set()
    saved_count = 0
    write_failed_count = 0
    for item in normalized_bindings:
        key = (
            _as_text(item.get("data_source_id")),
            _as_text(item.get("resource_key") or "default"),
            _as_text(item.get("role_code")),
        )
        desired_keys.add(key)
        saved = auth_db.upsert_unified_dataset_binding(
            company_id=company_id,
            binding_scope=binding_scope,
            binding_code=binding_code,
            binding_name=_as_text(item.get("binding_name") or binding_name),
            data_source_id=key[0],
            resource_key=key[1],
            role_code=key[2],
            is_required=bool(item.get("is_required", True)),
            priority=_as_int(item.get("priority"), 100, minimum=1, maximum=1000000),
            filter_config=_safe_dict(item.get("filter_config")),
            mapping_config=_safe_dict(item.get("mapping_config")),
            status="active",
        )
        if saved:
            saved_count += 1
        else:
            write_failed_count += 1

    disabled_count = 0
    for key, current in existing_map.items():
        if key in desired_keys:
            continue
        disabled = auth_db.upsert_unified_dataset_binding(
            company_id=company_id,
            binding_scope=binding_scope,
            binding_code=binding_code,
            binding_name=_as_text(current.get("binding_name") or binding_name),
            data_source_id=key[0],
            resource_key=key[1],
            role_code=key[2],
            is_required=bool(current.get("is_required", True)),
            priority=_as_int(current.get("priority"), 100, minimum=1, maximum=1000000),
            filter_config=_safe_dict(current.get("filter_config")),
            mapping_config=_safe_dict(current.get("mapping_config")),
            status="disabled",
        )
        if disabled:
            disabled_count += 1
        else:
            write_failed_count += 1

    active_bindings = auth_db.list_unified_dataset_bindings(
        company_id=company_id,
        binding_scope=binding_scope,
        binding_code=binding_code,
        status="active",
    )
    if write_failed_count > 0:
        return {
            "success": False,
            "error": f"dataset_bindings 覆盖写入失败，失败条数={write_failed_count}",
            "binding_scope": binding_scope,
            "binding_code": binding_code,
            "saved_count": saved_count,
            "disabled_count": disabled_count,
            "bindings": active_bindings,
        }
    return {
        "success": True,
        "binding_scope": binding_scope,
        "binding_code": binding_code,
        "saved_count": saved_count,
        "disabled_count": disabled_count,
        "bindings": active_bindings,
    }


def _extract_run_plan_dataset_bindings(
    arguments: dict[str, Any],
    *,
    fallback_name: str,
) -> list[dict[str, Any]] | None:
    explicit = arguments.get("dataset_bindings_json")
    if explicit is not None:
        return [
            binding
            for idx, item in enumerate(_safe_list(explicit), start=1)
            for binding in [_normalize_dataset_binding_item(item, index=idx, fallback_name=fallback_name)]
            if binding is not None
        ]

    raw_input_bindings = arguments.get("input_bindings_json")
    if raw_input_bindings is None:
        return None

    normalized: list[dict[str, Any]] = []
    for idx, raw in enumerate(_safe_list(raw_input_bindings), start=1):
        item = _safe_dict(raw)
        source_id = _as_text(item.get("data_source_id") or item.get("source_id"))
        resource_key = _as_text(item.get("resource_key") or item.get("table_name") or item.get("dataset_code"))
        if not source_id or not resource_key:
            continue
        normalized_item = {
            "role_code": _as_text(item.get("role_code") or item.get("role") or f"source_{idx}"),
            "data_source_id": source_id,
            "resource_key": resource_key,
            "binding_name": _as_text(item.get("binding_name") or item.get("table_name") or resource_key or fallback_name),
            "is_required": item.get("is_required", item.get("required", True)),
            "priority": item.get("priority", idx),
            "query": _safe_dict(item.get("query")),
            "table_name": _as_text(item.get("table_name") or resource_key),
            "dataset_code": _as_text(item.get("dataset_code") or resource_key),
            "dataset_source_type": _as_text(item.get("dataset_source_type") or "collection_records"),
            "dataset_id": _as_text(item.get("dataset_id")),
            "input_plan_key": _as_text(item.get("input_plan_key")),
            "input_plan_alias": _as_text(item.get("input_plan_alias")),
            "input_plan_read_mode": _as_text(item.get("input_plan_read_mode")),
            "input_plan_target_table": _as_text(item.get("input_plan_target_table")),
            "input_plan_apply_biz_date_filter": item.get("input_plan_apply_biz_date_filter", True),
        }
        binding = _normalize_dataset_binding_item(
            normalized_item,
            index=idx,
            fallback_name=fallback_name,
        )
        if binding is not None:
            normalized.append(binding)
    return normalized


def _ensure_allowed(value: str, allowed: set[str], field_name: str) -> str:
    normalized = _as_text(value).lower()
    if normalized not in allowed:
        raise ValueError(f"{field_name} 取值非法，可选：{', '.join(sorted(allowed))}")
    return normalized


def _scheme_list(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    include_disabled = _as_bool(arguments.get("include_disabled"), True)
    items = auth_db.list_execution_schemes(
        company_id=company_id,
        include_disabled=include_disabled,
        limit=_as_int(arguments.get("limit"), 100, minimum=1, maximum=500),
        offset=_as_int(arguments.get("offset"), 0, minimum=0),
    )
    items = [
        _hydrate_execution_scheme_dataset_snapshots(company_id, item)
        for item in items
    ]
    total = auth_db.count_execution_schemes(
        company_id=company_id,
        include_disabled=include_disabled,
    )
    return {"success": True, "count": len(items), "total": total, "schemes": items}


def _scheme_get(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    scheme_id = str(arguments.get("scheme_id") or "").strip() or None
    scheme_code = str(arguments.get("scheme_code") or "").strip() or None
    if not scheme_id and not scheme_code:
        return {"success": False, "error": "scheme_id 或 scheme_code 至少提供一个"}
    item = auth_db.get_execution_scheme(
        company_id=company_id,
        scheme_id=scheme_id,
        scheme_code=scheme_code,
    )
    if not item:
        return {"success": False, "error": "方案不存在"}
    item = _hydrate_execution_scheme_dataset_snapshots(company_id, item)
    return {"success": True, "scheme": item}


def _scheme_create(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    scheme_name = _as_text(arguments.get("scheme_name"))
    recon_rule_code = _as_text(arguments.get("recon_rule_code"))
    scheme_meta_json = _safe_dict(arguments.get("scheme_meta_json"))
    embedded_recon_rule = _safe_dict(scheme_meta_json.get("recon_rule_json"))
    if not scheme_name:
        return {"success": False, "error": "scheme_name 不能为空"}
    if not recon_rule_code and not embedded_recon_rule:
        return {"success": False, "error": "recon_rule_code 不能为空，或在 scheme_meta_json 中提供 recon_rule_json"}
    scheme_type = _ensure_allowed(
        _as_text(arguments.get("scheme_type") or "recon"),
        _ALLOWED_SCHEME_TYPES,
        "scheme_type",
    )
    item = auth_db.create_execution_scheme(
        company_id=company_id,
        scheme_name=scheme_name,
        scheme_code=_as_text(arguments.get("scheme_code")),
        scheme_type=scheme_type,
        description=str(arguments.get("description") or ""),
        file_rule_code=str(arguments.get("file_rule_code") or ""),
        proc_rule_code=str(arguments.get("proc_rule_code") or ""),
        recon_rule_code=recon_rule_code,
        scheme_meta_json=scheme_meta_json,
        is_enabled=_as_bool(arguments.get("is_enabled"), True),
        created_by=str(user.get("user_id") or user.get("id") or "") or None,
    )
    if not item:
        return {"success": False, "error": "创建方案失败"}
    dataset_bindings = [v for v in _safe_list(arguments.get("dataset_bindings_json")) if isinstance(v, dict)]
    if dataset_bindings:
        replace_result = _replace_dataset_bindings_for_scope(
            company_id=company_id,
            binding_scope="execution_scheme",
            binding_code=_as_text(item.get("scheme_code")),
            binding_name=_as_text(item.get("scheme_name") or scheme_name),
            bindings=dataset_bindings,
        )
        if not bool(replace_result.get("success")):
            return {
                "success": False,
                "error": "方案已创建，但写入 dataset_bindings 失败",
                "scheme": item,
            }
    return {"success": True, "scheme": item}


def _scheme_update(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    scheme_id = str(arguments.get("scheme_id") or "").strip()
    if not scheme_id:
        return {"success": False, "error": "scheme_id 不能为空"}
    scheme_type = arguments.get("scheme_type")
    if scheme_type is not None:
        scheme_type = _ensure_allowed(
            _as_text(scheme_type),
            _ALLOWED_SCHEME_TYPES,
            "scheme_type",
        )
    is_enabled = arguments.get("is_enabled")
    item = auth_db.update_execution_scheme(
        company_id=str(user.get("company_id") or ""),
        scheme_id=scheme_id,
        scheme_name=arguments.get("scheme_name"),
        scheme_type=scheme_type,
        description=arguments.get("description"),
        file_rule_code=arguments.get("file_rule_code"),
        proc_rule_code=arguments.get("proc_rule_code"),
        recon_rule_code=arguments.get("recon_rule_code"),
        scheme_meta_json=arguments.get("scheme_meta_json"),
        is_enabled=_as_bool(is_enabled, True) if is_enabled is not None else None,
    )
    if not item:
        return {"success": False, "error": "方案不存在或更新失败"}
    if arguments.get("dataset_bindings_json") is not None:
        dataset_bindings = [v for v in _safe_list(arguments.get("dataset_bindings_json")) if isinstance(v, dict)]
        replace_result = _replace_dataset_bindings_for_scope(
            company_id=str(user.get("company_id") or ""),
            binding_scope="execution_scheme",
            binding_code=_as_text(item.get("scheme_code")),
            binding_name=_as_text(item.get("scheme_name") or arguments.get("scheme_name")),
            bindings=dataset_bindings,
        )
        if not bool(replace_result.get("success")):
            return {
                "success": False,
                "error": "方案已更新，但写入 dataset_bindings 失败",
                "scheme": item,
            }
    return {"success": True, "scheme": item}


def _dataset_binding_replace(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    binding_scope = _normalize_binding_scope(arguments.get("binding_scope"))
    binding_code = _as_text(arguments.get("binding_code"))
    if not binding_code:
        return {"success": False, "error": "binding_code 不能为空"}
    bindings = [v for v in _safe_list(arguments.get("bindings")) if isinstance(v, dict)]
    binding_name = _as_text(arguments.get("binding_name") or binding_code)
    return _replace_dataset_bindings_for_scope(
        company_id=company_id,
        binding_scope=binding_scope,
        binding_code=binding_code,
        binding_name=binding_name,
        bindings=bindings,
    )


def _dataset_binding_list(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    binding_scope = _normalize_binding_scope(arguments.get("binding_scope"))
    binding_code = _as_text(arguments.get("binding_code"))
    if not binding_code:
        return {"success": False, "error": "binding_code 不能为空"}
    status_raw = arguments.get("status")
    status = None if status_raw is None else _as_text(status_raw) or None
    bindings = auth_db.list_unified_dataset_bindings(
        company_id=str(user.get("company_id") or ""),
        binding_scope=binding_scope,
        binding_code=binding_code,
        status=status,
    )
    return {
        "success": True,
        "binding_scope": binding_scope,
        "binding_code": binding_code,
        "count": len(bindings),
        "bindings": bindings,
    }


def _dataset_binding_touch_usage(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    binding_scope = _normalize_binding_scope(arguments.get("binding_scope"))
    binding_code = _as_text(arguments.get("binding_code"))
    if not binding_code:
        return {"success": False, "error": "binding_code 不能为空"}

    role_code = _as_text(arguments.get("role_code"))
    data_source_id = _as_text(arguments.get("data_source_id"))
    resource_key = _as_text(arguments.get("resource_key"))

    conn_manager = auth_db.get_conn()
    try:
        with conn_manager as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                sql = """
                    UPDATE dataset_bindings
                    SET usage_count = COALESCE(usage_count, 0) + 1,
                        last_used_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE company_id = %s
                      AND binding_scope = %s
                      AND binding_code = %s
                      AND status = 'active'
                """
                params: list[Any] = [company_id, binding_scope, binding_code]
                if role_code:
                    sql += " AND role_code = %s"
                    params.append(role_code)
                if data_source_id:
                    sql += " AND data_source_id = %s"
                    params.append(data_source_id)
                if resource_key:
                    sql += " AND resource_key = %s"
                    params.append(resource_key)
                sql += """
                    RETURNING id, company_id, binding_scope, binding_code, binding_name,
                              data_source_id, resource_key, role_code, is_required, priority,
                              usage_count, last_used_at, updated_at
                """
                cur.execute(sql, tuple(params))
                rows = cur.fetchall() or []
                conn.commit()
        return {"success": True, "updated_count": len(rows), "bindings": [dict(r) for r in rows]}
    except Exception as exc:
        return {"success": False, "error": f"更新绑定使用统计失败: {exc}"}


def _scheme_delete(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    scheme_id = str(arguments.get("scheme_id") or "").strip()
    if not scheme_id:
        return {"success": False, "error": "scheme_id 不能为空"}
    item = auth_db.disable_execution_scheme(
        company_id=str(user.get("company_id") or ""),
        scheme_id=scheme_id,
    )
    if not item:
        return {"success": False, "error": "方案不存在或停用失败"}
    return {"success": True, "scheme": item, "message": "方案已停用"}


def _plan_list(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    scheme_code, error = _resolve_scheme_code(company_id, arguments)
    if error:
        return {"success": False, "error": error}
    include_disabled = _as_bool(arguments.get("include_disabled"), True)
    items = auth_db.list_execution_run_plans(
        company_id=company_id,
        scheme_code=scheme_code,
        include_disabled=include_disabled,
        limit=_as_int(arguments.get("limit"), 100, minimum=1, maximum=500),
        offset=_as_int(arguments.get("offset"), 0, minimum=0),
    )
    total = auth_db.count_execution_run_plans(
        company_id=company_id,
        scheme_code=scheme_code,
        include_disabled=include_disabled,
    )
    return {"success": True, "count": len(items), "total": total, "run_plans": items}


def _plan_get(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    plan_id = _pick_plan_id(arguments) or None
    plan_code = _as_text(arguments.get("plan_code")) or None
    if not plan_id and not plan_code:
        return {"success": False, "error": "plan_id 或 plan_code 至少提供一个"}
    item = auth_db.get_execution_run_plan(
        company_id=str(user.get("company_id") or ""),
        plan_id=plan_id,
        plan_code=plan_code,
    )
    if not item:
        return {"success": False, "error": "运行计划不存在"}
    return {"success": True, "run_plan": item}


def _scheduler_list_run_plans(arguments: dict[str, Any]) -> dict[str, Any]:
    _require_scheduler_user(arguments.get("auth_token", ""))
    items = auth_db.list_enabled_execution_run_plans_for_scheduler(
        limit=_as_int(arguments.get("limit"), 200, minimum=1, maximum=1000),
        offset=_as_int(arguments.get("offset"), 0, minimum=0),
    )
    return {"success": True, "count": len(items), "run_plans": items}


def _scheduler_get_slot_run(arguments: dict[str, Any]) -> dict[str, Any]:
    _require_scheduler_user(arguments.get("auth_token", ""))
    company_id = _as_text(arguments.get("company_id"))
    plan_code = _as_text(arguments.get("plan_code"))
    schedule_slot = _as_text(arguments.get("schedule_slot"))
    if not company_id:
        return {"success": False, "error": "company_id 不能为空"}
    if not plan_code:
        return {"success": False, "error": "plan_code 不能为空"}
    if not schedule_slot:
        return {"success": False, "error": "schedule_slot 不能为空"}
    item = auth_db.get_execution_run_by_schedule_slot(
        company_id=company_id,
        plan_code=plan_code,
        schedule_slot=schedule_slot,
    )
    return {"success": True, "exists": item is not None, "run": item}


def _plan_create(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    plan_name = _as_text(arguments.get("plan_name"))
    scheme_code = _as_text(arguments.get("scheme_code"))
    if not plan_name:
        return {"success": False, "error": "plan_name 不能为空"}
    if not scheme_code:
        return {"success": False, "error": "scheme_code 不能为空"}
    scheme = auth_db.get_execution_scheme(company_id=company_id, scheme_code=scheme_code)
    if not scheme:
        return {"success": False, "error": "scheme_code 对应方案不存在"}
    schedule_type = _ensure_allowed(
        _as_text(arguments.get("schedule_type") or "daily"),
        _ALLOWED_SCHEDULE_TYPES,
        "schedule_type",
    )
    input_bindings_json = [v for v in _safe_list(arguments.get("input_bindings_json")) if isinstance(v, dict)]
    plan_meta_json, rollup_error = _plan_meta_with_inferred_rollup(
        plan_name=plan_name,
        schedule_type=schedule_type,
        plan_meta_json=_safe_dict(arguments.get("plan_meta_json")),
        scheme=scheme,
        input_bindings_json=input_bindings_json,
        is_enabled=_as_bool(arguments.get("is_enabled"), True),
    )
    if rollup_error:
        return {"success": False, "error": rollup_error}
    item = auth_db.create_execution_run_plan(
        company_id=company_id,
        plan_name=plan_name,
        scheme_code=scheme_code,
        plan_code=_as_text(arguments.get("plan_code")),
        schedule_type=schedule_type,
        schedule_expr=str(arguments.get("schedule_expr") or ""),
        biz_date_offset=str(arguments.get("biz_date_offset") or "previous_day"),
        input_bindings_json=input_bindings_json,
        channel_config_id=_normalize_optional_uuid(arguments.get("channel_config_id")),
        owner_mapping_json=_safe_dict(arguments.get("owner_mapping_json")),
        plan_meta_json=plan_meta_json,
        is_enabled=_as_bool(arguments.get("is_enabled"), True),
        created_by=str(user.get("user_id") or user.get("id") or "") or None,
    )
    if not item:
        return {"success": False, "error": "创建运行计划失败"}
    dataset_bindings = _extract_run_plan_dataset_bindings(
        arguments,
        fallback_name=_as_text(item.get("plan_name") or plan_name),
    )
    if dataset_bindings is not None:
        replace_result = _replace_dataset_bindings_for_scope(
            company_id=company_id,
            binding_scope="execution_run_plan",
            binding_code=_as_text(item.get("plan_code")),
            binding_name=_as_text(item.get("plan_name") or plan_name),
            bindings=dataset_bindings,
        )
        if not bool(replace_result.get("success")):
            return {
                "success": False,
                "error": "运行计划已创建，但写入 dataset_bindings 失败",
                "run_plan": item,
            }
    return {"success": True, "run_plan": item}


def _plan_update(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    plan_id = _pick_plan_id(arguments)
    if not plan_id:
        return {"success": False, "error": "plan_id 不能为空"}
    current_plan = auth_db.get_execution_run_plan(company_id=company_id, plan_id=plan_id)
    if not current_plan:
        return {"success": False, "error": "运行计划不存在或更新失败"}
    schedule_type = arguments.get("schedule_type")
    if schedule_type is not None:
        schedule_type = _ensure_allowed(
            _as_text(schedule_type),
            _ALLOWED_SCHEDULE_TYPES,
            "schedule_type",
        )
    scheme_code = arguments.get("scheme_code")
    if scheme_code is not None and _as_text(scheme_code):
        scheme = auth_db.get_execution_scheme(company_id=company_id, scheme_code=_as_text(scheme_code))
        if not scheme:
            return {"success": False, "error": "scheme_code 对应方案不存在"}
    else:
        scheme = auth_db.get_execution_scheme(
            company_id=company_id,
            scheme_code=_as_text(current_plan.get("scheme_code")),
        )
        if not scheme:
            return {"success": False, "error": "当前运行计划关联方案不存在"}
    effective_plan_name = _as_text(arguments.get("plan_name") or current_plan.get("plan_name"))
    effective_schedule_type = _as_text(schedule_type or current_plan.get("schedule_type"))
    effective_input_bindings = (
        [v for v in _safe_list(arguments.get("input_bindings_json")) if isinstance(v, dict)]
        if arguments.get("input_bindings_json") is not None
        else [v for v in _safe_list(current_plan.get("input_bindings_json")) if isinstance(v, dict)]
    )
    effective_plan_meta = (
        _safe_dict(arguments.get("plan_meta_json"))
        if arguments.get("plan_meta_json") is not None
        else _safe_dict(current_plan.get("plan_meta_json"))
    )
    effective_is_enabled = (
        _as_bool(arguments.get("is_enabled"), True)
        if arguments.get("is_enabled") is not None
        else bool(current_plan.get("is_enabled"))
    )
    plan_meta_json, rollup_error = _plan_meta_with_inferred_rollup(
        plan_name=effective_plan_name,
        schedule_type=effective_schedule_type,
        plan_meta_json=effective_plan_meta,
        scheme=scheme,
        input_bindings_json=effective_input_bindings,
        is_enabled=effective_is_enabled,
    )
    if rollup_error:
        return {"success": False, "error": rollup_error}
    item = auth_db.update_execution_run_plan(
        company_id=company_id,
        plan_id=plan_id,
        plan_name=arguments.get("plan_name"),
        scheme_code=_as_text(scheme_code) if scheme_code is not None else None,
        schedule_type=schedule_type,
        schedule_expr=arguments.get("schedule_expr"),
        biz_date_offset=arguments.get("biz_date_offset"),
        input_bindings_json=arguments.get("input_bindings_json"),
        channel_config_id=_normalize_optional_uuid(arguments.get("channel_config_id")),
        owner_mapping_json=arguments.get("owner_mapping_json"),
        plan_meta_json=plan_meta_json,
        is_enabled=arguments.get("is_enabled"),
    )
    if not item:
        return {"success": False, "error": "运行计划不存在或更新失败"}
    dataset_bindings = _extract_run_plan_dataset_bindings(
        arguments,
        fallback_name=_as_text(item.get("plan_name") or arguments.get("plan_name") or "运行计划"),
    )
    if dataset_bindings is not None:
        replace_result = _replace_dataset_bindings_for_scope(
            company_id=company_id,
            binding_scope="execution_run_plan",
            binding_code=_as_text(item.get("plan_code")),
            binding_name=_as_text(item.get("plan_name") or arguments.get("plan_name") or "运行计划"),
            bindings=dataset_bindings,
        )
        if not bool(replace_result.get("success")):
            return {
                "success": False,
                "error": "运行计划已更新，但写入 dataset_bindings 失败",
                "run_plan": item,
            }
    return {"success": True, "run_plan": item}


def _plan_delete(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    plan_id = _pick_plan_id(arguments)
    plan_code = _as_text(arguments.get("plan_code"))
    if not plan_id and not plan_code:
        return {"success": False, "error": "plan_id 或 plan_code 不能为空"}
    plan = None
    if plan_id:
        plan = auth_db.get_execution_run_plan(company_id=company_id, plan_id=plan_id)
    elif plan_code:
        plan = auth_db.get_execution_run_plan(company_id=company_id, plan_code=plan_code)
        if plan:
            plan_id = _as_text(plan.get("id"))
    if not plan_id or not plan:
        return {"success": False, "error": "运行计划不存在或删除失败"}
    item = auth_db.delete_execution_run_plan(
        company_id=company_id,
        plan_id=plan_id,
    )
    if not item:
        return {"success": False, "error": "运行计划不存在或删除失败"}
    binding_code = _as_text(plan.get("plan_code"))
    if binding_code:
        replace_result = _replace_dataset_bindings_for_scope(
            company_id=company_id,
            binding_scope="execution_run_plan",
            binding_code=binding_code,
            binding_name=_as_text(plan.get("plan_name") or binding_code),
            bindings=[],
        )
        if not bool(replace_result.get("success")):
            return {
                "success": False,
                "error": "运行计划已删除，但停用 dataset_bindings 失败",
                "run_plan": item,
            }
    return {"success": True, "run_plan": item, "message": "运行计划已删除"}


def _run_list(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    scheme_code, scheme_error = _resolve_scheme_code(company_id, arguments)
    if scheme_error:
        return {"success": False, "error": scheme_error}
    plan_code, plan_error = _resolve_plan_code(company_id, arguments)
    if plan_error:
        return {"success": False, "error": plan_error}
    items = auth_db.list_execution_runs(
        company_id=company_id,
        scheme_code=scheme_code,
        plan_code=plan_code,
        keyword=_as_text(arguments.get("keyword")),
        started_at_from=_as_text(arguments.get("started_at_from")),
        started_at_to=_as_text(arguments.get("started_at_to")),
        limit=_as_int(arguments.get("limit"), 100, minimum=1, maximum=500),
        offset=_as_int(arguments.get("offset"), 0, minimum=0),
    )
    total = auth_db.count_execution_runs(
        company_id=company_id,
        scheme_code=scheme_code,
        plan_code=plan_code,
        keyword=_as_text(arguments.get("keyword")),
        started_at_from=_as_text(arguments.get("started_at_from")),
        started_at_to=_as_text(arguments.get("started_at_to")),
    )
    return {"success": True, "count": len(items), "total": total, "runs": items}


def _run_get(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    run_id = str(arguments.get("run_id") or "").strip() or None
    run_code = str(arguments.get("run_code") or "").strip() or None
    if not run_id and not run_code:
        return {"success": False, "error": "run_id 或 run_code 至少提供一个"}
    item = auth_db.get_execution_run(
        company_id=str(user.get("company_id") or ""),
        run_id=run_id,
        run_code=run_code,
    )
    if not item:
        return {"success": False, "error": "执行记录不存在"}
    return {"success": True, "run": item}


def _run_create(arguments: dict[str, Any]) -> dict[str, Any]:
    auth_db.ensure_execution_run_trigger_types_schema()
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    scheme_code = _as_text(arguments.get("scheme_code"))
    if not scheme_code:
        return {"success": False, "error": "scheme_code 不能为空"}
    scheme = auth_db.get_execution_scheme(company_id=company_id, scheme_code=scheme_code)
    if not scheme:
        return {"success": False, "error": "scheme_code 对应方案不存在"}
    plan_code = _as_text(arguments.get("plan_code")) or None
    if plan_code:
        plan = auth_db.get_execution_run_plan(company_id=company_id, plan_code=plan_code)
        if not plan:
            return {"success": False, "error": "plan_code 对应运行计划不存在"}
        if _as_text(plan.get("scheme_code")) and _as_text(plan.get("scheme_code")) != scheme_code:
            return {"success": False, "error": "plan_code 与 scheme_code 不匹配"}
    scheme_type = _ensure_allowed(
        _as_text(arguments.get("scheme_type") or "recon"),
        _ALLOWED_SCHEME_TYPES,
        "scheme_type",
    )
    trigger_type = _ensure_allowed(
        _as_text(arguments.get("trigger_type") or "chat"),
        _ALLOWED_TRIGGER_TYPES,
        "trigger_type",
    )
    entry_mode = _ensure_allowed(
        _as_text(arguments.get("entry_mode") or "file"),
        _ALLOWED_ENTRY_MODES,
        "entry_mode",
    )
    execution_status = _ensure_allowed(
        _as_text(arguments.get("execution_status") or "running"),
        _ALLOWED_EXECUTION_STATUS,
        "execution_status",
    )
    item = auth_db.create_execution_run(
        company_id=company_id,
        run_code=_as_text(arguments.get("run_code")),
        scheme_code=scheme_code,
        plan_code=plan_code,
        scheme_type=scheme_type,
        trigger_type=trigger_type,
        entry_mode=entry_mode,
        execution_status=execution_status,
        failed_stage=str(arguments.get("failed_stage") or ""),
        failed_reason=str(arguments.get("failed_reason") or ""),
        run_context_json=_safe_dict(arguments.get("run_context_json")),
        source_snapshot_json=_safe_dict(arguments.get("source_snapshot_json")),
        subtasks_json=[v for v in _safe_list(arguments.get("subtasks_json")) if isinstance(v, dict)],
        proc_result_json=_safe_dict(arguments.get("proc_result_json")),
        recon_result_summary_json=_safe_dict(arguments.get("recon_result_summary_json")),
        artifacts_json=_safe_dict(arguments.get("artifacts_json")),
        anomaly_count=_as_int(arguments.get("anomaly_count"), 0, minimum=0),
        started_at_now=_as_bool(arguments.get("started_at_now"), True),
        finished_at_now=_as_bool(arguments.get("finished_at_now"), False),
    )
    if not item:
        return {"success": False, "error": "创建执行记录失败"}
    return {"success": True, "run": item}


def _run_update(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    run_id = str(arguments.get("run_id") or "").strip()
    if not run_id:
        return {"success": False, "error": "run_id 不能为空"}
    execution_status = arguments.get("execution_status")
    if execution_status is not None:
        execution_status = _ensure_allowed(
            _as_text(execution_status),
            _ALLOWED_EXECUTION_STATUS,
            "execution_status",
        )
    item = auth_db.update_execution_run(
        company_id=str(user.get("company_id") or ""),
        run_id=run_id,
        execution_status=execution_status,
        failed_stage=arguments.get("failed_stage"),
        failed_reason=arguments.get("failed_reason"),
        run_context_json=arguments.get("run_context_json"),
        source_snapshot_json=arguments.get("source_snapshot_json"),
        subtasks_json=arguments.get("subtasks_json"),
        proc_result_json=arguments.get("proc_result_json"),
        recon_result_summary_json=arguments.get("recon_result_summary_json"),
        artifacts_json=arguments.get("artifacts_json"),
        anomaly_count=_as_int(arguments.get("anomaly_count"), 0, minimum=0)
        if arguments.get("anomaly_count") is not None
        else None,
        started_at_now=_as_bool(arguments.get("started_at_now"), False),
        finished_at_now=_as_bool(arguments.get("finished_at_now"), False),
        restart_started_at_now=_as_bool(arguments.get("restart_started_at_now"), False),
        reset_finished_at=_as_bool(arguments.get("reset_finished_at"), False),
    )
    if not item:
        return {"success": False, "error": "执行记录不存在或更新失败"}
    return {"success": True, "run": item}


def _run_delete(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    run_id = str(arguments.get("run_id") or "").strip()
    if not run_id:
        return {"success": False, "error": "run_id 不能为空"}
    item = auth_db.delete_execution_run(
        company_id=str(user.get("company_id") or ""),
        run_id=run_id,
    )
    if not item:
        return {"success": False, "error": "执行记录不存在或删除失败"}
    return {"success": True, "run": item, "message": "运行记录已删除"}


def _get_run_scheme_for_hydration(company_id: str, run: dict[str, Any]) -> dict[str, Any]:
    scheme_code = _as_text(run.get("scheme_code"))
    if not company_id or not scheme_code:
        return {}
    return auth_db.get_execution_scheme(company_id=company_id, scheme_code=scheme_code) or {}


def _run_exceptions(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    run_id = _as_text(arguments.get("run_id"))
    if not run_id:
        run_code = _as_text(arguments.get("run_code"))
        if run_code:
            run = auth_db.get_execution_run(company_id=company_id, run_code=run_code)
            run_id = _as_text((run or {}).get("id"))
    if not run_id:
        return {"success": False, "error": "run_id 不能为空（或提供有效 run_code）"}
    items = auth_db.list_execution_run_exceptions(
        company_id=company_id,
        run_id=run_id,
        limit=_as_int(arguments.get("limit"), 500, minimum=1, maximum=1000),
        offset=_as_int(arguments.get("offset"), 0, minimum=0),
        include_closed=_as_bool(arguments.get("include_closed"), False),
    )
    run = auth_db.get_execution_run(company_id=company_id, run_id=run_id) or {}
    scheme = _get_run_scheme_for_hydration(company_id, run)
    items = hydrate_execution_exception_details(run=run, scheme=scheme, exceptions=items)
    return {"success": True, "count": len(items), "run": run, "scheme": scheme, "exceptions": items}


def _run_exception_clear_by_run(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    run_id = _as_text(arguments.get("run_id"))
    if not run_id:
        return {"success": False, "error": "run_id 不能为空"}
    deleted_count = auth_db.delete_execution_run_exceptions_by_run_id(
        company_id=company_id,
        run_id=run_id,
    )
    return {"success": True, "deleted_count": deleted_count}


def _run_public_exception_bundle(arguments: dict[str, Any]) -> dict[str, Any]:
    raw_run_id = _as_text(arguments.get("run_id"))
    payload = verify_recon_run_exceptions_token(raw_run_id)
    run_id = _as_text(payload.get("run_id")) if payload else raw_run_id
    if not run_id:
        return {"success": False, "error": "run_id 不能为空"}
    bundle = auth_db.get_public_execution_run_exception_bundle(
        run_id=run_id,
        owner_identifier=_as_text(arguments.get("owner_identifier") or arguments.get("owner")),
        limit=_as_int(arguments.get("limit"), 100, minimum=1, maximum=500),
        offset=_as_int(arguments.get("offset"), 0, minimum=0),
        include_closed=_as_bool(arguments.get("include_closed"), False),
    )
    if not bundle:
        return {"success": False, "error": "执行记录不存在"}
    run = _safe_dict(bundle.get("run"))
    scheme = _safe_dict(bundle.get("scheme"))
    bundle = dict(bundle)
    bundle["exceptions"] = hydrate_execution_exception_details(
        run=run,
        scheme=scheme,
        exceptions=[item for item in _safe_list(bundle.get("exceptions")) if isinstance(item, dict)],
    )
    bundle["count"] = len(bundle["exceptions"])
    return {"success": True, **bundle}


def _recon_digest_public_bundle(arguments: dict[str, Any]) -> dict[str, Any]:
    view = _as_text(arguments.get("view")).lower()
    payload = verify_recon_digest_token(_as_text(arguments.get("token")), expected_view=view)
    if not payload:
        return {"success": False, "error": "无效或已过期的详情页 token"}

    bundle = recon_digest_detail_db.get_public_digest_detail_bundle(
        digest_id=_as_text(payload.get("digest_id")),
        company_id=_as_text(payload.get("company_id")),
        view=view,
        biz_date=_as_text(payload.get("biz_date")),
        domain=_as_text(payload.get("domain")),
        line_limit=_as_int(arguments.get("line_limit"), 500, minimum=1, maximum=1000),
    )
    return bundle or {"success": False, "error": "日报详情不存在或已失效"}


def _recon_digest_public_export(arguments: dict[str, Any]) -> dict[str, Any]:
    view = _as_text(arguments.get("view")).lower()
    if view != "finance":
        return {"success": False, "error": "只有财务详情页允许导出底稿"}
    payload = verify_recon_digest_token(_as_text(arguments.get("token")), expected_view=view)
    if not payload:
        return {"success": False, "error": "无效或已过期的详情页 token"}

    bundle = recon_digest_detail_db.get_public_digest_detail_bundle(
        digest_id=_as_text(payload.get("digest_id")),
        company_id=_as_text(payload.get("company_id")),
        view=view,
        biz_date=_as_text(payload.get("biz_date")),
        domain=_as_text(payload.get("domain")),
        line_limit=1,
    )
    domain = _as_text((bundle or {}).get("domain"))
    if not domain:
        return {"success": False, "error": "日报详情缺少 domain，无法导出底稿"}
    structured = _dict_or_empty(_dict_or_empty((bundle or {}).get("digest")).get("structured"))
    rollup_scope = _dict_or_empty(structured.get("rollup_scope"))

    rows = recon_digest_detail_db.list_public_digest_diff_rows(
        company_id=_as_text(payload.get("company_id")),
        domain=domain,
        biz_date=_as_text(payload.get("biz_date")),
        recon_type=_as_text(arguments.get("recon_type")),
        plan_codes=[
            _as_text(item)
            for item in (rollup_scope.get("plan_codes") if isinstance(rollup_scope.get("plan_codes"), list) else [])
            if _as_text(item)
        ],
        recon_types=[
            _as_text(item)
            for item in (rollup_scope.get("recon_types") if isinstance(rollup_scope.get("recon_types"), list) else [])
            if _as_text(item)
        ],
    )
    return {"success": True, "rows": rows, "total": len(rows)}


def _recon_digest_detail_link_create(arguments: dict[str, Any]) -> dict[str, Any]:
    company_id = _resolve_write_company_id(
        _as_text(arguments.get("auth_token")),
        _as_text(arguments.get("company_id")),
    )
    view = _as_text(arguments.get("view")).lower()
    digest_id = _as_text(arguments.get("digest_id"))
    biz_date = _as_text(arguments.get("biz_date"))
    domain = _as_text(arguments.get("domain"))
    existing = recon_digest_detail_db.get_public_digest_detail_bundle(
        digest_id=digest_id,
        company_id=company_id,
        view=view,
        biz_date=biz_date,
        domain=domain,
        line_limit=1,
    )
    if not existing:
        return {"success": False, "error": "日报详情不存在或无权创建公开链接"}
    try:
        token = build_recon_digest_token(
            digest_id=digest_id,
            company_id=company_id,
            view=view,
            biz_date=biz_date,
            domain=_as_text(existing.get("domain")) or domain,
            ttl_seconds=(
                _as_int(arguments.get("ttl_seconds"), 0, minimum=1)
                if arguments.get("ttl_seconds")
                else None
            ),
        )
    except ValueError as exc:
        return {"success": False, "error": str(exc)}

    base = _as_text(arguments.get("public_base_url")).rstrip("/")
    path = f"/recon/digests/{token}/{view}"
    return {"success": True, "token": token, "path": path, "url": f"{base}{path}" if base else path}


def _recon_digest_subscription_upsert(arguments: dict[str, Any]) -> dict[str, Any]:
    company_id = _resolve_write_company_id(
        _as_text(arguments.get("auth_token")),
        _as_text(arguments.get("company_id")),
    )
    item = recon_digest_finalizer_db.create_or_update_digest_subscription(
        company_id=company_id,
        subscription_id=_as_text(arguments.get("subscription_id")),
        domain=_as_text(arguments.get("domain") or "ecom"),
        view=_as_text(arguments.get("view")),
        period=_as_text(arguments.get("period") or "daily"),
        scope=_safe_dict(arguments.get("scope")) or {"mode": "company_all"},
        channel_config_id=_as_text(arguments.get("channel_config_id")),
        target_type=_as_text(arguments.get("target_type") or "user"),
        recipient_json=_safe_dict(arguments.get("recipient_json")),
        conversation_id=_as_text(arguments.get("conversation_id")),
        send_window=_safe_dict(arguments.get("send_window")),
        failure_recipients=_safe_list(arguments.get("failure_recipients")),
        enabled=_as_bool(arguments.get("enabled"), True),
    )
    if not item:
        return {"success": False, "error": "保存日报订阅失败"}
    return {"success": True, "subscription": item}


def _recon_digest_subscription_list(arguments: dict[str, Any]) -> dict[str, Any]:
    company_id = _resolve_write_company_id(
        _as_text(arguments.get("auth_token")),
        _as_text(arguments.get("company_id")),
    )
    subscriptions = recon_digest_finalizer_db.list_digest_subscriptions(
        company_id=company_id,
        period=_as_text(arguments.get("period") or "daily"),
        view=_as_text(arguments.get("view")),
    )
    return {"success": True, "count": len(subscriptions), "subscriptions": subscriptions}


def _recon_digest_finalize_daily(arguments: dict[str, Any]) -> dict[str, Any]:
    company_id = _resolve_write_company_id(
        _as_text(arguments.get("auth_token")),
        _as_text(arguments.get("company_id")),
    )
    biz_date = _as_text(arguments.get("biz_date"))
    if not biz_date:
        return {"success": False, "error": "biz_date 不能为空"}
    return recon_digest_finalizer_db.finalize_company_daily_digests(
        company_id=company_id,
        biz_date=biz_date,
        view=_as_text(arguments.get("view")),
        dry_run=_as_bool(arguments.get("dry_run"), False),
    )


def _recon_digest_delivery_record(arguments: dict[str, Any]) -> dict[str, Any]:
    company_id = _resolve_write_company_id(
        _as_text(arguments.get("auth_token")),
        _as_text(arguments.get("company_id")),
    )
    delivery = recon_digest_finalizer_db.upsert_digest_delivery_attempt(
        digest_id=_as_text(arguments.get("digest_id")),
        company_id=company_id,
        subscription_id=_as_text(arguments.get("subscription_id")),
        view=_as_text(arguments.get("view")),
        status=_as_text(arguments.get("status")),
        reason=_as_text(arguments.get("reason")),
        error=_as_text(arguments.get("error")),
        message_id=_as_text(arguments.get("message_id")),
        detail_url=_as_text(arguments.get("detail_url")),
        raw_result=_safe_dict(arguments.get("raw_result")),
    )
    if not delivery:
        return {"success": False, "error": "记录日报投递结果失败"}
    return {"success": True, "delivery": delivery}


def _exception_get(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    exception_id = str(arguments.get("exception_id") or "").strip()
    if not exception_id:
        return {"success": False, "error": "exception_id 不能为空"}
    item = auth_db.get_execution_run_exception(
        company_id=str(user.get("company_id") or ""),
        exception_id=exception_id,
    )
    if not item:
        return {"success": False, "error": "执行异常不存在"}
    run = auth_db.get_execution_run(
        company_id=str(user.get("company_id") or ""),
        run_id=_as_text(item.get("run_id")),
    ) or {}
    scheme = _get_run_scheme_for_hydration(str(user.get("company_id") or ""), run)
    hydrated_items = hydrate_execution_exception_details(run=run, scheme=scheme, exceptions=[item])
    item = hydrated_items[0] if hydrated_items else item
    return {"success": True, "exception": item}


def _exception_create(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    run_id = _as_text(arguments.get("run_id"))
    anomaly_key = _as_text(arguments.get("anomaly_key"))
    anomaly_type = _as_text(arguments.get("anomaly_type"))
    summary = _as_text(arguments.get("summary"))
    if not run_id or not anomaly_key or not anomaly_type or not summary:
        return {
            "success": False,
            "error": "run_id、anomaly_key、anomaly_type、summary 不能为空",
        }
    run = auth_db.get_execution_run(company_id=company_id, run_id=run_id)
    if not run:
        return {"success": False, "error": "run_id 对应执行记录不存在"}
    scheme_code = _as_text(arguments.get("scheme_code")) or _as_text(run.get("scheme_code"))
    if not scheme_code:
        return {"success": False, "error": "缺少 scheme_code 且无法从 run 记录推断"}
    item = auth_db.create_execution_run_exception(
        company_id=company_id,
        run_id=run_id,
        scheme_code=scheme_code,
        anomaly_key=anomaly_key,
        anomaly_type=anomaly_type,
        summary=summary,
        detail_json=_safe_dict(arguments.get("detail_json")),
        owner_name=str(arguments.get("owner_name") or ""),
        owner_identifier=str(arguments.get("owner_identifier") or ""),
        owner_contact_json=_safe_dict(arguments.get("owner_contact_json")),
        reminder_status=str(arguments.get("reminder_status") or "pending"),
        processing_status=str(arguments.get("processing_status") or "pending"),
        fix_status=str(arguments.get("fix_status") or "pending"),
        latest_feedback=str(arguments.get("latest_feedback") or ""),
        feedback_json=_safe_dict(arguments.get("feedback_json")),
        is_closed=_as_bool(arguments.get("is_closed"), False),
    )
    if not item:
        return {"success": False, "error": "创建执行异常失败"}
    return {"success": True, "exception": item}


def _exception_bulk_create(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    company_id = str(user.get("company_id") or "")
    run_id = _as_text(arguments.get("run_id"))
    if not run_id:
        return {"success": False, "error": "run_id 不能为空"}
    exceptions = arguments.get("exceptions")
    if not isinstance(exceptions, list):
        return {"success": False, "error": "exceptions 必须为数组"}
    if not exceptions:
        return {"success": True, "created": 0, "exceptions": []}
    # 校验每条 payload 的必填字段（与单条工具同标准）
    for idx, exc in enumerate(exceptions):
        if not isinstance(exc, dict):
            return {"success": False, "error": f"第 {idx} 条不是对象"}
        for field in ("anomaly_key", "anomaly_type", "summary"):
            if not str(exc.get(field) or "").strip():
                return {
                    "success": False,
                    "error": f"第 {idx} 条缺少必填字段: {field}",
                }
    run = auth_db.get_execution_run(company_id=company_id, run_id=run_id)
    if not run:
        return {"success": False, "error": "run_id 对应执行记录不存在"}
    scheme_code = _as_text(arguments.get("scheme_code")) or _as_text(run.get("scheme_code"))
    if not scheme_code:
        return {"success": False, "error": "缺少 scheme_code 且无法从 run 记录推断"}
    result_rows = auth_db.bulk_create_execution_run_exceptions(
        company_id=company_id,
        run_id=run_id,
        scheme_code=scheme_code,
        exceptions=exceptions,
    )
    return {
        "success": True,
        "created": len(result_rows),
        "exceptions": result_rows,
    }


def _exception_update(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    exception_id = str(arguments.get("exception_id") or "").strip()
    if not exception_id:
        return {"success": False, "error": "exception_id 不能为空"}
    item = auth_db.update_execution_run_exception(
        company_id=str(user.get("company_id") or ""),
        exception_id=exception_id,
        owner_name=arguments.get("owner_name"),
        owner_identifier=arguments.get("owner_identifier"),
        owner_contact_json=arguments.get("owner_contact_json"),
        reminder_status=arguments.get("reminder_status"),
        processing_status=arguments.get("processing_status"),
        fix_status=arguments.get("fix_status"),
        latest_feedback=arguments.get("latest_feedback"),
        feedback_json=arguments.get("feedback_json"),
        is_closed=arguments.get("is_closed"),
    )
    if not item:
        return {"success": False, "error": "执行异常不存在或更新失败"}
    return {"success": True, "exception": item}


def _exception_bulk_update_by_owner(arguments: dict[str, Any]) -> dict[str, Any]:
    company_id = _resolve_write_company_id(
        arguments.get("auth_token", ""), _as_text(arguments.get("company_id"))
    )
    run_id = _as_text(arguments.get("run_id"))
    if not run_id:
        return {"success": False, "error": "run_id 不能为空"}
    run = auth_db.get_execution_run(company_id=company_id, run_id=run_id)
    if not run:
        return {"success": False, "error": "run_id 对应执行记录不存在"}
    items = auth_db.bulk_update_execution_run_exceptions_by_owner(
        company_id=company_id,
        run_id=run_id,
        owner_identifier=_as_text(arguments.get("owner_identifier")),
        reminder_status=arguments.get("reminder_status"),
        processing_status=arguments.get("processing_status"),
        fix_status=arguments.get("fix_status"),
        latest_feedback=arguments.get("latest_feedback"),
        feedback_patch_json=_safe_dict(arguments.get("feedback_json")),
    )
    return {
        "success": True,
        "updated_count": len(items),
        "exceptions": items,
    }


def _scheduler_list_pending_todo_batches(arguments: dict[str, Any]) -> dict[str, Any]:
    _require_scheduler_user(arguments.get("auth_token", ""))
    limit = _as_int(arguments.get("limit"), 200)
    max_age_days = _as_int(arguments.get("max_age_days"), 30)
    batches = auth_db.list_pending_todo_exception_batches(
        limit=max(1, min(limit, 1000)),
        max_age_days=max(1, max_age_days),
    )
    return {"success": True, "count": len(batches), "batches": batches}


def _digestion_key_mappings(key_columns_config: dict[str, Any]) -> list[dict[str, str]]:
    """解析 recon 规则 key_columns 的 join key 映射(与 recon_tool._get_key_mappings 同语义)。"""
    normalized: list[dict[str, str]] = []
    for item in _safe_list(key_columns_config.get("mappings")):
        mapping = _safe_dict(item)
        source_field = _as_text(mapping.get("source_field"))
        target_field = _as_text(mapping.get("target_field"))
        if source_field and target_field:
            normalized.append({"source_field": source_field, "target_field": target_field})
    if normalized:
        return normalized
    source_field = _as_text(key_columns_config.get("source_field"))
    target_field = _as_text(key_columns_config.get("target_field"))
    if source_field and target_field:
        return [{"source_field": source_field, "target_field": target_field}]
    return []


def _exception_to_open_diff(row: dict[str, Any], source_key_field: str) -> dict[str, Any]:
    """exception 行 → digest_diffs 的 open_diff 条目。

    key 值回退链(按真实 detail_json 结构,join_key 在顶层):
    join_key[0].source_value → join_key[0].target_value → 顶层 anomaly_key。
    """
    detail = row.get("detail_json")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except (TypeError, ValueError):
            detail = {}
    detail = _safe_dict(detail)
    key_value = ""
    join_key = [item for item in _safe_list(detail.get("join_key")) if isinstance(item, dict)]
    if join_key:
        key_value = _as_text(join_key[0].get("source_value")) or _as_text(
            join_key[0].get("target_value")
        )
    if not key_value:
        key_value = _as_text(row.get("anomaly_key"))
    return {
        "exception_id": str(row.get("id") or ""),
        "anomaly_type": _as_text(row.get("anomaly_type")),
        "key": {source_key_field: key_value},
    }


def _handle_recon_diff_digestion(arguments: dict[str, Any]) -> dict[str, Any]:
    """差异消化编排:取 run/规则 → open exceptions → 全量两侧 frame → 重判 → 单事务回写。"""
    _require_scheduler_user(arguments.get("worker_token", ""))
    run_id = _as_text(arguments.get("run_id"))
    if not run_id:
        return {"success": False, "error": "run_id 不能为空"}

    run = auth_db.get_execution_run_by_id(run_id=run_id)
    if not run:
        return {"success": False, "error": "run_id 对应执行记录不存在"}
    company_id = str(run.get("company_id") or "")
    scheme_code = _as_text(run.get("scheme_code"))
    scheme = auth_db.get_execution_scheme(company_id=company_id, scheme_code=scheme_code)
    if not scheme:
        return {"success": False, "error": f"run 关联方案不存在 (scheme_code={scheme_code})"}
    proc_rule_code = _as_text(scheme.get("proc_rule_code"))
    recon_rule_code = _as_text(scheme.get("recon_rule_code"))
    if not proc_rule_code or not recon_rule_code:
        return {"success": False, "error": "方案缺少 proc_rule_code 或 recon_rule_code,无法差异消化"}

    from tools.rules import get_rule

    proc_rule_row = get_rule(proc_rule_code)
    if not proc_rule_row or not isinstance(proc_rule_row.get("rule"), dict):
        return {"success": False, "error": f"proc 规则不存在或格式无效 (rule_code={proc_rule_code})"}
    recon_rule_row = get_rule(recon_rule_code)
    if not recon_rule_row or not isinstance(recon_rule_row.get("rule"), dict):
        return {"success": False, "error": f"recon 规则不存在或格式无效 (rule_code={recon_rule_code})"}
    proc_rule_json = proc_rule_row["rule"]
    recon_rule = recon_rule_row["rule"]
    rules = [item for item in _safe_list(recon_rule.get("rules")) if isinstance(item, dict)]
    recon_config = _safe_dict((rules[0] if rules else {}).get("recon"))
    key_columns_config = _safe_dict(recon_config.get("key_columns"))
    key_mappings = _digestion_key_mappings(key_columns_config)
    if not key_mappings:
        return {"success": False, "error": f"recon 规则缺少 join key 配置 (rule_code={recon_rule_code})"}
    compare_columns_config = [
        item
        for item in _safe_list(_safe_dict(recon_config.get("compare_columns")).get("columns"))
        if isinstance(item, dict)
    ]
    source_key_field = key_mappings[0]["source_field"]
    target_key_field = key_mappings[0]["target_field"]

    open_rows = auth_db.list_open_execution_run_exceptions(run_id=run_id)
    if not open_rows:
        return {
            "success": True,
            "resolved": 0,
            "reclassified": 0,
            "kept": 0,
            "review_round": int(run.get("review_round") or 0),
            "open_counts": {},
            "message": "无未关闭差异",
        }
    open_diffs = [_exception_to_open_diff(row, source_key_field) for row in open_rows]
    diff_keys = {
        str(diff["key"].get(source_key_field) or "").strip()
        for diff in open_diffs
        if str(diff["key"].get(source_key_field) or "").strip()
    }

    from recon.mcp_server import diff_digestion

    left_df, right_df, meta = diff_digestion.build_full_recon_frames(
        run=run,
        proc_rule_code=proc_rule_code,
        proc_rule_json=proc_rule_json,
        diff_keys=diff_keys,
        left_key_field=source_key_field,
        right_key_field=target_key_field,
    )
    try:
        results = diff_digestion.digest_diffs(
            open_diffs=open_diffs,
            source_df=left_df,
            target_df=right_df,
            key_mappings=key_mappings,
            compare_columns_config=compare_columns_config,
            rule_id=recon_rule_code,
            key_columns_config=key_columns_config,
        )
    except ValueError as exc:
        # digest_diffs 的支持范围守卫(复合 key / transformations):宁可整轮报错,不可错判
        logger.warning("[recon][diff_digestion] run %s 重判被守卫拦截: %s", run_id, exc)
        return {"success": False, "error": str(exc)}

    review_round = int(run.get("review_round") or 0) + 1
    writeback = auth_db.apply_diff_digestion_results(
        run_id=run_id,
        results=results,
        review_round=review_round,
        digestion_meta=meta,
    )

    # Refresh the period rollup so post-digestion counts/amounts flow into the daily digest
    # (the digest reads recon_period_rollup, which the digestion writeback above does not touch).
    # Best-effort: re-run the full comparison over the same frames, fold in the digestion outcomes,
    # and re-persist the rollup via the canonical engine. A failure here must NEVER fail digestion —
    # worst case the rollup stays at its pre-digestion value (current behaviour, no regression).
    rollup_refreshed = False
    try:
        from recon.mcp_server import recon_tool as _recon_tool

        refreshed_diff = _recon_tool._execute_comparison(
            df_source=left_df,
            df_target=right_df,
            key_mappings=key_mappings,
            compare_columns_config=compare_columns_config,
            rule_id=recon_rule_code,
            key_columns_config=key_columns_config,
        )
        diff_digestion.apply_outcomes_to_diff_result(
            refreshed_diff,
            results,
            source_key_field=source_key_field,
            target_key_field=target_key_field,
        )
        run_context = dict(run.get("run_context_json") or {})
        run_context["execution_run_id"] = run_id
        rollup_cfg = dict(run_context.get("rollup") or {})
        if rollup_cfg and not rollup_cfg.get("as_of_ts"):
            rollup_cfg["as_of_ts"] = datetime.now(timezone.utc).isoformat()
            run_context["rollup"] = rollup_cfg
        rollup_result: dict[str, Any] = {}
        _recon_tool._maybe_attach_period_rollup(
            rollup_result, refreshed_diff, {"run_context": run_context}
        )
        rollup_refreshed = str(rollup_result.get("period_rollup_status") or "") == "succeeded"
    except Exception as exc:  # noqa: BLE001 — best-effort, digestion already committed
        logger.warning(
            "[recon][diff_digestion] run %s 消化后 rollup 刷新失败(不影响消化): %s", run_id, exc
        )

    return {
        "success": True,
        "resolved": writeback["resolved"],
        "reclassified": writeback["reclassified"],
        "kept": writeback["kept"],
        "open_counts": writeback["open_counts"],
        "review_round": review_round,
        "rollup_refreshed": rollup_refreshed,
        "fetch_degraded": bool(meta.get("fetch_degraded")),
    }


def _validate_proc_source_tables(rule_json: dict[str, Any]) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    for step in _safe_list(rule_json.get("steps")):
        step_dict = _safe_dict(step)
        if _as_text(step_dict.get("action")) != "write_dataset":
            continue
        step_id = _as_text(step_dict.get("step_id")) or "write_dataset"
        for index, source in enumerate(_safe_list(step_dict.get("sources")), start=1):
            source_dict = _safe_dict(source)
            table_name = _as_text(source_dict.get("table"))
            if table_name and table_name.lower() != "unknown":
                continue
            alias = _as_text(source_dict.get("alias")) or f"source_{index}"
            errors.append(
                {
                    "path": f"$.steps[{step_id}].sources[{index - 1}].table",
                    "step_id": step_id,
                    "alias": alias,
                    "message": f"step `{step_id}` 的 source `{alias}` 缺少 table 绑定",
                }
            )
    return errors


def _proc_draft_trial(arguments: dict[str, Any]) -> dict[str, Any]:
    _require_user(arguments.get("auth_token", ""))
    rule_json = arguments.get("proc_rule_json")
    input_plan_json = _safe_dict(arguments.get("input_plan_json"))
    if not isinstance(rule_json, dict):
        return {"success": False, "error": "proc_rule_json 必须是对象"}

    validation = validate_rule_record(
        {"rule_code": "draft_proc", "rule": rule_json},
        expected_kind="proc_entry",
    )
    if not validation.get("success"):
        errors = _safe_list(validation.get("validation_errors"))
        return {
            "success": False,
            "trial_status": "invalid",
            "backend": "schema_validator",
            "ready_for_confirm": False,
            "error": "proc 草稿校验失败",
            "errors": [item for item in errors if isinstance(item, dict)],
            "validation": validation,
        }

    uploaded_files = _safe_list(arguments.get("uploaded_files"))
    uploaded_file_dicts = [v for v in uploaded_files if isinstance(v, dict)]
    sample_datasets = [v for v in _safe_list(arguments.get("sample_datasets")) if isinstance(v, dict)]
    normalized_rule = _normalize_recon_output_rule(_safe_dict(validation.get("rule")))
    missing_source_bindings = _validate_proc_source_tables(normalized_rule)
    if missing_source_bindings:
        return {
            "success": False,
            "trial_status": "invalid",
            "backend": "preflight_validator",
            "ready_for_confirm": False,
            "error": "proc 草稿缺少源表绑定，请先补齐 write_dataset.sources[].table",
            "errors": missing_source_bindings,
            "normalized_rule": normalized_rule,
        }
    requested_expected_targets = {
        _as_text(item)
        for item in _safe_list(arguments.get("expected_targets"))
        if _as_text(item)
    }
    expected_targets = requested_expected_targets or {
        _as_text(_safe_dict(step).get("target_table"))
        for step in _safe_list(normalized_rule.get("steps"))
        if _as_text(_safe_dict(step).get("target_table"))
    }
    require_both_sides = bool(arguments.get("require_both_sides", True))
    temp_input_dir: str | None = None
    temp_output_dir: str | None = None
    source_samples: list[dict[str, Any]] = []
    input_warnings: list[str] = []

    try:
        validated_files, preloaded_frames, source_samples, input_warnings, temp_input_dir = _build_proc_trial_inputs(
            uploaded_files=uploaded_file_dicts,
            sample_datasets=sample_datasets,
            input_plan_json=input_plan_json,
        )
        valid_input_tables = len(validated_files) + len(preloaded_frames)
        if valid_input_tables == 0:
            return {
                "success": False,
                "trial_status": "input_missing",
                "backend": "trial_input_builder",
                "ready_for_confirm": False,
                "error": "缺少可用于试跑的数据样本，请先选择数据集或提供 sample_rows。",
                "errors": [{"message": "缺少可用于试跑的数据样本"}],
                "warnings": input_warnings,
                "highlights": [
                    f"上传文件条数: {len(uploaded_file_dicts)}",
                    f"样本数据集条数: {len(sample_datasets)}",
                ],
                "metrics": {
                    "uploaded_files_total": len(uploaded_files),
                    "uploaded_files_valid": len(uploaded_file_dicts),
                    "sample_datasets_total": len(sample_datasets),
                    "sample_datasets_valid": len(preloaded_frames),
                    "step_nodes": len(_safe_list(normalized_rule.get("steps"))),
                },
                "normalized_rule": normalized_rule,
            }

        temp_output_dir = tempfile.mkdtemp(prefix="proc_trial_output_")
        from proc.mcp_server.steps_runtime import execute_steps_rule_to_frames

        frame_outputs = execute_steps_rule_to_frames(
            rule_code="draft_proc_trial",
            rule_data=normalized_rule,
            validated_files=validated_files,
            output_dir=temp_output_dir,
            preloaded_frames=preloaded_frames,
        )

        output_samples: list[dict[str, Any]] = []
        output_targets: set[str] = set()
        output_warnings: list[str] = []
        for item in frame_outputs:
            target_table = _as_text(item.get("target_table"))
            output_file = _as_text(item.get("output_file"))
            output_targets.add(target_table)
            preview_rows: list[dict[str, Any]] = []
            output_df = item.get("dataframe")
            if isinstance(output_df, pd.DataFrame):
                preview_rows = _dataframe_to_preview_rows(output_df, limit=None)
            elif output_file:
                try:
                    preview_rows = _dataframe_to_preview_rows(_read_output_dataframe(output_file), limit=None)
                except Exception as exc:  # noqa: BLE001
                    output_warnings.append(f"读取输出 {target_table or output_file} 抽样失败：{exc}")
            output_samples.append(
                {
                    "side": _infer_preview_side(target_table),
                    "title": target_table or "output",
                    "target_table": target_table,
                    "row_count": _as_int(item.get("row_count"), 0, minimum=0),
                    "rows": preview_rows,
                    "output_file": output_file,
                    "output_mode": "memory" if isinstance(output_df, pd.DataFrame) else "file",
                }
            )

        has_left_output = "left_recon_ready" in output_targets
        has_right_output = "right_recon_ready" in output_targets
        has_left_preview_rows = any(
            item.get("target_table") == "left_recon_ready" and bool(item.get("rows"))
            for item in output_samples
        )
        has_right_preview_rows = any(
            item.get("target_table") == "right_recon_ready" and bool(item.get("rows"))
            for item in output_samples
        )
        output_row_counts = {
            _as_text(item.get("target_table")): _as_int(
                item.get("row_count"),
                len(_safe_list(item.get("rows"))),
                minimum=0,
            )
            for item in output_samples
            if _as_text(item.get("target_table"))
        }
        if require_both_sides:
            ready_for_confirm = (
                has_left_output
                and has_right_output
                and has_left_preview_rows
                and has_right_preview_rows
            )
        else:
            ready_for_confirm = bool(expected_targets) and expected_targets.issubset(output_targets)
            if ready_for_confirm:
                ready_for_confirm = all(
                    any(item.get("target_table") == target and bool(item.get("rows")) for item in output_samples)
                    for target in expected_targets
                )
        warnings = [*input_warnings, *output_warnings]
        if expected_targets and not expected_targets.issubset(output_targets):
            missing_targets = sorted(expected_targets - output_targets)
            warnings.append(f"试跑未生成预期输出：{', '.join(missing_targets)}")
        if require_both_sides:
            if not has_left_preview_rows or not has_right_preview_rows:
                warnings.append(
                    "试跑已生成结果表，但部分结果表没有可展示数据："
                    f"left_recon_ready {output_row_counts.get('left_recon_ready', 0)} 行，"
                    f"right_recon_ready {output_row_counts.get('right_recon_ready', 0)} 行。"
                )
            if not ready_for_confirm:
                warnings.append("试跑未同时生成 left_recon_ready 与 right_recon_ready。")
        elif expected_targets and not ready_for_confirm:
            warnings.append(
                "试跑未生成指定目标表的可展示抽样结果："
                + ", ".join(sorted(expected_targets))
            )

        return {
            "success": True,
            "trial_status": "executed",
            "backend": "steps_runtime",
            "ready_for_confirm": ready_for_confirm,
            "message": (
                "proc 试跑执行完成。"
                if ready_for_confirm
                else "proc 试跑已执行，但整理结果还不能直接进入对账。"
            ),
            "summary": (
                "已完成数据整理试跑，左右两侧对账数据均已生成。"
                if ready_for_confirm
                else (
                    "已完成数据整理试跑，但左右对账输出仍不完整："
                    f"left_recon_ready {output_row_counts.get('left_recon_ready', 0)} 行，"
                    f"right_recon_ready {output_row_counts.get('right_recon_ready', 0)} 行。"
                )
            ),
            "rule_type": str(validation.get("rule_type") or ""),
            "uploaded_files_count": len(validated_files),
            "errors": [],
            "warnings": warnings,
            "highlights": [
                f"输入样本数: {len(source_samples)}",
                f"输出结果表: {', '.join(sorted(output_targets)) or '--'}",
            ],
            "metrics": {
                "uploaded_files_total": len(uploaded_files),
                "uploaded_files_valid": len(uploaded_file_dicts),
                "sample_datasets_total": len(sample_datasets),
                "sample_datasets_valid": len(preloaded_frames),
                "input_tables_valid": valid_input_tables,
                "input_plan_dataset_count": len(_flatten_input_plan_entries(input_plan_json)),
                "step_nodes": len(_safe_list(normalized_rule.get("steps"))),
                "output_tables": len(output_targets),
            },
            "input_plan_json": input_plan_json,
            "expected_targets": sorted(expected_targets),
            "require_both_sides": require_both_sides,
            "normalized_rule": normalized_rule,
            "source_samples": source_samples,
            "output_samples": output_samples,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "trial_status": "failed",
            "backend": "steps_runtime",
            "ready_for_confirm": False,
            "error": f"proc 试跑执行失败：{exc}",
            "errors": _format_trial_errors([exc]),
            "warnings": input_warnings,
            "highlights": [
                f"上传文件条数: {len(uploaded_file_dicts)}",
                f"样本数据集条数: {len(sample_datasets)}",
            ],
            "metrics": {
                "uploaded_files_total": len(uploaded_files),
                "uploaded_files_valid": len(uploaded_file_dicts),
                "sample_datasets_total": len(sample_datasets),
                "step_nodes": len(_safe_list(normalized_rule.get("steps"))),
            },
            "normalized_rule": normalized_rule,
            "source_samples": source_samples,
        }
    finally:
        for path in (temp_input_dir, temp_output_dir):
            if path:
                shutil.rmtree(path, ignore_errors=True)


def _recon_draft_trial(arguments: dict[str, Any]) -> dict[str, Any]:
    _require_user(arguments.get("auth_token", ""))
    rule_json = arguments.get("recon_rule_json")
    if not isinstance(rule_json, dict):
        return {"success": False, "error": "recon_rule_json 必须是对象"}

    validation = validate_rule_record(
        {"rule_code": "draft_recon", "rule": rule_json},
        expected_kind="recon",
    )
    if not validation.get("success"):
        errors = _safe_list(validation.get("validation_errors"))
        return {
            "success": False,
            "trial_status": "invalid",
            "backend": "schema_validator",
            "ready_for_confirm": False,
            "error": "recon 草稿校验失败",
            "errors": [item for item in errors if isinstance(item, dict)],
            "validation": validation,
        }

    validated_inputs = [item for item in _safe_list(arguments.get("validated_inputs")) if isinstance(item, dict)]
    sample_datasets = [item for item in _safe_list(arguments.get("sample_datasets")) if isinstance(item, dict)]
    normalized_rule = _normalize_recon_output_rule(_safe_dict(validation.get("rule")))
    temp_input_dir: str | None = None
    temp_output_dir: str | None = None

    try:
        normalized_inputs, preloaded_frames, source_samples, input_warnings, temp_input_dir = _build_recon_trial_inputs(
            validated_inputs=validated_inputs,
            sample_datasets=sample_datasets,
        )
        if not normalized_inputs:
            return {
                "success": False,
                "trial_status": "input_missing",
                "backend": "trial_input_builder",
                "ready_for_confirm": False,
                "error": "缺少可用于试跑的左右样例数据，请先完成数据整理试跑或提供样例数据。",
                "errors": [{"message": "缺少可用于试跑的左右样例数据"}],
                "warnings": input_warnings,
                "highlights": [
                    f"validated_inputs 条数: {len(validated_inputs)}",
                    f"样例数据集条数: {len(sample_datasets)}",
                ],
                "metrics": {
                    "validated_inputs_total": len(validated_inputs),
                    "validated_inputs_valid": 0,
                    "sample_datasets_total": len(sample_datasets),
                    "recon_rules_count": len(_safe_list(normalized_rule.get("rules"))),
                },
                "normalized_rule": normalized_rule,
            }

        from recon.mcp_server import recon_tool

        temp_output_dir = tempfile.mkdtemp(prefix="recon_trial_output_")
        table_input_map = {
            _as_text(item.get("table_name")): item
            for item in normalized_inputs
            if _as_text(item.get("table_name"))
        }
        rule_results: list[dict[str, Any]] = []
        preview_payloads: list[dict[str, Any]] = []

        for rule_item in _safe_list(normalized_rule.get("rules")):
            item_dict = _safe_dict(rule_item)
            rule_id = _as_text(normalized_rule.get("rule_id")) or "DRAFT_RECON_RULE"
            rule_name = _as_text(normalized_rule.get("rule_name")) or "未命名对账逻辑"
            source_file_config = _safe_dict(item_dict.get("source_file"))
            target_file_config = _safe_dict(item_dict.get("target_file"))
            source_input = recon_tool._find_input_by_identification(  # noqa: SLF001
                _safe_dict(source_file_config.get("identification")),
                table_input_map,
                rule_id,
                "source",
            )
            target_input = recon_tool._find_input_by_identification(  # noqa: SLF001
                _safe_dict(target_file_config.get("identification")),
                table_input_map,
                rule_id,
                "target",
            )
            if source_input is None or target_input is None:
                missing = "source" if source_input is None else "target"
                rule_results.append(
                    {
                        "success": False,
                        "status": "skipped",
                        "rule_id": rule_id,
                        "rule_name": rule_name,
                        "skip_reason": f"missing_{missing}_input",
                        "message": f"缺少{missing}输入，无法执行试跑",
                    }
                )
                continue

            df_source, source_ref = _resolve_recon_trial_input_to_df(
                source_input,
                rule_id=rule_id,
                table_name=_as_text(source_file_config.get("table_name")) or "源数据",
                preloaded_frames=preloaded_frames,
            )
            df_target, target_ref = _resolve_recon_trial_input_to_df(
                target_input,
                rule_id=rule_id,
                table_name=_as_text(target_file_config.get("table_name")) or "目标数据",
                preloaded_frames=preloaded_frames,
            )

            source_rows = _dataframe_to_preview_rows(df_source, limit=None)
            target_rows = _dataframe_to_preview_rows(df_target, limit=None)
            logger.info(
                "[execution_recon_draft_trial] input rule_id=%s source_table=%s source_rows=%d target_table=%s target_rows=%d",
                rule_id,
                _as_text(source_file_config.get("table_name")) or source_ref,
                len(df_source),
                _as_text(target_file_config.get("table_name")) or target_ref,
                len(df_target),
            )

            df_source = recon_tool.filter_dataframe_by_rule_config(df_source, source_file_config)
            df_target = recon_tool.filter_dataframe_by_rule_config(df_target, target_file_config)
            df_source = recon_tool._apply_column_mapping(df_source, _safe_dict(source_file_config.get("column_mapping")))  # noqa: SLF001
            df_target = recon_tool._apply_column_mapping(df_target, _safe_dict(target_file_config.get("column_mapping")))  # noqa: SLF001

            recon_config = _safe_dict(item_dict.get("recon") or item_dict.get("reconciliation_config"))
            key_columns_config = _safe_dict(recon_config.get("key_columns"))
            compare_columns_config = _safe_list(_safe_dict(recon_config.get("compare_columns")).get("columns"))
            aggregation_config = _safe_dict(recon_config.get("aggregation"))
            if aggregation_config.get("enabled", False):
                df_source = recon_tool._apply_aggregation(df_source, aggregation_config, rule_id, "source")  # noqa: SLF001
                df_target = recon_tool._apply_aggregation(df_target, aggregation_config, rule_id, "target")  # noqa: SLF001

            diff_result = recon_tool._execute_comparison(  # noqa: SLF001
                df_source=df_source,
                df_target=df_target,
                key_mappings=recon_tool._get_key_mappings(key_columns_config),  # noqa: SLF001
                compare_columns_config=compare_columns_config,
                rule_id=rule_id,
                key_columns_config=key_columns_config,
            )
            output_path = recon_tool._write_recon_result(  # noqa: SLF001
                diff_result=diff_result,
                output_dir=temp_output_dir,
                output_config=_safe_dict(item_dict.get("output")),
                rule_id=rule_id,
                rule_name=rule_name,
                rule=item_dict,
                key_columns_config=key_columns_config,
                compare_columns_config=compare_columns_config,
            )
            matched_with_diff_df = diff_result.get("matched_with_diff")
            source_only_df = diff_result.get("source_only")
            target_only_df = diff_result.get("target_only")
            matched_exact_df = diff_result.get("matched_exact")
            matched_with_diff = matched_with_diff_df if isinstance(matched_with_diff_df, pd.DataFrame) else pd.DataFrame()
            source_only = source_only_df if isinstance(source_only_df, pd.DataFrame) else pd.DataFrame()
            target_only = target_only_df if isinstance(target_only_df, pd.DataFrame) else pd.DataFrame()
            matched_exact = matched_exact_df if isinstance(matched_exact_df, pd.DataFrame) else pd.DataFrame()
            logger.info(
                "[execution_recon_draft_trial] result rule_id=%s source_rows=%d target_rows=%d matched_exact=%d matched_with_diff=%d source_only=%d target_only=%d",
                rule_id,
                len(df_source),
                len(df_target),
                len(matched_exact),
                len(matched_with_diff),
                len(source_only),
                len(target_only),
            )
            rule_results.append(
                {
                    "success": True,
                    "status": "succeeded",
                    "rule_id": rule_id,
                    "rule_name": rule_name,
                    "source_file": source_ref,
                    "target_file": target_ref,
                    "source_rows": len(df_source),
                    "target_rows": len(df_target),
                    "matched_with_diff": len(matched_with_diff),
                    "source_only": len(source_only),
                    "target_only": len(target_only),
                    "matched_exact": len(matched_exact),
                    "output_file": output_path,
                    "message": (
                        f"试跑完成：差异 {len(matched_with_diff)} 条，"
                        f"左侧独有 {len(source_only)} 条，右侧独有 {len(target_only)} 条"
                    ),
                }
            )
            preview_payloads.append(
                {
                    "rule_id": rule_id,
                    "rule_name": rule_name,
                    "left_samples": source_rows,
                    "right_samples": target_rows,
                    "matched_with_diff_samples": _dataframe_to_preview_rows(matched_with_diff, limit=None),
                    "source_only_samples": _dataframe_to_preview_rows(source_only, limit=None),
                    "target_only_samples": _dataframe_to_preview_rows(target_only, limit=None),
                    "matched_exact_samples": _dataframe_to_preview_rows(matched_exact),
                    "result_summary": {
                        "matched_exact": len(matched_exact),
                        "matched_with_diff": len(matched_with_diff),
                        "source_only": len(source_only),
                        "target_only": len(target_only),
                    },
                }
            )

        summary = recon_tool._build_recon_summary(rule_results)  # noqa: SLF001
        status = recon_tool._derive_recon_status(summary)  # noqa: SLF001
        primary_preview = preview_payloads[0] if preview_payloads else {}
        ready_for_confirm = (
            summary.get("failed_rules", 0) == 0
            and summary.get("succeeded_rules", 0) > 0
        )
        warnings = list(input_warnings)
        if not preview_payloads:
            warnings.append("未产出可展示的对账试跑结果。")
        return {
            "success": ready_for_confirm,
            "trial_status": "executed" if preview_payloads else "failed",
            "backend": "recon_runtime",
            "ready_for_confirm": ready_for_confirm,
            "message": (
                "recon 试跑执行完成。"
                if ready_for_confirm
                else "recon 试跑已执行，但仍存在未匹配输入或差异结果，请继续调整。"
            ),
            "summary": (
                "已完成对账试跑，可继续保存方案。"
                if ready_for_confirm
                else "已完成对账试跑，但结果仍需继续调整。"
            ),
            "rule_type": str(validation.get("rule_type") or ""),
            "validated_inputs_count": len(normalized_inputs),
            "errors": [],
            "warnings": warnings,
            "highlights": [
                f"输入数据条目: {len(normalized_inputs)}",
                f"成功执行规则数: {summary.get('succeeded_rules', 0)}",
            ],
            "metrics": {
                "validated_inputs_total": len(validated_inputs),
                "validated_inputs_valid": len(normalized_inputs),
                "sample_datasets_total": len(sample_datasets),
                "recon_rules_count": len(_safe_list(normalized_rule.get("rules"))),
            },
            "normalized_rule": normalized_rule,
            "source_samples": source_samples,
            "left_samples": primary_preview.get("left_samples", []),
            "right_samples": primary_preview.get("right_samples", []),
            "result_samples": {
                "matched_with_diff": primary_preview.get("matched_with_diff_samples", []),
                "source_only": primary_preview.get("source_only_samples", []),
                "target_only": primary_preview.get("target_only_samples", []),
                "matched_exact": primary_preview.get("matched_exact_samples", []),
            },
            "result_summary": primary_preview.get("result_summary", {}),
            "results": rule_results,
            "preview_results": preview_payloads,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "trial_status": "failed",
            "backend": "recon_runtime",
            "ready_for_confirm": False,
            "error": f"recon 试跑执行失败：{exc}",
            "errors": _format_trial_errors([exc]),
            "warnings": [],
            "highlights": [
                f"validated_inputs 条数: {len(validated_inputs)}",
                f"样例数据集条数: {len(sample_datasets)}",
            ],
            "metrics": {
                "validated_inputs_total": len(validated_inputs),
                "sample_datasets_total": len(sample_datasets),
                "recon_rules_count": len(_safe_list(normalized_rule.get("rules"))),
            },
            "normalized_rule": normalized_rule,
        }
    finally:
        for path in (temp_input_dir, temp_output_dir):
            if path:
                shutil.rmtree(path, ignore_errors=True)


def _proc_rule_compatibility_check(arguments: dict[str, Any]) -> dict[str, Any]:
    _require_user(arguments.get("auth_token", ""))
    rule_json = arguments.get("proc_rule_json")
    if not isinstance(rule_json, dict):
        return {"success": False, "error": "proc_rule_json 必须是对象"}
    validation = validate_rule_record(
        {"rule_code": "compat_proc", "rule": rule_json},
        expected_kind="proc_entry",
    )
    if not validation.get("success"):
        return {
            "success": False,
            "status": "invalid",
            "message": "proc 规则结构校验失败",
            "validation": validation,
            "issues": [item for item in _safe_list(validation.get("validation_errors")) if isinstance(item, dict)],
        }
    normalized_rule = _normalize_recon_output_rule(_safe_dict(validation.get("rule")))
    sample_datasets = [item for item in _safe_list(arguments.get("sample_datasets")) if isinstance(item, dict)]
    return _build_field_compatibility_report(
        normalized_rule=normalized_rule,
        expected_kind="proc_steps",
        required_fields=_extract_proc_required_fields(normalized_rule),
        observed_fields=_build_observed_fields_by_side(sample_datasets),
    )


def _recon_rule_compatibility_check(arguments: dict[str, Any]) -> dict[str, Any]:
    _require_user(arguments.get("auth_token", ""))
    rule_json = arguments.get("recon_rule_json")
    if not isinstance(rule_json, dict):
        return {"success": False, "error": "recon_rule_json 必须是对象"}
    validation = validate_rule_record(
        {"rule_code": "compat_recon", "rule": rule_json},
        expected_kind="recon",
    )
    if not validation.get("success"):
        return {
            "success": False,
            "status": "invalid",
            "message": "recon 规则结构校验失败",
            "validation": validation,
            "issues": [item for item in _safe_list(validation.get("validation_errors")) if isinstance(item, dict)],
        }
    normalized_rule = _safe_dict(validation.get("rule"))
    sample_datasets = [item for item in _safe_list(arguments.get("sample_datasets")) if isinstance(item, dict)]
    return _build_field_compatibility_report(
        normalized_rule=normalized_rule,
        expected_kind="recon",
        required_fields=_extract_recon_required_fields(normalized_rule),
        observed_fields=_build_observed_fields_by_side(sample_datasets),
    )
