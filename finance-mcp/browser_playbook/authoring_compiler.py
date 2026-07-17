from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from browser_playbook.models import PlaybookBody
from browser_playbook.selector_ranking import best_selector


_SUPPORTED_ACTIONS = {
    "navigate", "click", "click_if_present", "fill", "ensure_page_ready",
    "set_date", "set_range_calendar_day", "wait_for", "wait_ms",
    "extract_text", "extract_summary", "stop_if_summary_zero",
    "select_checkboxes", "download", "download_history_file",
    "download_qianniu_export_report", "download_bill_summary_detail_files",
    "parse_table", "paginate_capture_json", "assert", "login", "login_if_needed",
}


def _slug(value: str, fallback: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return normalized or fallback


def _trace_step(trace: dict[str, Any], index: int) -> dict[str, Any] | None:
    if trace.get("outcome") != "success":
        return None
    action = str(trace.get("action") or "").strip()
    if action not in _SUPPORTED_ACTIONS:
        return None
    raw = dict(trace.get("action_input") or {})
    if raw.get("sensitive"):
        return None
    raw.pop("value", None) if raw.get("sensitive") else None
    raw.pop("sensitive", None)
    evidence = trace.get("selector_evidence") if isinstance(trace.get("selector_evidence"), dict) else {}
    if raw.get("selector") or evidence:
        selector = best_selector(evidence, str(raw.get("selector") or ""))
        if selector:
            raw["selector"] = selector
    return {"id": f"step_{index:03d}_{_slug(action, 'action')}", "action": action, **raw}


def compile_playbook(
    *, session: dict[str, Any], traces: list[dict[str, Any]], result_contract: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    fields = result_contract.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ValueError("结果契约必须包含 fields")
    columns = []
    for field in fields:
        if not isinstance(field, dict) or not str(field.get("name") or "").strip():
            raise ValueError("结果字段必须包含 name")
        columns.append({
            "name": str(field["name"]).strip(),
            "type": str(field.get("type") or "string"),
            "required": bool(field.get("required", True)),
            "semantic_name": str(field.get("semantic_name") or field["name"]),
        })
    column_names = {item["name"] for item in columns}
    date_field = str(result_contract.get("date_field") or "").strip()
    amount_field = str(result_contract.get("amount_field") or "").strip()
    if date_field not in column_names or amount_field not in column_names:
        raise ValueError("结果契约的 date_field 和 amount_field 必须存在于 fields")

    steps: list[dict[str, Any]] = []
    credential_selectors: dict[str, str] = {}
    login_trace_indexes: set[int] = set()
    submit_selector = ""
    waiting_for_submit = False
    for trace_index, trace in enumerate(traces):
        action_input = trace.get("action_input") if isinstance(trace.get("action_input"), dict) else {}
        field = str(action_input.get("credential_field") or "")
        if trace.get("outcome") == "success" and trace.get("action") == "fill" and field in {"username", "password"}:
            credential_selectors[field] = best_selector(trace.get("selector_evidence") or {}, str(action_input.get("selector") or ""))
            login_trace_indexes.add(trace_index)
            waiting_for_submit = len(credential_selectors) == 2
            continue
        if waiting_for_submit and trace.get("outcome") == "success" and trace.get("action") == "click":
            submit_selector = best_selector(trace.get("selector_evidence") or {}, str(action_input.get("selector") or ""))
            if submit_selector:
                login_trace_indexes.add(trace_index)
                break
    previous_signature = None
    for trace_index, trace in enumerate(traces):
        if trace_index in login_trace_indexes:
            continue
        step = _trace_step(trace, len(steps) + 1)
        if step is None:
            continue
        signature = (step["action"], str(step.get("url") or ""), str(step.get("selector") or ""), str(step.get("value_from") or step.get("value") or ""))
        if signature == previous_signature:
            continue
        previous_signature = signature
        steps.append(step)
    if credential_selectors and (len(credential_selectors) != 2 or not submit_selector):
        raise ValueError("登录轨迹缺少用户名、密码或提交按钮的稳定选择器")
    if len(credential_selectors) == 2:
        insert_at = 1 if steps and steps[0]["action"] == "navigate" else 0
        steps.insert(insert_at, {
            "id": "step_login", "action": "login_if_needed",
            "username_selector": credential_selectors["username"],
            "password_selector": credential_selectors["password"],
            "submit_selector": submit_selector,
            "username_value_from": "params.login_username",
            "password_value_from": "params.login_password",
            "post_login_wait_selector": str(result_contract.get("logged_in_selector") or ""),
            "wait_for_post_login_selector": bool(result_contract.get("logged_in_selector")),
            "timeout_ms": 30000,
        })
        for index, step in enumerate(steps, start=1):
            if step["id"] != "step_login":
                step["id"] = f"step_{index:03d}_{_slug(step['action'], 'action')}"
    if not steps:
        raise ValueError("没有可编译的成功动作轨迹")
    if not any(step["action"] in {"parse_table", "paginate_capture_json"} for step in steps):
        raise ValueError("成功轨迹缺少 parse_table 或 paginate_capture_json 采集出口")

    start_url = next((str(step.get("url") or "") for step in steps if step["action"] == "navigate"), "")
    host = urlparse(start_url).hostname or "browser"
    platform = str(result_contract.get("platform") or host.split(".")[0] or "browser").strip()
    business_object = str(result_contract.get("business_object") or "collection").strip()
    title = str(result_contract.get("title") or session.get("natural_language_goal") or "浏览器采集模板").strip()
    playbook_id = str(result_contract.get("playbook_id") or f"{_slug(platform, 'browser')}-{_slug(business_object, 'collection')}")
    item_keys = [str(item) for item in (result_contract.get("item_key_fields") or []) if str(item) in column_names]
    if not item_keys:
        item_keys = [columns[0]["name"]]
    summary_step = next((step["id"] for step in steps if step["action"] == "extract_summary"), "")

    body = {
        "schema_version": "1.0",
        "playbook_id": playbook_id,
        "title": title,
        "target": {"platform": platform, "business_object": business_object, "timezone": "Asia/Shanghai"},
        "params_schema": {"required": ["biz_date"], "properties": {"biz_date": {"type": "date", "format": "YYYY-MM-DD"}}},
        "steps": steps,
        "output": {"record_type": "browser_collection_records", "item_key_fields": item_keys, "columns": columns},
        "quality_gate": {
            "date_field": date_field, "amount_field": amount_field, "summary_step_id": summary_step,
            "row_count_equals_summary": bool(summary_step), "amount_sum_equals_summary": bool(summary_step),
            "amount_precision": int(result_contract.get("amount_precision") or 2), "zero_tolerance": True,
        },
        "accounting_policy": {
            "date_basis": str(result_contract.get("date_basis") or date_field),
            "amount_sign": "source_signed",
            "included_business_types": list(result_contract.get("included_business_types") or [business_object]),
        },
        "failure_mapping": {
            "selector_missing": "PAGE_CHANGED", "auth_redirect": "AUTH_EXPIRED",
            "risk_verification": "RISK_VERIFICATION", "quality_mismatch": "DATA_MISMATCH",
        },
        "auth_check": result_contract.get("auth_check") or {},
    }
    validated = PlaybookBody.model_validate(body).model_dump(mode="json")
    return validated, {"trace_count": len(traces), "compiled_step_count": len(steps), "discarded_trace_count": len(traces) - len(steps)}
