"""自动对账任务与异常闭环 REST API。"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query
import jwt
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

from graphs.recon.auto_run_service import (
    append_execution_run_retry_history,
    execute_run_plan_run,
    execute_auto_task_run,
    finalize_and_deliver_daily_digest,
    prepare_execution_run_rerun,
    send_exception_reminder,
    send_execution_run_exception_reminder,
    sweep_diff_digestion,
    sync_execution_run_exception_reminder,
    sync_exception_reminder,
    sync_pending_todo_exceptions,
)
from graphs.recon.binding_date_fields import (
    extract_source_items_from_scheme_meta,
    infer_binding_side,
    normalize_binding_query_date_field,
    safe_list,
    text,
)
from services.notifications import get_notification_adapter
from services.notifications.repository import (
    load_company_channel_config,
    load_company_channel_config_by_id,
)
from graphs.recon.scheme_rule_registry import ensure_scheme_rule_saved
from graphs.recon.scheme_execution_service import (
    check_scheme_readiness,
    execute_scheme_range,
    list_scheme_manifest,
)
from tools.mcp_client import (
    execution_run_exception_bulk_update_by_owner,
    execution_run_exception_get,
    execution_run_exception_update,
    execution_run_exceptions,
    execution_run_delete,
    execution_run_get,
    execution_run_list,
    execution_run_public_exception_bundle,
    execution_run_update,
    execution_run_plan_create,
    execution_run_plan_delete,
    execution_run_plan_get,
    execution_run_plan_list,
    execution_run_plan_update,
    execution_scheme_create,
    execution_scheme_delete,
    execution_scheme_get,
    execution_scheme_list,
    execution_scheme_update,
    recon_auto_run_create,
    recon_auto_run_exceptions,
    recon_auto_run_get,
    recon_auto_run_list,
    recon_auto_run_rerun,
    recon_auto_run_update,
    recon_auto_run_verify,
    recon_digest_public_bundle,
    recon_digest_public_export,
    recon_digest_subscription_list,
    recon_digest_subscription_upsert,
    recon_auto_task_create,
    recon_auto_task_delete,
    recon_auto_task_get,
    recon_auto_task_list,
    recon_auto_task_update,
    recon_exception_get,
    recon_exception_update,
    recon_queue_enqueue,
    recon_queue_find_active,
)

router = APIRouter(prefix="/recon", tags=["recon-auto"])
JWT_SECRET = os.getenv("JWT_SECRET", "tally-secret-change-in-production")
JWT_ALGORITHM = "HS256"


def _extract_auth_token(authorization: Optional[str]) -> str:
    if not authorization:
        return ""
    return authorization.replace("Bearer ", "") if authorization.startswith("Bearer ") else authorization


def _get_user_from_token(token: str) -> dict[str, Any] | None:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except Exception:
        return None
    return {
        "user_id": payload.get("sub"),
        "username": payload.get("username"),
        "role": payload.get("role"),
        "company_id": payload.get("company_id"),
        "department_id": payload.get("department_id"),
    }


def _build_trigger_user_context(user: dict[str, Any] | None) -> dict[str, Any]:
    if not user:
        return {}
    return {
        "user_id": str(user.get("user_id") or ""),
        "username": str(user.get("username") or ""),
        "role": str(user.get("role") or ""),
        "company_id": str(user.get("company_id") or ""),
        "department_id": str(user.get("department_id") or ""),
    }


def _merge_trigger_user_context(
    run_context: dict[str, Any] | None,
    user: dict[str, Any] | None,
) -> dict[str, Any]:
    merged = dict(run_context or {})
    trigger_user = _build_trigger_user_context(user)
    if trigger_user and not isinstance(merged.get("trigger_user"), dict):
        merged["trigger_user"] = trigger_user
    return merged


class AutoTaskCreateRequest(BaseModel):
    task_name: str
    rule_code: str
    is_enabled: bool = True
    schedule_type: str = "daily"
    schedule_expr: str = ""
    biz_date_offset: str = "T-1"
    max_wait_until: str = ""
    retry_policy_json: dict[str, Any] = Field(default_factory=dict)
    input_mode: str = "bound_source"
    bound_data_source_ids: list[str] = Field(default_factory=list)
    completeness_policy_json: dict[str, Any] = Field(default_factory=dict)
    auto_create_exceptions: bool = True
    auto_remind: bool = False
    channel_config_id: str = ""
    reminder_policy_json: dict[str, Any] = Field(default_factory=dict)
    owner_mapping_json: dict[str, Any] = Field(default_factory=dict)
    task_meta_json: dict[str, Any] = Field(default_factory=dict)
    input_bindings: list[dict[str, Any]] = Field(default_factory=list)


class AutoTaskUpdateRequest(BaseModel):
    task_name: Optional[str] = None
    rule_code: Optional[str] = None
    is_enabled: Optional[bool] = None
    schedule_type: Optional[str] = None
    schedule_expr: Optional[str] = None
    biz_date_offset: Optional[str] = None
    max_wait_until: Optional[str] = None
    retry_policy_json: Optional[dict[str, Any]] = None
    input_mode: Optional[str] = None
    bound_data_source_ids: Optional[list[str]] = None
    completeness_policy_json: Optional[dict[str, Any]] = None
    auto_create_exceptions: Optional[bool] = None
    auto_remind: Optional[bool] = None
    channel_config_id: Optional[str] = None
    reminder_policy_json: Optional[dict[str, Any]] = None
    owner_mapping_json: Optional[dict[str, Any]] = None
    task_meta_json: Optional[dict[str, Any]] = None
    input_bindings: Optional[list[dict[str, Any]]] = None


class AutoRunCreateRequest(BaseModel):
    auto_task_id: str
    biz_date: str
    trigger_mode: str = "cron"
    run_status: str = "scheduled"
    readiness_status: str = "waiting_data"
    closure_status: str = "open"
    task_snapshot_json: dict[str, Any] = Field(default_factory=dict)
    source_snapshot_json: dict[str, Any] = Field(default_factory=dict)
    recon_result_summary_json: dict[str, Any] = Field(default_factory=dict)
    anomaly_count: int = 0


class AutoRunUpdateRequest(BaseModel):
    run_status: Optional[str] = None
    readiness_status: Optional[str] = None
    closure_status: Optional[str] = None
    recon_result_summary_json: Optional[dict[str, Any]] = None
    anomaly_count: Optional[int] = None
    error_message: Optional[str] = None
    started_at_now: bool = False
    finished_at_now: bool = False


class AutoRunActionRequest(BaseModel):
    reason: str = ""


class ExecutionRunRerunRequest(BaseModel):
    original_run_id: str
    exception_id: str = ""
    reason: str = ""


class AutoTaskExecuteRequest(BaseModel):
    biz_date: str
    trigger_mode: str = "manual"
    run_context: dict[str, Any] = Field(default_factory=dict)
    input_bindings: list[dict[str, Any]] = Field(default_factory=list)


class RunPlanExecuteRequest(BaseModel):
    biz_date: str = ""
    trigger_mode: str = "manual"
    run_context: dict[str, Any] = Field(default_factory=dict)


class SchemeDateRange(BaseModel):
    start: str
    end_exclusive: str


class SchemeReadinessRequest(BaseModel):
    date_range: SchemeDateRange


class SchemeRunRequest(BaseModel):
    date_range: SchemeDateRange
    trigger_mode: str = "enterprise_ai"
    run_context: dict[str, Any] = Field(default_factory=dict)


class DiffDigestionSweepRequest(BaseModel):
    since_date: str = ""


class DigestSubscriptionUpsertRequest(BaseModel):
    subscription_id: str = ""
    domain: str = "ecom"
    view: str
    period: str = "daily"
    scope: dict[str, Any] = Field(default_factory=lambda: {"mode": "company_all"})
    channel_config_id: str = ""
    target_type: str = "user"
    recipient_json: dict[str, Any] = Field(default_factory=dict)
    conversation_id: str = ""
    send_window: dict[str, Any] = Field(default_factory=dict)
    failure_recipients: list[Any] = Field(default_factory=list)
    enabled: bool = True


class DigestFinalizeRequest(BaseModel):
    company_id: str = ""
    biz_date: str
    view: str = ""
    dry_run: bool = False


class ExecutionSchemeCreateRequest(BaseModel):
    scheme_name: str
    scheme_code: str = ""
    scheme_type: str = "recon"
    description: str = ""
    file_rule_code: str = ""
    proc_rule_code: str = ""
    recon_rule_code: str = ""
    scheme_meta_json: dict[str, Any] = Field(default_factory=dict)
    dataset_bindings_json: list[dict[str, Any]] = Field(default_factory=list)
    is_enabled: bool = True


class ExecutionSchemeUpdateRequest(BaseModel):
    scheme_name: Optional[str] = None
    scheme_type: Optional[str] = None
    description: Optional[str] = None
    file_rule_code: Optional[str] = None
    proc_rule_code: Optional[str] = None
    recon_rule_code: Optional[str] = None
    scheme_meta_json: Optional[dict[str, Any]] = None
    dataset_bindings_json: Optional[list[dict[str, Any]]] = None
    is_enabled: Optional[bool] = None


class ExecutionTaskCreateRequest(BaseModel):
    plan_name: str
    plan_code: str = ""
    scheme_code: str
    schedule_type: str = "manual_trigger"
    schedule_expr: str = ""
    biz_date_offset: str = "previous_day"
    input_bindings_json: list[dict[str, Any]] = Field(default_factory=list)
    channel_config_id: str = ""
    summary_recipient: dict[str, Any] = Field(default_factory=dict)
    owner_mapping_json: dict[str, Any] = Field(default_factory=dict)
    plan_meta_json: dict[str, Any] = Field(default_factory=dict)
    is_enabled: bool = True


class ExecutionTaskUpdateRequest(BaseModel):
    plan_name: Optional[str] = None
    scheme_code: Optional[str] = None
    schedule_type: Optional[str] = None
    schedule_expr: Optional[str] = None
    biz_date_offset: Optional[str] = None
    input_bindings_json: Optional[list[dict[str, Any]]] = None
    channel_config_id: Optional[str] = None
    summary_recipient: Optional[dict[str, Any]] = None
    owner_mapping_json: Optional[dict[str, Any]] = None
    plan_meta_json: Optional[dict[str, Any]] = None
    is_enabled: Optional[bool] = None


class ExceptionUpdateRequest(BaseModel):
    owner_name: Optional[str] = None
    owner_identifier: Optional[str] = None
    owner_contact_json: Optional[dict[str, Any]] = None
    reminder_status: Optional[str] = None
    processing_status: Optional[str] = None
    fix_status: Optional[str] = None
    latest_feedback: Optional[str] = None
    feedback_json: Optional[dict[str, Any]] = None
    verify_required: Optional[bool] = None
    verify_run_id: Optional[str] = None
    is_closed: Optional[bool] = None


class ExceptionRemindRequest(BaseModel):
    provider: str = ""
    channel_code: str = ""
    due_time: str = ""
    title: str = ""
    content: str = ""


class ExceptionSyncRequest(BaseModel):
    provider: str = ""
    channel_code: str = ""
    max_polls: int = 1
    poll_interval_seconds: float = 2.0


class ExceptionBatchSyncRequest(BaseModel):
    todo_id: str
    owner_identifier: str = ""
    provider: str = ""
    channel_config_id: str = ""
    channel_code: str = ""
    max_polls: int = 1
    poll_interval_seconds: float = 2.0


class PendingTodoSyncRequest(BaseModel):
    limit: int = 200
    max_age_days: int = 30
    max_polls: int = 1
    poll_interval_seconds: float = 1.0


class OwnerCandidateSearchRequest(BaseModel):
    query: str = ""
    mobile: str = ""
    channel_config_id: str = ""


def _safe_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _extract_owner_contact(owner_payload: dict[str, Any]) -> dict[str, Any]:
    raw_contact = (
        owner_payload.get("contact")
        or owner_payload.get("owner_contact_json")
        or owner_payload.get("contact_json")
        or owner_payload.get("contact_info")
    )
    return _safe_dict(raw_contact)


def _input_plan_base_entries(scheme_meta_json: dict[str, Any]) -> list[dict[str, Any]]:
    input_plan_json = _safe_dict(scheme_meta_json.get("input_plan_json"))
    if not input_plan_json:
        return []

    raw_plans = [item for item in safe_list(input_plan_json.get("plans")) if isinstance(item, dict)]
    plans = raw_plans or ([input_plan_json] if safe_list(input_plan_json.get("datasets")) else [])
    entries: list[dict[str, Any]] = []
    for raw_plan in plans:
        plan = _safe_dict(raw_plan)
        side = text(plan.get("side")).lower()
        for raw_dataset in safe_list(plan.get("datasets")):
            dataset = _safe_dict(raw_dataset)
            read_mode = text(dataset.get("read_mode"), "base").lower() or "base"
            if read_mode != "base" or dataset.get("apply_biz_date_filter") is False:
                continue
            entries.append(
                {
                    **dataset,
                    "side": side if side in {"left", "right"} else "",
                    "label": text(
                        dataset.get("business_name"),
                        dataset.get("display_name"),
                        dataset.get("alias"),
                        dataset.get("table"),
                        dataset.get("resource_key"),
                    ),
                }
            )
    return entries


def _binding_resource_keys(binding: dict[str, Any]) -> set[str]:
    query = _safe_dict(binding.get("query"))
    mapping_config = _safe_dict(binding.get("mapping_config"))
    keys = {
        text(binding.get("resource_key")),
        text(binding.get("table_name")),
        text(binding.get("dataset_code")),
        text(query.get("resource_key")),
        text(mapping_config.get("resource_key")),
        text(mapping_config.get("table_name")),
        text(mapping_config.get("dataset_code")),
    }
    keys.discard("")
    return keys


def _input_plan_entry_resource_keys(entry: dict[str, Any]) -> set[str]:
    keys = {
        text(entry.get("resource_key")),
        text(entry.get("table")),
        text(entry.get("dataset_code")),
    }
    keys.discard("")
    return keys


def _binding_matches_input_plan_entry(binding: dict[str, Any], entry: dict[str, Any]) -> bool:
    entry_side = text(entry.get("side")).lower()
    binding_side = infer_binding_side(binding)
    if entry_side and binding_side and entry_side != binding_side:
        return False

    entry_source_id = text(entry.get("source_id"), entry.get("data_source_id"))
    binding_source_id = text(binding.get("data_source_id"), binding.get("source_id"))
    if entry_source_id and binding_source_id and entry_source_id != binding_source_id:
        return False

    entry_dataset_id = text(entry.get("dataset_id"), entry.get("id"))
    binding_dataset_id = text(binding.get("dataset_id"), _safe_dict(binding.get("query")).get("dataset_id"))
    if entry_dataset_id and binding_dataset_id and entry_dataset_id == binding_dataset_id:
        return True

    return bool(_input_plan_entry_resource_keys(entry) & _binding_resource_keys(binding))


def _find_input_plan_base_bindings_missing_date_field(
    *,
    scheme_meta_json: dict[str, Any],
    input_bindings: list[dict[str, Any]],
) -> list[str]:
    missing: list[str] = []
    for entry in _input_plan_base_entries(scheme_meta_json):
        matched_bindings = [
            binding for binding in input_bindings if _binding_matches_input_plan_entry(binding, entry)
        ]
        has_date_field = any(
            text(_safe_dict(binding.get("query")).get("date_field"), _safe_dict(binding.get("query")).get("biz_date_field"))
            for binding in matched_bindings
        )
        if not has_date_field:
            missing.append(text(entry.get("label"), entry.get("alias"), entry.get("table"), "未命名数据集"))
    return missing


def _mask_mobile(value: str) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) >= 7:
        return f"{digits[:3]}****{digits[-4:]}"
    if len(digits) >= 4:
        return f"****{digits[-4:]}"
    return ""


def _short_identifier(value: str) -> str:
    normalized = str(value or "").strip()
    return normalized[-6:] if len(normalized) > 6 else normalized


def _format_owner_candidate(user: Any, *, fallback_name: str = "") -> dict[str, Any]:
    display_name = text(getattr(user, "display_name", ""), fallback_name, getattr(user, "user_id", "")).strip()
    identifier = text(getattr(user, "user_id", "")).strip()
    organization = text(getattr(user, "organization", "")).strip()
    departments = [
        text(item).strip()
        for item in safe_list(getattr(user, "departments", []))
        if text(item).strip()
    ]
    mobile_masked = _mask_mobile(text(getattr(user, "mobile", "")).strip())
    label_parts = [display_name]
    if departments:
        label_parts.append(" / ".join(departments))
    if organization:
        label_parts.append(organization)
    if mobile_masked:
        label_parts.append(mobile_masked)
    short_id = _short_identifier(identifier)
    if short_id:
        label_parts.append(f"ID后{len(short_id)}位 {short_id}")
    return {
        "display_name": display_name,
        "identifier": identifier,
        "organization": organization,
        "departments": departments,
        "mobile_masked": mobile_masked,
        "disambiguation_label": " · ".join(part for part in label_parts if part),
    }


def _resolve_owner_payload(
    owner_payload: dict[str, Any],
    *,
    adapter: Any,
    organization_label: str,
) -> dict[str, Any]:
    normalized = dict(owner_payload or {})
    owner_name = text(normalized.get("name") or normalized.get("display_name")).strip()
    owner_identifier = text(normalized.get("identifier") or normalized.get("owner_identifier")).strip()
    contact = _extract_owner_contact(normalized)
    mobile = text(contact.get("mobile")).strip()

    if not (owner_name or owner_identifier or mobile):
        return normalized

    if owner_identifier:
        normalized["identifier"] = owner_identifier
        if owner_name:
            normalized["name"] = owner_name
        if contact:
            normalized["contact"] = contact
        return normalized

    lookup_label = mobile or owner_name
    resolved = adapter.resolve_user(mobile=mobile) if mobile else adapter.resolve_user(keyword=owner_name)
    if not resolved.success:
        raise ValueError(
            f"责任人“{lookup_label}”不在“{organization_label}”组织中，请检查后重试"
        )
    if resolved.resolved_user is None:
        count = len(resolved.users or [])
        if count > 1:
            raise ValueError(
                f"责任人“{lookup_label}”在“{organization_label}”组织中匹配到 {count} 个钉钉用户，请填写更准确的姓名"
            )
        raise ValueError(
            f"责任人“{lookup_label}”不在“{organization_label}”组织中，请检查后重试"
        )

    resolved_user = resolved.resolved_user
    normalized["name"] = resolved_user.display_name or owner_name or lookup_label
    normalized["identifier"] = resolved_user.user_id
    merged_contact = dict(contact)
    if resolved_user.mobile and not merged_contact.get("mobile"):
        merged_contact["mobile"] = resolved_user.mobile
    if merged_contact:
        normalized["contact"] = merged_contact
    return normalized


def _load_owner_search_adapter(
    auth_token: str,
    *,
    channel_config_id: str = "",
) -> tuple[Any, str]:
    user = _get_user_from_token(auth_token)
    if not user:
        raise HTTPException(status_code=401, detail="token 无效或已过期，请重新登录")
    company_id = text(user.get("company_id")).strip()
    if not company_id:
        raise HTTPException(status_code=400, detail="当前用户未绑定公司")

    if channel_config_id:
        channel_config = load_company_channel_config_by_id(channel_id=channel_config_id)
        if channel_config is None or text(getattr(channel_config, "company_id", "")).strip() != company_id:
            raise HTTPException(status_code=400, detail="所选协作通道不存在或不可用")
    else:
        channel_config = load_company_channel_config(company_id=company_id)
        if channel_config is None:
            raise HTTPException(status_code=400, detail="请先配置可用的协作通道，再查找责任人")

    adapter = get_notification_adapter(
        provider=text(getattr(channel_config, "provider", "")).strip(),
        channel_config=channel_config,
    )
    organization_label = text(
        getattr(channel_config, "name", ""),
        getattr(channel_config, "channel_code", ""),
        "当前钉钉",
    )
    return adapter, organization_label


async def _normalize_owner_mapping_identifiers(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    owner_mapping = _safe_dict(payload.get("owner_mapping_json"))
    if not owner_mapping:
        return payload

    default_owner = _safe_dict(owner_mapping.get("default_owner"))
    mappings = safe_list(owner_mapping.get("mappings"))
    has_owner_payload = bool(default_owner) or any(
        isinstance(item, dict) and isinstance(item.get("owner"), dict) for item in mappings
    )
    if not has_owner_payload:
        return payload

    user = _get_user_from_token(auth_token)
    if not user:
        raise HTTPException(status_code=401, detail="token 无效或已过期，请重新登录")
    company_id = text(user.get("company_id")).strip()
    if not company_id:
        raise HTTPException(status_code=400, detail="当前用户未绑定公司")

    channel_config_id = text(payload.get("channel_config_id")).strip()
    if channel_config_id:
        channel_config = load_company_channel_config_by_id(channel_id=channel_config_id)
        if channel_config is None or text(getattr(channel_config, "company_id", "")).strip() != company_id:
            raise HTTPException(status_code=400, detail="所选协作通道不存在或不可用")
    else:
        channel_config = load_company_channel_config(company_id=company_id)
        if channel_config is None:
            raise HTTPException(status_code=400, detail="请先配置可用的协作通道，再保存责任人")

    adapter = get_notification_adapter(
        provider=text(getattr(channel_config, "provider", "")).strip(),
        channel_config=channel_config,
    )
    organization_label = text(
        getattr(channel_config, "name", ""),
        getattr(channel_config, "channel_code", ""),
        "当前钉钉",
    )

    try:
        normalized_mapping = dict(owner_mapping)
        if default_owner:
            normalized_mapping["default_owner"] = _resolve_owner_payload(
                default_owner,
                adapter=adapter,
                organization_label=organization_label,
            )
        if mappings:
            normalized_items: list[dict[str, Any]] = []
            for item in mappings:
                if not isinstance(item, dict):
                    continue
                normalized_item = dict(item)
                owner_payload = _safe_dict(item.get("owner"))
                if owner_payload:
                    normalized_item["owner"] = _resolve_owner_payload(
                        owner_payload,
                        adapter=adapter,
                        organization_label=organization_label,
                    )
                normalized_items.append(normalized_item)
            normalized_mapping["mappings"] = normalized_items
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    payload["owner_mapping_json"] = normalized_mapping
    return payload


def _resolve_summary_recipient_payload(
    recipient_payload: dict[str, Any],
    *,
    adapter: Any,
    organization_label: str,
    channel_config: Any,
    channel_config_id: str,
) -> dict[str, Any]:
    recipient = dict(recipient_payload or {})
    display_name = text(recipient.get("display_name") or recipient.get("name")).strip()
    user_id = text(
        recipient.get("user_id")
        or recipient.get("identifier")
        or recipient.get("provider_user_id")
    ).strip()
    mobile = text(recipient.get("mobile") or recipient.get("phone")).strip()
    query = text(recipient.get("query") or display_name).strip()

    if not (user_id or mobile or query):
        raise ValueError("请填写对账汇总接收人的姓名、手机号或平台用户 ID")

    if user_id:
        resolved = adapter.resolve_user(user_id=user_id)
    elif mobile:
        resolved = adapter.resolve_user(mobile=mobile)
    else:
        resolved = adapter.resolve_user(keyword=query)

    if not resolved.success:
        lookup_label = mobile or query or user_id
        raise ValueError(f"对账汇总接收人“{lookup_label}”不在“{organization_label}”组织中，请检查后重试")

    resolved_user = resolved.resolved_user or (resolved.users[0] if len(resolved.users or []) == 1 else None)
    if resolved_user is None:
        count = len(resolved.users or [])
        lookup_label = mobile or query or user_id
        if count > 1:
            raise ValueError(
                f"对账汇总接收人“{lookup_label}”在“{organization_label}”组织中匹配到 {count} 个用户，请选择明确候选人"
            )
        raise ValueError(f"对账汇总接收人“{lookup_label}”不在“{organization_label}”组织中，请检查后重试")

    return {
        "channel_config_id": channel_config_id,
        "provider": text(getattr(channel_config, "provider", "")).strip(),
        "user_id": text(getattr(resolved_user, "user_id", "")).strip(),
        "display_name": text(display_name, getattr(resolved_user, "display_name", ""), query).strip(),
        "department": " / ".join(
            text(item).strip()
            for item in safe_list(getattr(resolved_user, "departments", []))
            if text(item).strip()
        ),
        "mobile_last4": "".join(ch for ch in text(getattr(resolved_user, "mobile", ""), mobile) if ch.isdigit())[-4:],
        "organization": text(getattr(resolved_user, "organization", ""), organization_label).strip(),
        "resolved_by": "manual_user_id" if user_id else "mobile" if mobile else "keyword",
    }


async def _normalize_summary_recipient(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    channel_config_id = text(payload.get("channel_config_id")).strip()
    raw_recipient = _safe_dict(payload.pop("summary_recipient", None))
    plan_meta = _safe_dict(payload.get("plan_meta_json"))

    if not channel_config_id:
        if "summary_recipient" in plan_meta:
            next_meta = dict(plan_meta)
            next_meta.pop("summary_recipient", None)
            payload["plan_meta_json"] = next_meta
        return payload

    user = _get_user_from_token(auth_token)
    if not user:
        raise HTTPException(status_code=401, detail="token 无效或已过期，请重新登录")
    company_id = text(user.get("company_id")).strip()
    if not company_id:
        raise HTTPException(status_code=400, detail="当前用户未绑定公司")

    channel_config = load_company_channel_config_by_id(channel_id=channel_config_id)
    if channel_config is None or text(getattr(channel_config, "company_id", "")).strip() != company_id:
        raise HTTPException(status_code=400, detail="所选协作通道不存在或不可用")

    if not raw_recipient:
        existing = _safe_dict(plan_meta.get("summary_recipient"))
        existing_channel_id = text(existing.get("channel_config_id")).strip()
        if existing and existing_channel_id == channel_config_id:
            return payload
        raise HTTPException(status_code=400, detail="请选择对账汇总接收人，确保每次对账结果能通知到配置人")

    adapter = get_notification_adapter(
        provider=text(getattr(channel_config, "provider", "")).strip(),
        channel_config=channel_config,
    )
    organization_label = text(
        getattr(channel_config, "name", ""),
        getattr(channel_config, "channel_code", ""),
        "当前协作通道",
    )
    try:
        normalized_recipient = _resolve_summary_recipient_payload(
            raw_recipient,
            adapter=adapter,
            organization_label=organization_label,
            channel_config=channel_config,
            channel_config_id=channel_config_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    payload["plan_meta_json"] = {
        **plan_meta,
        "summary_recipient": normalized_recipient,
    }
    return payload


async def _normalize_run_plan_payload_date_fields(
    auth_token: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    scheme_code = text(payload.get("scheme_code"))
    input_bindings = [dict(item) for item in safe_list(payload.get("input_bindings_json")) if isinstance(item, dict)]
    if not scheme_code or not input_bindings:
        return payload

    scheme_result = await execution_scheme_get(auth_token, scheme_code=scheme_code)
    if not scheme_result.get("success"):
        return payload
    scheme = _safe_dict(scheme_result.get("scheme"))
    scheme_meta_json = _safe_dict(scheme.get("scheme_meta_json"))
    if not scheme_meta_json:
        return payload

    normalized_bindings: list[dict[str, Any]] = []
    for raw_binding in input_bindings:
        binding = dict(raw_binding)
        side = infer_binding_side(binding)
        query = _safe_dict(binding.get("query"))
        if not query:
            query = _safe_dict(_safe_dict(binding.get("filter_config")).get("query"))
        mapping_config = _safe_dict(binding.get("mapping_config"))
        read_mode = text(
            binding.get("input_plan_read_mode"),
            mapping_config.get("input_plan_read_mode"),
            "base",
        ).lower() or "base"
        apply_biz_date_filter = (
            binding.get("input_plan_apply_biz_date_filter")
            if "input_plan_apply_biz_date_filter" in binding
            else mapping_config.get("input_plan_apply_biz_date_filter", True)
        )
        requires_date_field = read_mode == "base" and apply_biz_date_filter is not False
        if side and requires_date_field and not text(query.get("date_field"), query.get("biz_date_field")):
            try:
                query = normalize_binding_query_date_field(
                    scheme_meta=scheme_meta_json,
                    binding=binding,
                    query=query,
                    side=side,
                    strict=True,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        binding["query"] = query
        normalized_bindings.append(binding)

    missing_base_inputs = _find_input_plan_base_bindings_missing_date_field(
        scheme_meta_json=scheme_meta_json,
        input_bindings=normalized_bindings,
    )
    if missing_base_inputs:
        labels = "、".join(missing_base_inputs[:5])
        raise HTTPException(status_code=400, detail=f"请为基础数据集选择对账日期字段：{labels}")

    payload["input_bindings_json"] = normalized_bindings
    plan_meta_json = _safe_dict(payload.get("plan_meta_json"))
    if plan_meta_json:
        plan_meta_json["input_bindings"] = normalized_bindings
        payload["plan_meta_json"] = plan_meta_json
    return payload


def _extract_source_bindings_from_scheme_meta(
    *,
    scheme_meta_json: dict[str, Any],
    side: str,
    default_priority_start: int,
) -> list[dict[str, Any]]:
    source_items = extract_source_items_from_scheme_meta(
        scheme_meta=scheme_meta_json,
        side=side,
    )
    if not source_items:
        return []

    bindings: list[dict[str, Any]] = []
    priority = default_priority_start
    for idx, raw in enumerate(source_items, start=1):
        item = _safe_dict(raw)
        source_id = str(item.get("source_id") or item.get("data_source_id") or "").strip()
        resource_key = str(item.get("resource_key") or item.get("dataset_code") or item.get("name") or "").strip()
        if not source_id or not resource_key:
            continue
        dataset_code = str(item.get("dataset_code") or "").strip()
        table_name = str(item.get("table_name") or resource_key).strip()
        binding_name = (
            str(item.get("business_name") or item.get("name") or dataset_code or table_name).strip() or table_name
        )
        query = _safe_dict(item.get("query"))
        query = normalize_binding_query_date_field(
            scheme_meta=scheme_meta_json,
            binding={
                "side": side,
                "data_source_id": source_id,
                "resource_key": resource_key,
                "table_name": table_name,
                "dataset_code": dataset_code,
                "query": query,
            },
            query=query,
            side=side,
        )

        bindings.append(
            {
                "role_code": f"{side}_{idx}",
                "data_source_id": source_id,
                "resource_key": resource_key,
                "binding_name": binding_name,
                "is_required": bool(item.get("required", True)),
                "priority": priority,
                "filter_config": {"query": query},
                "mapping_config": {
                    "side": side,
                    "dataset_code": dataset_code or resource_key,
                    "table_name": table_name,
                    "dataset_source_type": str(item.get("dataset_source_type") or "collection_records").strip() or "collection_records",
                },
            }
        )
        priority += 1
    return bindings


def _normalize_explicit_scheme_binding(raw: Any, *, index: int) -> dict[str, Any] | None:
    item = _safe_dict(raw)
    source_id = str(item.get("data_source_id") or item.get("source_id") or "").strip()
    resource_key = str(item.get("resource_key") or item.get("dataset_code") or item.get("table_name") or "").strip()
    if not source_id or not resource_key:
        return None

    query = _safe_dict(item.get("query"))
    filter_config = _safe_dict(item.get("filter_config"))
    if query:
        filter_config = {**filter_config, "query": query}
    mapping_config = _safe_dict(item.get("mapping_config"))
    for key in ("table_name", "dataset_code", "dataset_source_type", "side"):
        value = str(item.get(key) or "").strip()
        if value:
            mapping_config[key] = value

    role_code = str(item.get("role_code") or item.get("role") or f"source_{index}").strip()
    if not role_code:
        role_code = f"source_{index}"
    try:
        priority = int(item.get("priority") or index)
    except (TypeError, ValueError):
        priority = index
    return {
        "role_code": role_code,
        "data_source_id": source_id,
        "resource_key": resource_key,
        "binding_name": str(item.get("binding_name") or item.get("name") or resource_key).strip() or resource_key,
        "is_required": bool(item.get("is_required", item.get("required", True))),
        "priority": priority,
        "filter_config": filter_config,
        "mapping_config": mapping_config,
    }


def _extract_scheme_dataset_bindings(
    payload: dict[str, Any],
    *,
    allow_empty_explicit: bool,
) -> tuple[list[dict[str, Any]], bool]:
    scheme_meta_json = _safe_dict(payload.get("scheme_meta_json"))
    explicit = payload.get("dataset_bindings_json")
    if isinstance(explicit, list) and (allow_empty_explicit or len(explicit) > 0):
        normalized = [
            binding
            for idx, item in enumerate(explicit, start=1)
            for binding in [_normalize_explicit_scheme_binding(item, index=idx)]
            if binding is not None
        ]
        return normalized, True

    dataset_bindings = _safe_dict(scheme_meta_json.get("dataset_bindings"))
    has_dataset_binding_groups = isinstance(dataset_bindings.get("left"), list) or isinstance(
        dataset_bindings.get("right"),
        list,
    )
    has_side_sources = isinstance(scheme_meta_json.get("left_sources"), list) or isinstance(
        scheme_meta_json.get("right_sources"),
        list,
    )
    if not has_dataset_binding_groups and not has_side_sources:
        return [], False

    left_bindings = _extract_source_bindings_from_scheme_meta(
        scheme_meta_json=scheme_meta_json,
        side="left",
        default_priority_start=10,
    )
    right_bindings = _extract_source_bindings_from_scheme_meta(
        scheme_meta_json=scheme_meta_json,
        side="right",
        default_priority_start=100,
    )
    return left_bindings + right_bindings, True


@router.get("/schemes")
async def list_execution_schemes(
    include_disabled: bool = Query(True),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_scheme_list(
        auth_token,
        include_disabled=include_disabled,
        limit=limit,
        offset=offset,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "查询对账方案失败"))
    return result


@router.get("/schemes/manifest")
async def list_reconciliation_scheme_manifest(
    authorization: Optional[str] = Header(None),
) -> dict[str, Any]:
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await list_scheme_manifest(auth_token=auth_token)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "读取对账方案失败"))
    return result


@router.post("/schemes/{scheme_code}/readiness")
async def check_reconciliation_scheme_readiness(
    scheme_code: str,
    body: SchemeReadinessRequest,
    authorization: Optional[str] = Header(None),
) -> dict[str, Any]:
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    try:
        result = await check_scheme_readiness(
            auth_token=auth_token,
            scheme_code=scheme_code,
            date_range=body.date_range.model_dump(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "检查对账数据完整性失败"))
    return result


@router.post("/schemes/{scheme_code}/run")
async def execute_reconciliation_scheme_range(
    scheme_code: str,
    body: SchemeRunRequest,
    authorization: Optional[str] = Header(None),
) -> dict[str, Any]:
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    try:
        result = await execute_scheme_range(
            auth_token=auth_token,
            scheme_code=scheme_code,
            date_range=body.date_range.model_dump(),
            trigger_mode=str(body.trigger_mode or "enterprise_ai"),
            run_context=body.run_context,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    status = str(result.get("status") or "")
    if not result.get("success") and status == "config_error":
        raise HTTPException(status_code=400, detail=result)
    if not result.get("success") and status == "infrastructure_error":
        raise HTTPException(status_code=503, detail=result)
    return result


@router.get("/schemes/{scheme_id}")
async def get_execution_scheme(
    scheme_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_scheme_get(auth_token, scheme_id=scheme_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "对账方案不存在"))
    return result


@router.post("/schemes")
async def create_execution_scheme_api(
    body: ExecutionSchemeCreateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")

    payload = body.model_dump()
    scheme_meta_json = _safe_dict(payload.get("scheme_meta_json"))
    proc_rule_code = str(payload.get("proc_rule_code") or "").strip()
    recon_rule_code = str(payload.get("recon_rule_code") or "").strip()
    proc_rule_json = _safe_dict(scheme_meta_json.get("proc_rule_json"))
    recon_rule_json = _safe_dict(scheme_meta_json.get("recon_rule_json"))
    proc_trial_status = str(scheme_meta_json.get("proc_trial_status") or "").strip().lower()
    recon_trial_status = str(scheme_meta_json.get("recon_trial_status") or "").strip().lower()
    scheme_name = str(payload.get("scheme_name") or "未命名方案").strip() or "未命名方案"

    if proc_rule_json and proc_trial_status != "passed":
        raise HTTPException(status_code=400, detail="请先完成数据整理试跑验证，再保存方案")
    if recon_rule_json and recon_trial_status not in {"passed", "structure_checked"}:
        raise HTTPException(status_code=400, detail="请先完成数据对账试跑验证，再保存方案")

    if proc_rule_json and not proc_rule_code:
        proc_saved = await ensure_scheme_rule_saved(
            auth_token,
            scheme_name=scheme_name,
            rule_type="proc",
            rule_json=proc_rule_json,
            remark="API 创建方案自动生成整理规则",
            supported_entry_modes=['dataset'],
        )
        proc_rule_code = str(proc_saved.get("rule_code") or proc_rule_code).strip()

    if recon_rule_json and not recon_rule_code:
        recon_saved = await ensure_scheme_rule_saved(
            auth_token,
            scheme_name=scheme_name,
            rule_type="recon",
            rule_json=recon_rule_json,
            remark="API 创建方案自动生成对账逻辑",
            supported_entry_modes=['dataset'],
        )
        recon_rule_code = str(recon_saved.get("rule_code") or recon_rule_code).strip()

    if not recon_rule_code and not recon_rule_json:
        raise HTTPException(status_code=400, detail="缺少可执行的对账规则，无法保存方案")

    if proc_rule_json:
        scheme_meta_json["proc_rule_json"] = proc_rule_json
    if recon_rule_json:
        scheme_meta_json["recon_rule_json"] = recon_rule_json
    scheme_meta_json["proc_rule_storage"] = "rule_detail" if proc_rule_code else "embedded"
    scheme_meta_json["recon_rule_storage"] = "rule_detail" if recon_rule_code else "embedded"
    scheme_meta_json["proc_rule_code"] = proc_rule_code
    scheme_meta_json["recon_rule_code"] = recon_rule_code
    payload["proc_rule_code"] = proc_rule_code
    payload["recon_rule_code"] = recon_rule_code
    payload["scheme_meta_json"] = scheme_meta_json
    dataset_bindings_json, bindings_provided = _extract_scheme_dataset_bindings(
        payload,
        allow_empty_explicit=False,
    )
    if bindings_provided:
        payload["dataset_bindings_json"] = dataset_bindings_json

    result = await execution_scheme_create(auth_token, payload)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "创建对账方案失败"))
    return result


@router.patch("/schemes/{scheme_id}")
async def update_execution_scheme_api(
    scheme_id: str,
    body: ExecutionSchemeUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    payload = body.model_dump(exclude_none=True)
    dataset_bindings_json, bindings_provided = _extract_scheme_dataset_bindings(
        payload,
        allow_empty_explicit=True,
    )
    if bindings_provided:
        payload["dataset_bindings_json"] = dataset_bindings_json
    result = await execution_scheme_update(auth_token, scheme_id, payload)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新对账方案失败"))
    return result


@router.delete("/schemes/{scheme_id}")
async def delete_execution_scheme_api(
    scheme_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_scheme_delete(auth_token, scheme_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "停用对账方案失败"))
    return result


@router.get("/tasks")
async def list_execution_tasks(
    scheme_code: str = Query(""),
    include_disabled: bool = Query(True),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_plan_list(
        auth_token,
        scheme_code=scheme_code,
        include_disabled=include_disabled,
        limit=limit,
        offset=offset,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "查询对账任务失败"))
    return {
        **result,
        "tasks": result.get("run_plans") or [],
    }


@router.get("/tasks/{plan_id}")
async def get_execution_task(
    plan_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_plan_get(auth_token, plan_id=plan_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "对账任务不存在"))
    return {
        **result,
        "task": result.get("run_plan") or {},
    }


@router.post("/owner-candidates/search")
async def search_owner_candidates(
    body: OwnerCandidateSearchRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")

    query = text(body.query).strip()
    mobile = text(body.mobile).strip()
    if not (query or mobile):
        raise HTTPException(status_code=400, detail="请输入责任人姓名或手机号")

    adapter, organization_label = _load_owner_search_adapter(
        auth_token,
        channel_config_id=text(body.channel_config_id).strip(),
    )
    resolved = adapter.resolve_user(mobile=mobile) if mobile else adapter.resolve_user(keyword=query)
    if not resolved.success:
        return {
            "success": True,
            "organization": organization_label,
            "candidates": [],
            "message": resolved.message or f"未找到匹配的责任人: {mobile or query}",
        }

    candidates = [
        _format_owner_candidate(user, fallback_name=query or mobile)
        for user in (resolved.users or [])
        if text(getattr(user, "user_id", "")).strip()
    ]
    return {
        "success": True,
        "organization": organization_label,
        "candidates": candidates,
        "message": "ok" if candidates else f"未找到匹配的责任人: {mobile or query}",
    }


@router.post("/tasks")
async def create_execution_task_api(
    body: ExecutionTaskCreateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    payload = await _normalize_run_plan_payload_date_fields(auth_token, body.model_dump())
    payload = await _normalize_summary_recipient(auth_token, payload)
    payload = await _normalize_owner_mapping_identifiers(auth_token, payload)
    result = await execution_run_plan_create(auth_token, payload)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "创建对账任务失败"))
    return {
        **result,
        "task": result.get("run_plan") or {},
    }


@router.patch("/tasks/{plan_id}")
async def update_execution_task_api(
    plan_id: str,
    body: ExecutionTaskUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    payload = await _normalize_run_plan_payload_date_fields(auth_token, body.model_dump(exclude_none=True))
    payload = await _normalize_summary_recipient(auth_token, payload)
    payload = await _normalize_owner_mapping_identifiers(auth_token, payload)
    result = await execution_run_plan_update(auth_token, plan_id, payload)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新对账任务失败"))
    return {
        **result,
        "task": result.get("run_plan") or {},
    }


@router.delete("/tasks/{plan_id}")
async def delete_execution_task_api(
    plan_id: str,
    plan_code: str = Query(""),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_plan_delete(auth_token, plan_id, plan_code=plan_code or None)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "删除对账任务失败"))
    return result


@router.get("/runs")
async def list_execution_runs(
    scheme_code: str = Query(""),
    plan_code: str = Query(""),
    keyword: str = Query(""),
    started_at_from: str = Query(""),
    started_at_to: str = Query(""),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_list(
        auth_token,
        scheme_code=scheme_code,
        plan_code=plan_code,
        keyword=keyword,
        started_at_from=started_at_from,
        started_at_to=started_at_to,
        limit=limit,
        offset=offset,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "查询运行记录失败"))
    return result


@router.get("/runs/{run_id}")
async def get_execution_run_api(
    run_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_get(auth_token, run_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "运行记录不存在"))
    return result


@router.delete("/runs/{run_id}")
async def delete_execution_run_api(
    run_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_delete(auth_token, run_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "删除运行记录失败"))
    return result


@router.post("/runs/rerun")
async def rerun_execution_run_api(
    body: ExecutionRunRerunRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")

    user = _get_user_from_token(auth_token)
    if not user or not user.get("company_id"):
        raise HTTPException(status_code=401, detail="token 无效或已过期")

    prepare_result = await prepare_execution_run_rerun(
        auth_token=auth_token,
        original_run_id=body.original_run_id,
        exception_id=body.exception_id,
        reason=body.reason,
    )
    if not prepare_result.get("success"):
        status = str(prepare_result.get("status") or "todo")
        raise HTTPException(
            status_code=400 if status not in {"not_found"} else 404,
            detail={
                "status": status,
                "message": prepare_result.get("error") or "重试暂不可用",
                "todo": prepare_result.get("todo") or "",
            },
        )

    target_run_id = str(
        _safe_dict(prepare_result.get("run_context")).get("target_run_id")
        or prepare_result.get("source_run_id")
        or body.original_run_id
        or ""
    ).strip()
    active_result = await recon_queue_find_active(
        company_id=str(user["company_id"]),
        trigger_mode="rerun",
        target_run_id=target_run_id,
    )
    if active_result.get("success") is False:
        raise HTTPException(
            status_code=500,
            detail=active_result.get("error", "查询重试队列状态失败"),
        )
    if active_result.get("job") or active_result.get("found"):
        raise HTTPException(
            status_code=409,
            detail={"status": "conflict", "message": "该运行记录正在重试,请稍后"},
        )

    trigger_user = _build_trigger_user_context(user)
    run_context = _merge_trigger_user_context(
        dict(prepare_result.get("run_context") or {}),
        user,
    )
    run_context = append_execution_run_retry_history(
        run_context,
        source_run=_safe_dict(prepare_result.get("source_run")),
        reason=body.reason,
        trigger_user=trigger_user,
    )

    update_result = await execution_run_update(
        auth_token,
        target_run_id,
        {
            "execution_status": "running",
            "failed_stage": "",
            "failed_reason": "",
            "run_context_json": run_context,
            "started_at_now": True,
            "restart_started_at_now": True,
            "reset_finished_at": True,
        },
    )
    if not update_result.get("success"):
        raise HTTPException(status_code=500, detail=update_result.get("error", "更新运行记录失败"))

    result = await recon_queue_enqueue(
        company_id=str(user["company_id"]),
        run_plan_code=str(prepare_result.get("run_plan_code") or ""),
        biz_date=str(prepare_result.get("biz_date") or ""),
        trigger_mode="rerun",
        run_context=run_context,
    )
    if not result.get("success"):
        source_run = _safe_dict(prepare_result.get("source_run"))
        restore_payload = {
            "execution_status": "failed",
            "failed_stage": str(source_run.get("failed_stage") or "rerun_enqueue"),
            "failed_reason": str(source_run.get("failed_reason") or result.get("error") or "入队失败"),
            "run_context_json": run_context,
            "finished_at_now": True,
        }
        restore_result = await execution_run_update(auth_token, target_run_id, restore_payload)
        detail = {
            "message": result.get("error") or "入队失败",
            "restore_error": restore_result.get("error") if not restore_result.get("success") else "",
        }
        raise HTTPException(status_code=500, detail=detail)

    return {
        "queued": True,
        "status": "queued",
        "job_id": str((result.get("job") or {}).get("id") or ""),
        "source_run_id": prepare_result.get("source_run_id") or body.original_run_id,
        "target_run_id": target_run_id,
        "exception_id": prepare_result.get("exception_id") or body.exception_id,
        "run_plan_code": prepare_result.get("run_plan_code") or "",
        "biz_date": prepare_result.get("biz_date") or "",
        "message": "重试已进入执行队列，请稍后查询运行结果",
    }


def _resolve_run_biz_date(run: dict[str, Any]) -> str:
    """统一解析 run 业务日期: run_context_json.biz_date 优先，回退 source_snapshot_json.biz_date；没有返回 ""。"""
    for container in ("run_context_json", "source_snapshot_json"):
        value = str(((run.get(container) or {}).get("biz_date")) or "").strip()
        if value:
            return value
    return ""


@router.post("/runs/{run_id}/diff-digestion")
async def digest_run_diffs_api(
    run_id: str,
    authorization: Optional[str] = Header(None),
):
    # 1) 鉴权
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")

    user = _get_user_from_token(auth_token)
    if not user or not user.get("company_id"):
        raise HTTPException(status_code=401, detail="token 无效或已过期")

    company_id = str(user["company_id"])

    # 2) 取 run（复用 execution_run_get）
    run_result = await execution_run_get(auth_token, run_id)
    if not run_result.get("success"):
        raise HTTPException(status_code=404, detail=run_result.get("error", "运行记录不存在"))
    run = run_result.get("run") or {}

    # 3) 解析业务日期
    biz_date = _resolve_run_biz_date(run)
    if not biz_date:
        raise HTTPException(
            status_code=400,
            detail={
                "status": "no_biz_date",
                "message": "该运行记录缺少业务日期，无法差异消化",
            },
        )

    # 4) 重复入队守卫
    find_result = await recon_queue_find_active(
        company_id=company_id,
        trigger_mode="resolve",
        target_run_id=run_id,
    )
    if find_result.get("found"):
        raise HTTPException(
            status_code=409,
            detail={
                "status": "already_running",
                "message": "该运行记录的差异消化正在进行，请稍后",
            },
        )

    # 5) 入队
    run_plan_code = str(run.get("plan_code") or "")
    result = await recon_queue_enqueue(
        company_id=company_id,
        run_plan_code=run_plan_code,
        biz_date=biz_date,
        trigger_mode="resolve",
        run_context=_merge_trigger_user_context({"target_run_id": run_id}, user),
    )
    if not result.get("success"):
        raise HTTPException(status_code=500, detail=result.get("error", "入队失败"))

    # 6) 返回
    return {
        "queued": True,
        "status": "queued",
        "job_id": str((result.get("job") or {}).get("id") or ""),
        "run_id": run_id,
        "biz_date": biz_date,
    }


@router.get("/runs/{run_id}/exceptions")
async def list_execution_run_exceptions_api(
    run_id: str,
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    include_closed: bool = Query(False),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_exceptions(
        auth_token,
        run_id,
        limit=limit,
        offset=offset,
        include_closed=include_closed,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "查询异常处理失败"))
    return result


@router.get("/public/runs/{run_id}/exceptions")
async def public_execution_run_exceptions_api(
    run_id: str,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    owner: str = Query("", alias="owner"),
    include_closed: bool = Query(False),
):
    result = await execution_run_public_exception_bundle(
        run_id,
        owner_identifier=owner,
        limit=limit,
        offset=offset,
        include_closed=include_closed,
    )
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "执行记录不存在"))
    return result


@router.get("/public/digests/{token}/{view}")
async def public_recon_digest_bundle_api(
    token: str,
    view: str,
    line_limit: int = Query(500, ge=1, le=1000),
):
    result = await recon_digest_public_bundle(token, view, line_limit=line_limit)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "公开对账摘要不存在"))
    return result


@router.get("/public/digests/{token}/{view}/export")
async def public_recon_digest_export_api(
    token: str,
    view: str,
    recon_type: str = Query(""),
):
    result = await recon_digest_public_export(token, view, recon_type=recon_type)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "导出对账摘要失败"))
    return result


@router.post("/digest-subscriptions")
async def upsert_recon_digest_subscription_api(
    body: DigestSubscriptionUpsertRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_digest_subscription_upsert(auth_token, body.model_dump())
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "保存日报订阅失败"))
    return result


@router.get("/digest-subscriptions")
async def list_recon_digest_subscriptions_api(
    period: str = Query("daily"),
    view: str = Query(""),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_digest_subscription_list(auth_token, period=period, view=view)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "查询日报订阅失败"))
    return result


@router.post("/digests/finalize-daily")
async def finalize_recon_digest_daily_api(
    body: DigestFinalizeRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    user = _get_user_from_token(auth_token)
    if not user:
        raise HTTPException(status_code=401, detail="token 无效或已过期")
    result = await finalize_and_deliver_daily_digest(
        auth_token=auth_token,
        company_id=str(body.company_id or user.get("company_id") or ""),
        biz_date=body.biz_date,
        view=body.view,
        dry_run=body.dry_run,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "生成日报失败"))
    return result


@router.get("/run-exceptions/{exception_id}")
async def get_execution_run_exception_api(
    exception_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_exception_get(auth_token, exception_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "异常处理项不存在"))
    return result


@router.patch("/run-exceptions/{exception_id}")
async def update_execution_run_exception_api(
    exception_id: str,
    body: ExceptionUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execution_run_exception_update(
        auth_token,
        exception_id,
        body.model_dump(exclude_none=True),
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新异常处理失败"))
    return result


@router.post("/run-exceptions/{exception_id}/sync")
async def sync_execution_run_exception_api(
    exception_id: str,
    body: ExceptionSyncRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await sync_execution_run_exception_reminder(
        auth_token=auth_token,
        exception_id=exception_id,
        provider=body.provider,
        channel_code=body.channel_code,
        max_polls=body.max_polls,
        poll_interval_seconds=body.poll_interval_seconds,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "同步待办状态失败"))
    return result


@router.post("/runs/{run_id}/exceptions/sync-todo-batch")
async def sync_execution_run_exception_batch_api(
    run_id: str,
    body: ExceptionBatchSyncRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")

    try:
        adapter = None
        if body.channel_config_id:
            channel_config = load_company_channel_config_by_id(channel_id=body.channel_config_id)
            if channel_config is not None:
                adapter = get_notification_adapter(
                    provider=str(getattr(channel_config, "provider", "") or body.provider or ""),
                    channel_config=channel_config,
                )
        if adapter is None:
            user = _get_user_from_token(auth_token)
            adapter = get_notification_adapter(
                provider=body.provider or "",
                company_id=str((user or {}).get("company_id") or ""),
                channel_code=body.channel_code or None,
            )
        sync_result = adapter.sync_todo_status(
            todo_id=body.todo_id,
            max_polls=max(1, body.max_polls),
            poll_interval_seconds=max(0.5, body.poll_interval_seconds),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "同步待办状态失败") from exc

    if not sync_result.success:
        raise HTTPException(status_code=400, detail=sync_result.message or "同步待办状态失败")

    status = sync_result.status.value
    patch: dict[str, Any] = {
        "owner_identifier": body.owner_identifier,
        "feedback_json": {
            "batch_todo_id": body.todo_id,
            "todo_status": status,
            "todo_synced_at": datetime.now().isoformat(),
        },
        "latest_feedback": f"批次待办状态已同步为 {status}",
    }
    if status == "completed":
        patch.update(
            {
                "processing_status": "owner_done",
                "fix_status": "ready_for_verify",
                "reminder_status": "completed",
            }
        )
    elif status == "cancelled":
        patch["reminder_status"] = "cancelled"
    elif status == "failed":
        patch["reminder_status"] = "sync_failed"

    update_result = await execution_run_exception_bulk_update_by_owner(auth_token, run_id, patch)
    if not update_result.get("success"):
        raise HTTPException(status_code=400, detail=update_result.get("error", "批量更新异常状态失败"))
    return {
        "success": True,
        "sync": {
            "todo_id": body.todo_id,
            "status": status,
            "is_terminal": bool(sync_result.is_terminal),
            "polls": int(sync_result.polls),
        },
        "updated_count": int(update_result.get("updated_count") or 0),
    }


@router.post("/exceptions/sync-pending-todos")
async def sync_pending_todo_exceptions_api(
    body: PendingTodoSyncRequest,
    authorization: Optional[str] = Header(None),
):
    """供 finance-cron 周期调用：批量同步仍待处理、已建钉钉待办的异常状态。

    钉钉待办完成不会回调本系统，由调度器周期触发本接口拉取并回写 owner_done。
    鉴权交由下游 MCP 调度器工具（_require_scheduler_user）执行。
    """
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token")
    result = await sync_pending_todo_exceptions(
        auth_token=auth_token,
        limit=body.limit,
        max_age_days=body.max_age_days,
        max_polls=body.max_polls,
        poll_interval_seconds=body.poll_interval_seconds,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "同步待办状态失败"))
    return result


@router.post("/run-exceptions/{exception_id}/remind")
async def remind_execution_run_exception_api(
    exception_id: str,
    body: ExceptionRemindRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await send_execution_run_exception_reminder(
        auth_token=auth_token,
        exception_id=exception_id,
        provider=body.provider,
        channel_code=body.channel_code,
        due_time=body.due_time,
        title=body.title,
        content=body.content,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "催办发送失败"))
    return result


@router.get("/auto-tasks")
async def list_auto_tasks(
    include_disabled: bool = Query(True),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_task_list(
        auth_token,
        include_disabled=include_disabled,
        limit=limit,
        offset=offset,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "查询自动任务失败"))
    return result


@router.get("/auto-tasks/{auto_task_id}")
async def get_auto_task(
    auto_task_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_task_get(auth_token, auto_task_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "自动任务不存在"))
    return result


@router.post("/auto-tasks")
async def create_auto_task(
    body: AutoTaskCreateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    payload = await _normalize_owner_mapping_identifiers(auth_token, body.model_dump())
    result = await recon_auto_task_create(auth_token, payload)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "创建自动任务失败"))
    return result


@router.patch("/auto-tasks/{auto_task_id}")
async def update_auto_task(
    auto_task_id: str,
    body: AutoTaskUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    payload = await _normalize_owner_mapping_identifiers(auth_token, body.model_dump(exclude_none=True))
    result = await recon_auto_task_update(auth_token, auto_task_id, payload)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新自动任务失败"))
    return result


@router.delete("/auto-tasks/{auto_task_id}")
async def delete_auto_task(
    auto_task_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_task_delete(auth_token, auto_task_id)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "删除自动任务失败"))
    return result


@router.post("/auto-tasks/{auto_task_id}/run")
async def execute_auto_task(
    auto_task_id: str,
    body: AutoTaskExecuteRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await execute_auto_task_run(
        auth_token=auth_token,
        auto_task_id=auto_task_id,
        biz_date=body.biz_date,
        trigger_mode=body.trigger_mode,
        run_context=body.run_context,
        input_bindings=body.input_bindings or None,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "执行自动对账失败"))
    return result


@router.post("/run-plans/{run_plan_code}/run")
async def execute_run_plan(
    run_plan_code: str,
    body: RunPlanExecuteRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    user = _get_user_from_token(auth_token)
    if not user or not user.get("company_id"):
        raise HTTPException(status_code=401, detail="token 无效或已过期")
    result = await recon_queue_enqueue(
        company_id=str(user["company_id"]),
        run_plan_code=run_plan_code,
        biz_date=str(body.biz_date or ""),
        trigger_mode=str(body.trigger_mode or "schedule"),
        run_context=_merge_trigger_user_context(body.run_context, user),
    )
    if not result.get("success"):
        raise HTTPException(status_code=500, detail=result.get("error", "入队失败"))
    return {"queued": True, "run_plan_code": run_plan_code, "job_id": str((result.get("job") or {}).get("id") or ""), "message": "对账任务已进入执行队列，请稍后查询运行结果"}


async def _run_diff_digestion_sweep_background(company_id: str, since_date: str) -> None:
    """后台执行回填消化扫描;响应已返回,只能记日志不能抛错。"""
    try:
        result = await sweep_diff_digestion(company_id=company_id, since_date=since_date)
        if result.get("success"):
            logger.info(
                "[diff_digestion_sweep] 后台完成 company=%s since=%s scanned=%s enqueued=%s skipped=%s",
                company_id, since_date, result.get("scanned"), result.get("enqueued"), result.get("skipped"),
            )
        else:
            logger.warning(
                "[diff_digestion_sweep] 后台失败 company=%s since=%s error=%s",
                company_id, since_date, result.get("error"),
            )
    except Exception:  # noqa: BLE001
        logger.exception("[diff_digestion_sweep] 后台异常 company=%s since=%s", company_id, since_date)


@router.post("/diff-digestion-sweep")
async def diff_digestion_sweep(
    body: DiffDigestionSweepRequest,
    background_tasks: BackgroundTasks,
    authorization: Optional[str] = Header(None),
):
    """回填消化扫描:对 since_date 起仍有 open 差异的历史 run 逐个入队 resolve 重判。

    供 finance-cron 凌晨定时调用,按 token 的 company 限定范围。扫描可能耗时数十分钟
    (逐 run 去重+入队),放后台跑、立即返回,避免调用方 HTTP 超时误报失败。
    """
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    user = _get_user_from_token(auth_token)
    if not user or not user.get("company_id"):
        raise HTTPException(status_code=401, detail="token 无效或已过期")
    since_date = str(body.since_date or "").strip()
    if not since_date:
        raise HTTPException(status_code=400, detail="since_date 不能为空")
    company_id = str(user["company_id"])
    background_tasks.add_task(_run_diff_digestion_sweep_background, company_id, since_date)
    return {
        "started": True,
        "company_id": company_id,
        "since_date": since_date,
        "message": "回填消化扫描已在后台启动",
    }


@router.post("/auto-runs")
async def create_auto_run(
    body: AutoRunCreateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_run_create(auth_token, body.model_dump())
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "创建运行批次失败"))
    return result


@router.patch("/auto-runs/{auto_run_id}")
async def update_auto_run(
    auto_run_id: str,
    body: AutoRunUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_run_update(auth_token, auto_run_id, body.model_dump(exclude_none=True))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新运行批次失败"))
    return result


@router.get("/auto-runs")
async def list_auto_runs(
    auto_task_id: str = Query(""),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_run_list(
        auth_token,
        auto_task_id=auto_task_id,
        limit=limit,
        offset=offset,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "查询运行批次失败"))
    return result


@router.get("/auto-runs/{auto_run_id}")
async def get_auto_run(
    auto_run_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_run_get(auth_token, auto_run_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "运行批次不存在"))
    return result


@router.post("/auto-runs/{auto_run_id}/rerun")
async def rerun_auto_run(
    auto_run_id: str,
    body: AutoRunActionRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_run_rerun(auth_token, auto_run_id, reason=body.reason)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "重跑失败"))
    return result


@router.post("/auto-runs/{auto_run_id}/verify")
async def verify_auto_run(
    auto_run_id: str,
    body: AutoRunActionRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_run_verify(auth_token, auto_run_id, reason=body.reason)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "发起人工验证失败"))
    return result


@router.get("/exceptions/{exception_id}")
async def get_exception(
    exception_id: str,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_exception_get(auth_token, exception_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "异常任务不存在"))
    return result


@router.get("/auto-runs/{auto_run_id}/exceptions")
async def list_auto_run_exceptions(
    auto_run_id: str,
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_auto_run_exceptions(
        auth_token,
        auto_run_id,
        limit=limit,
        offset=offset,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "查询异常列表失败"))
    return result


@router.patch("/exceptions/{exception_id}")
async def update_exception(
    exception_id: str,
    body: ExceptionUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await recon_exception_update(auth_token, exception_id, body.model_dump(exclude_none=True))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新异常状态失败"))
    return result


@router.post("/exceptions/{exception_id}/remind")
async def remind_exception(
    exception_id: str,
    body: ExceptionRemindRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await send_exception_reminder(
        auth_token=auth_token,
        exception_id=exception_id,
        provider=body.provider,
        channel_code=body.channel_code,
        due_time=body.due_time,
        title=body.title,
        content=body.content,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "发送催办失败"))
    return result


@router.post("/exceptions/{exception_id}/sync")
async def sync_exception(
    exception_id: str,
    body: ExceptionSyncRequest,
    authorization: Optional[str] = Header(None),
):
    auth_token = _extract_auth_token(authorization)
    if not auth_token:
        raise HTTPException(status_code=401, detail="未提供认证 token，请先登录")
    result = await sync_exception_reminder(
        auth_token=auth_token,
        exception_id=exception_id,
        provider=body.provider,
        channel_code=body.channel_code,
        max_polls=body.max_polls,
        poll_interval_seconds=body.poll_interval_seconds,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "同步待办状态失败"))
    return result
