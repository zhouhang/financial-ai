from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import logging
from typing import Any

from graphs.recon.auto_scheme_run import run_auto_scheme_run_graph
from tools.mcp_client import call_mcp_tool, data_source_list_collection_records


logger = logging.getLogger(__name__)
DateRange = dict[str, str]
MAX_READINESS_DAYS = 366


@dataclass
class BindingLookupResult:
    bindings: list[dict[str, Any]]
    error: str = ""


class CollectionAvailabilityLookupError(RuntimeError):
    """Raised when read-only collection availability probing fails."""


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


async def execution_dataset_binding_list(
    *,
    auth_token: str,
    binding_scope: str,
    binding_code: str,
) -> dict[str, Any]:
    return await call_mcp_tool(
        "execution_dataset_binding_list",
        {
            "auth_token": auth_token,
            "binding_scope": binding_scope,
            "binding_code": binding_code,
            "status": "active",
        },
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


def _business_safe_failure_reason(reason: Any) -> str:
    text = str(reason or "").strip()
    if not text:
        return ""
    replacements = {
        "run_plan": "执行配置",
        "run plan": "执行配置",
        "collection": "数据准备",
        "queue": "任务调度",
        "internal": "系统处理",
        "暂无采集记录，请先采集数据": "暂无可用数据",
        "暂无采集记录": "暂无可用数据",
        "请先采集数据": "请先补齐数据",
        "数据采集": "数据准备",
        "自动采集": "数据准备",
        "采集数据": "补齐数据",
        "采集记录": "数据记录",
        "采集": "准备",
    }
    sanitized = text
    for raw, replacement in replacements.items():
        sanitized = sanitized.replace(raw, replacement)
        sanitized = sanitized.replace(raw.upper(), replacement)
    sanitized = sanitized.replace("或等待数据准备成功后重试", "请补齐数据后重试")
    return sanitized


def _readiness_failure_status(readiness: dict[str, Any]) -> str:
    explicit_status = str(readiness.get("status") or "").strip()
    if explicit_status in {"config_error", "infrastructure_error"}:
        return explicit_status
    error = str(readiness.get("error") or "").strip().lower()
    config_markers = (
        "scheme not found",
        "no such scheme",
        "方案不存在",
        "对账方案不存在",
        "未找到方案",
        "未配置",
        "no bindings",
        "binding config",
        "数据集绑定配置",
    )
    if any(marker in error for marker in config_markers):
        return "config_error"
    return "infrastructure_error"


def _execution_run_record(ctx: dict[str, Any]) -> dict[str, Any]:
    return _safe_dict(
        ctx.get("execution_run_record")
        or ctx.get("execution_run")
        or ctx.get("run")
    )


def _run_success(ctx: dict[str, Any]) -> bool:
    if str(ctx.get("failed_reason") or "").strip():
        return False
    for key in ("execution_status", "run_status", "status"):
        status = str(ctx.get(key) or "").strip().lower()
        if status in {"failed", "failure", "error", "data_waiting", "waiting_data"}:
            return False
        if status in {"success", "succeeded", "completed", "done"}:
            return True
    run = _execution_run_record(ctx)
    for key in ("execution_status", "run_status", "status"):
        status = str(run.get(key) or "").strip().lower()
        if status in {"failed", "failure", "error", "data_waiting", "waiting_data"}:
            return False
        if status in {"success", "succeeded", "completed", "done"}:
            return True
    return bool(run)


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
    if (end_exclusive - start).days > MAX_READINESS_DAYS:
        raise ValueError(f"对账时间范围不能超过 {MAX_READINESS_DAYS} 天")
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


def _side_binding(item: dict[str, Any], side: str) -> dict[str, Any]:
    binding = dict(item)
    if not _text(binding.get("side")) and not _text(binding.get("role_code")):
        binding["side"] = side
    return binding


def _grouped_bindings(meta: dict[str, Any], side: str) -> list[dict[str, Any]]:
    dataset_bindings = _safe_dict(meta.get("dataset_bindings"))
    raw_items = dataset_bindings.get(side)
    if not isinstance(raw_items, list):
        raw_items = meta.get(f"{side}_sources")
    return [
        _side_binding(item, side)
        for item in _safe_list(raw_items)
        if isinstance(item, dict)
    ]


def _local_scheme_bindings(scheme: dict[str, Any]) -> list[dict[str, Any]]:
    direct = [item for item in _safe_list(scheme.get("dataset_bindings")) if isinstance(item, dict)]
    if direct:
        return direct
    meta = _safe_dict(scheme.get("scheme_meta_json") or scheme.get("scheme_meta"))
    meta_dataset_bindings = meta.get("dataset_bindings")
    flat_meta = [item for item in _safe_list(meta_dataset_bindings) if isinstance(item, dict)]
    if flat_meta:
        return flat_meta
    return _grouped_bindings(meta, "left") + _grouped_bindings(meta, "right")


def _is_unknown_tool_error(error: Any) -> bool:
    text = str(error or "").lower()
    if any(marker in text for marker in ("unknown tool", "未知的工具", "no such tool")):
        return True
    if "tool not found" in text:
        return True
    return "not found" in text and "execution_dataset_binding_list" in text


async def _list_dataset_bindings_by_scope(
    *,
    auth_token: str,
    binding_scope: str,
    binding_code: str,
) -> BindingLookupResult:
    if not auth_token or not binding_scope or not binding_code:
        return BindingLookupResult([])
    result = await execution_dataset_binding_list(
        auth_token=auth_token,
        binding_scope=binding_scope,
        binding_code=binding_code,
    )
    if not bool(result.get("success")):
        error = str(result.get("error") or "读取对账方案数据绑定失败")
        if _is_unknown_tool_error(error):
            return BindingLookupResult([])
        logger.error(
            "execution_dataset_binding_list failed scope=%s code=%s error=%s",
            binding_scope,
            binding_code,
            error,
        )
        return BindingLookupResult([], error)
    bindings = [item for item in _safe_list(result.get("bindings")) if isinstance(item, dict)]
    return BindingLookupResult(bindings)


async def _scheme_bindings_for_code(*, auth_token: str, scheme_code: str) -> BindingLookupResult:
    result = await _list_dataset_bindings_by_scope(
        auth_token=auth_token,
        binding_scope="execution_scheme",
        binding_code=scheme_code,
    )
    if result.bindings or result.error:
        return result
    return await _list_dataset_bindings_by_scope(
        auth_token=auth_token,
        binding_scope="recon_scheme",
        binding_code=scheme_code,
    )


async def scheme_bindings(auth_token: str, scheme: dict[str, Any]) -> BindingLookupResult:
    local_bindings = _local_scheme_bindings(scheme)
    if local_bindings:
        return BindingLookupResult(local_bindings)
    scheme_code = _text(scheme.get("scheme_code"), scheme.get("code"))
    return await _scheme_bindings_for_code(auth_token=auth_token, scheme_code=scheme_code)


def _normalize_side_value(value: Any) -> str:
    raw = _text(value).lower().replace("-", "_")
    if raw in {"left", "source", "order", "orders"}:
        return "left"
    if raw.startswith("left_") or raw.startswith("source_left"):
        return "left"
    if raw in {"right", "target", "bill", "settlement", "fund"}:
        return "right"
    if raw.startswith("right_") or raw.startswith("target_right"):
        return "right"
    return raw


def _binding_side(binding: dict[str, Any]) -> str:
    mapping_config = _safe_dict(binding.get("mapping_config"))
    for value in (binding.get("side"), mapping_config.get("side"), binding.get("role_code")):
        side = _normalize_side_value(value)
        if side:
            return side
    return "unknown"


def _binding_display_name(binding: dict[str, Any]) -> str:
    return _text(
        binding.get("display_name"),
        binding.get("dataset_name"),
        binding.get("source_name"),
        binding.get("dataset_code"),
        binding.get("dataset_id"),
        "未命名数据集",
    )


def _binding_is_required(binding: dict[str, Any]) -> bool:
    mapping_config = _safe_dict(binding.get("mapping_config"))
    for value in (
        binding.get("is_required"),
        binding.get("required"),
        mapping_config.get("is_required"),
        mapping_config.get("required"),
    ):
        if value is False:
            return False
    return True


def _manifest_item(
    scheme: dict[str, Any],
    bindings: list[dict[str, Any]],
    *,
    binding_lookup_error: str = "",
) -> dict[str, Any]:
    meta = _safe_dict(scheme.get("scheme_meta_json") or scheme.get("scheme_meta"))
    aliases = [str(item).strip() for item in _safe_list(meta.get("aliases")) if str(item).strip()]
    sources = []
    for binding in bindings:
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
    item = {
        "scheme_code": _text(scheme.get("scheme_code")),
        "scheme_name": _text(scheme.get("scheme_name"), scheme.get("name"), scheme.get("scheme_code")),
        "aliases": aliases,
        "description": _text(meta.get("description"), scheme.get("description")),
        "sources": sources,
        "deleted": bool(scheme.get("deleted_at") or scheme.get("is_deleted")),
    }
    if binding_lookup_error:
        item["binding_lookup_error"] = binding_lookup_error
    return item


async def list_scheme_manifest(auth_token: str) -> dict[str, Any]:
    result = await execution_scheme_list(auth_token, include_disabled=True)
    if not bool(result.get("success")):
        return {"success": False, "error": str(result.get("error") or "读取对账方案失败")}
    schemes = []
    for item in _safe_list(result.get("schemes")):
        if not isinstance(item, dict):
            continue
        binding_result = await scheme_bindings(auth_token, item)
        schemes.append(
            _manifest_item(
                item,
                binding_result.bindings,
                binding_lookup_error=binding_result.error,
            )
        )
    schemes = [item for item in schemes if item["scheme_code"] and not item["deleted"]]
    return {"success": True, "schemes": schemes}


def _positive_int(value: Any) -> bool:
    try:
        return int(value or 0) > 0
    except (TypeError, ValueError):
        return False


def _has_available_records(result: dict[str, Any]) -> bool:
    if any(_positive_int(result.get(key)) for key in ("record_count", "count", "row_count")):
        return True
    return bool(_safe_list(result.get("records")) or _safe_list(result.get("rows")))


async def _list_available_dates_for_binding(
    *,
    auth_token: str,
    binding: dict[str, Any],
    date_range: DateRange,
) -> list[str]:
    source_id = _text(binding.get("data_source_id"), binding.get("source_id"))
    dataset_id = _text(binding.get("dataset_id"))
    resource_key = _text(binding.get("resource_key"))
    if not source_id or not (dataset_id or resource_key):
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
        if not bool(result.get("success")):
            error = str(result.get("error") or "读取数据采集记录失败")
            logger.error(
                "data_source_list_collection_records failed source=%s dataset_id=%s resource_key=%s biz_date=%s error=%s",
                source_id,
                dataset_id,
                resource_key,
                biz_date,
                error,
            )
            raise CollectionAvailabilityLookupError(error)
        if bool(result.get("success")) and _has_available_records(result):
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
    binding_result = await scheme_bindings(auth_token, scheme)
    if binding_result.error and not binding_result.bindings:
        return {"success": False, "error": binding_result.error}
    sides: list[dict[str, Any]] = []
    for binding in binding_result.bindings:
        dataset_id = _text(binding.get("dataset_id"))
        is_required = _binding_is_required(binding)
        try:
            available_dates = await _list_available_dates_for_binding(
                auth_token=auth_token,
                binding=binding,
                date_range=normalized_range,
            )
        except CollectionAvailabilityLookupError as exc:
            return {"success": False, "error": str(exc)}
        available_set = set(available_dates)
        missing_dates = [item for item in expected_dates if item not in available_set]
        sides.append(
            {
                "side": _binding_side(binding),
                "display_name": _binding_display_name(binding),
                "dataset_id": dataset_id,
                "is_required": is_required,
                "missing_dates": missing_dates,
                "available_dates": available_dates,
                "latest_available_date": available_dates[-1] if available_dates else "",
            }
        )
    ready = bool(sides) and all(
        not item["missing_dates"] for item in sides if item["is_required"]
    )
    return {
        "success": True,
        "ready": ready,
        "scheme_code": scheme_code,
        "scheme_name": _text(scheme.get("scheme_name"), scheme.get("name"), scheme_code),
        "date_range": normalized_range,
        "as_of_ts": datetime.now(timezone.utc).isoformat(),
        "sides": sides,
    }


async def execute_scheme_range(
    *,
    auth_token: str,
    scheme_code: str,
    date_range: dict[str, Any],
    trigger_mode: str = "enterprise_ai",
    run_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_range = normalize_date_range(date_range)
    normalized_scheme_code = str(scheme_code or "").strip()
    if not normalized_scheme_code:
        raise ValueError("scheme_code 不能为空")

    readiness = await check_scheme_readiness(
        auth_token=auth_token,
        scheme_code=normalized_scheme_code,
        date_range=normalized_range,
    )
    if not bool(readiness.get("success")):
        status = _readiness_failure_status(readiness)
        return {
            "success": False,
            "status": status,
            "scheme_code": normalized_scheme_code,
            "date_range": normalized_range,
            "error": _business_safe_failure_reason(readiness.get("error") or "检查对账数据完整性失败"),
            "readiness": readiness,
            "runs": [],
        }
    if not bool(readiness.get("ready")):
        return {
            "success": False,
            "status": "data_incomplete",
            "scheme_code": normalized_scheme_code,
            "date_range": normalized_range,
            "readiness": readiness,
            "runs": [],
        }

    base_context = dict(run_context or {})
    runs: list[dict[str, Any]] = []
    for biz_date in iter_dates(normalized_range):
        execution_context = {
            **base_context,
            "source": str(base_context.get("source") or "scheme_range_run"),
            "skip_collection": True,
            "collection_policy": "skip",
            "date_range": normalized_range,
            "coverage": readiness,
            "biz_date": biz_date,
        }
        graph_output = await run_auto_scheme_run_graph(
            auth_token=auth_token,
            run_plan_code="",
            scheme_code=normalized_scheme_code,
            biz_date=biz_date,
            trigger_mode=trigger_mode,
            run_context=execution_context,
        )
        ctx = _safe_dict(graph_output.get("recon_ctx"))
        run = _execution_run_record(ctx)
        summary = _safe_dict(
            ctx.get("recon_result_summary")
            or ctx.get("summary")
            or run.get("recon_result_summary_json")
        )
        failed_reason = _business_safe_failure_reason(
            ctx.get("failed_reason")
            or run.get("error_message")
            or run.get("failed_reason")
            or ""
        )
        runs.append(
            {
                "biz_date": biz_date,
                "success": _run_success(ctx),
                "run": run,
                "summary": summary,
                "failed_stage": str(ctx.get("failed_stage") or ""),
                "failed_reason": failed_reason,
            }
        )

    success = all(bool(item.get("success")) for item in runs)
    failed_runs = [item for item in runs if not bool(item.get("success"))]
    return {
        "success": success,
        "status": "completed" if success else "failed",
        "scheme_code": normalized_scheme_code,
        "date_range": normalized_range,
        "readiness": readiness,
        "runs": runs,
        "failed_count": len(failed_runs),
    }
