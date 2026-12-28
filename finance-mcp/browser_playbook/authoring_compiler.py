from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlparse

from browser_playbook.authoring_integrity import json_payload_digest
from browser_playbook.models import PlaybookBody
from browser_playbook.selector_ranking import best_selector


_SUPPORTED_ACTIONS = {
    "navigate", "navigate_to_href", "click", "click_if_present", "fill", "press", "ensure_page_ready",
    "set_date", "set_range_calendar_day", "wait_for", "wait_ms",
    "extract_text", "extract_summary", "stop_if_summary_zero",
    "select_checkboxes", "download", "save_current_document", "download_history_file",
    "download_qianniu_export_report", "download_bill_summary_detail_files",
    "parse_table", "paginate_capture_json", "assert", "login", "login_if_needed",
}

_SESSION_QUERY_KEYS = {
    "sid",
    "session",
    "session_id",
    "token",
    "access_token",
    "mail_id",
    "message_id",
    "username",
    "email",
    "account",
    "password",
}
_ORDINAL_TARGET_PATTERN = re.compile(
    r"第\s*(?P<number>\d+|[一二三四五六七八九十]+)\s*(?:封|条|个|项|行)",
)
_CHINESE_DIGITS = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_ORDINAL_TARGET_ACTIONS = {
    "click",
    "navigate_to_href",
    "download",
    "download_history_file",
    "download_qianniu_export_report",
    "download_bill_summary_detail_files",
    "parse_table",
    "paginate_capture_json",
}
_ORDINAL_SELECTION_ACTIONS = {"click", "navigate", "navigate_to_href"}
_COLLECTION_EXIT_ACTIONS = {
    "download",
    "save_current_document",
    "download_history_file",
    "download_qianniu_export_report",
    "download_bill_summary_detail_files",
    "parse_table",
    "paginate_capture_json",
}
_COLLECTION_SIGNATURE_FIELDS = {
    "download": ("selector", "frame_selector"),
    "parse_table": (
        "selector", "frame_selector", "field_map", "source", "format",
        "skip_rows", "archive", "drop_row_prefix",
    ),
    "paginate_capture_json": (
        "capture_url_contains", "results_path", "total_path", "field_map",
        "next_selector", "trigger_selector", "max_pages", "page_wait_ms",
    ),
}
_COLLECTION_SIGNATURE_DEFAULTS = {
    "paginate_capture_json": {
        "results_path": "data.results",
        "total_path": "",
        "next_selector": "",
        "trigger_selector": "",
        "max_pages": 500,
        "page_wait_ms": 10000,
    },
}
_NON_SEMANTIC_ACTION_FIELDS = {
    "id", "ordinal_target", "timeout_ms", "download_timeout_ms",
}
_COLUMN_TYPE_ALIASES = {
    "str": "string",
    "text": "string",
    "string": "string",
    "date": "date",
    "datetime": "date",
    "timestamp": "date",
    "decimal": "decimal",
    "number": "decimal",
    "float": "decimal",
    "double": "decimal",
    "money": "decimal",
    "currency": "decimal",
    "int": "integer",
    "integer": "integer",
    "long": "integer",
    "bool": "boolean",
    "boolean": "boolean",
}


def _normalize_column_type(value: Any) -> str:
    normalized = str(value or "string").strip().lower()
    return _COLUMN_TYPE_ALIASES.get(normalized, "string")


def _normalized_signature_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, dict):
        return {
            str(key): _normalized_signature_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalized_signature_value(item) for item in value]
    return value


def _collection_exit_signature(step: dict[str, Any]) -> dict[str, Any]:
    action = str(step.get("action") or "").strip()
    fields = _COLLECTION_SIGNATURE_FIELDS.get(action)
    defaults = dict(_COLLECTION_SIGNATURE_DEFAULTS.get(action) or {})
    if action == "parse_table" and not str(step.get("selector") or "").strip():
        defaults.update({"source": "last_download", "format": "csv"})
    if fields is None:
        fields = tuple(
            sorted(
                key for key in step
                if key not in _NON_SEMANTIC_ACTION_FIELDS and key != "action"
            )
        )
    return {
        "action": action,
        **{
            field: _normalized_signature_value(
                step[field] if field in step else defaults.get(field)
            )
            for field in fields
        },
    }


def _validate_collection_exit_trace_match(
    output_mode: str,
    steps: list[dict[str, Any]],
    traces: list[dict[str, Any]],
) -> None:
    expected = (
        {"parse_table", "paginate_capture_json"}
        if output_mode == "records"
        else {
            "download",
            "save_current_document",
            "download_history_file",
            "download_qianniu_export_report",
            "download_bill_summary_detail_files",
        }
    )
    replay_exits = [
        step for step in steps if str(step.get("action") or "") in expected
    ]
    successful_signatures = []
    for trace in traces:
        action = str(trace.get("action") or "")
        if trace.get("outcome") != "success" or action not in expected:
            continue
        action_input = (
            trace.get("action_input")
            if isinstance(trace.get("action_input"), dict)
            else {}
        )
        successful_signatures.append(_collection_exit_signature({
            "action": action,
            **action_input,
        }))
    if not any(
        _collection_exit_signature(step) in successful_signatures
        for step in replay_exits
    ):
        raise ValueError("replay_steps 的采集出口与真实成功轨迹参数不一致")


def _unstable_selector(selector: str) -> bool:
    value = str(selector or "").strip()
    if not value:
        return False
    if (
        "nth-of-type(" in value or "nth-child(" in value
        or ":first-child" in value or ":first-of-type" in value
    ):
        return True
    if re.search(r"#_mail_(?:component|input|link)_\d+_\d+", value):
        return True
    if re.search(r"auto-id-\d+", value, re.IGNORECASE) or re.search(r"\d{10,}", value):
        return True
    return bool(re.search(r"#[A-Za-z0-9_\\-]{48,}", value))


def _bare_container_text_selector(selector: str) -> bool:
    value = str(selector or "").strip()
    return bool(re.fullmatch(
        r"(?:div|section|main|body|\*):has-text\((?:\"(?:\\.|[^\"])*\"|'(?:\\.|[^'])*')\)"
        r"(?::visible)?(?:\s*>>\s*nth=\d+)?",
        value,
        flags=re.IGNORECASE,
    ))


def _validate_container_text_selectors(steps: list[dict[str, Any]]) -> None:
    for step in steps:
        for field in (
            "selector", "username_selector", "username_submit_selector",
            "password_selector", "submit_selector", "frame_selector",
            "post_login_wait_selector",
        ):
            if _bare_container_text_selector(str(step.get(field) or "")):
                raise ValueError(
                    "replay_steps 包含会命中祖先容器的裸 :has-text 选择器: "
                    f"{step.get('id') or '<unknown>'}"
                )


def _selector_text(value: Any) -> str:
    selector = str(value or "").strip()
    match = re.search(
        r":has-text\((?:\"(?P<double>(?:\\.|[^\"])*)\"|'(?P<single>(?:\\.|[^'])*)')\)",
        selector,
    )
    if match:
        return str(match.group("double") or match.group("single") or "").replace('\\"', '"').replace("\\'", "'")
    match = re.match(r"text\s*=\s*(?P<text>.*?)(?:\s*>>|$)", selector, flags=re.IGNORECASE)
    if not match:
        return ""
    text = str(match.group("text") or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1]
    return text.replace('\\"', '"').replace("\\'", "'")


def _normalized_selector_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).casefold()


def _frame_selector_constraint(value: Any) -> tuple[str, str, str] | None:
    selector = str(value or "").strip()
    if not re.match(r"^iframe\b", selector, flags=re.IGNORECASE):
        return None
    match = re.search(
        r"\[(id|name|src)\s*(\^=|\$=|\*=|=)\s*(['\"])(.*?)\3\]",
        selector,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    return match.group(1).lower(), match.group(2), match.group(4)


def _constraint_matches(value: str, operator: str, expected: str) -> bool:
    if operator == "=":
        return value == expected
    if operator == "^=":
        return value.startswith(expected)
    if operator == "$=":
        return value.endswith(expected)
    return expected in value


def _frame_selector_matches(candidate: Any, executed: Any) -> bool:
    candidate_selector = str(candidate or "").strip()
    executed_selector = str(executed or "").strip()
    if candidate_selector == executed_selector:
        return True
    candidate_constraint = _frame_selector_constraint(candidate_selector)
    executed_constraint = _frame_selector_constraint(executed_selector)
    if not candidate_constraint or not executed_constraint:
        return False
    candidate_attribute, candidate_operator, candidate_value = candidate_constraint
    executed_attribute, executed_operator, executed_value = executed_constraint
    if candidate_attribute != executed_attribute:
        return False
    if executed_operator == "=":
        return _constraint_matches(
            executed_value, candidate_operator, candidate_value,
        )
    if candidate_operator == "=":
        return _constraint_matches(
            candidate_value, executed_operator, executed_value,
        )
    return False


def _selector_matches_trace(step: dict[str, Any], trace: dict[str, Any]) -> bool:
    action = str(step.get("action") or "")
    trace_action = str(trace.get("action") or "")
    allowed_actions = {
        "click": {"click"},
        "click_if_present": {"click", "click_if_present"},
        "navigate_to_href": {"click", "navigate_to_href"},
        "press": {"press"},
    }.get(action, {action})
    if trace.get("outcome") != "success" or trace_action not in allowed_actions:
        return False
    action_input = trace.get("action_input") if isinstance(trace.get("action_input"), dict) else {}
    if not _frame_selector_matches(
        step.get("frame_selector"), action_input.get("frame_selector"),
    ):
        return False
    if action == "press" and str(step.get("key") or "") != str(action_input.get("key") or ""):
        return False
    selector = str(step.get("selector") or "").strip()
    trace_selector = str(action_input.get("selector") or "").strip()
    if selector == trace_selector:
        return True
    evidence = trace.get("selector_evidence") if isinstance(trace.get("selector_evidence"), dict) else {}
    semantic_text = _normalized_selector_text(_selector_text(selector))
    evidence_text = _normalized_selector_text(evidence.get("text"))
    if len(semantic_text) < 2 or semantic_text not in evidence_text:
        return False
    role_match = re.search(r"\[role=(?:\"([^\"]+)\"|'([^']+)')\]", selector)
    if role_match and str(evidence.get("role") or "") != str(role_match.group(1) or role_match.group(2) or ""):
        return False
    tag_match = re.match(r"([a-z][a-z0-9-]*)", selector, flags=re.IGNORECASE)
    return not tag_match or str(evidence.get("tag") or "").lower() == tag_match.group(1).lower()


def _validate_replay_action_trace_grounding(
    steps: list[dict[str, Any]],
    traces: list[dict[str, Any]],
) -> None:
    successful_traces = [trace for trace in traces if trace.get("outcome") == "success"]
    cursor = 0
    grounded_actions = {"click", "click_if_present", "navigate_to_href", "press"}
    for step in steps:
        action = str(step.get("action") or "")
        if action not in grounded_actions:
            continue
        match_index = next(
            (
                offset for offset in range(cursor, len(successful_traces))
                if _selector_matches_trace(step, successful_traces[offset])
            ),
            -1,
        )
        if match_index < 0:
            raise ValueError(
                "replay_steps 包含未按顺序绑定本轮真实成功轨迹的动作: "
                f"{step.get('id') or '<unknown>'}"
            )
        cursor = match_index + 1


def _account_specific_url(url: str, *, allow_entry_url: bool) -> bool:
    parsed = urlparse(str(url or ""))
    if parsed.scheme not in {"http", "https"}:
        return True
    query_keys = {
        key.lower()
        for key, _value in parse_qsl(parsed.query, keep_blank_values=True)
    }
    fragment_query = parsed.fragment.split("?", 1)[-1]
    fragment_keys = {
        key.lower()
        for key, _value in parse_qsl(fragment_query, keep_blank_values=True)
    }
    if (
        parsed.username is not None
        or parsed.password is not None
        or query_keys & _SESSION_QUERY_KEYS
        or fragment_keys & _SESSION_QUERY_KEYS
    ):
        return True
    if allow_entry_url:
        return False
    path_parts = [part for part in parsed.path.split("/") if part]
    return bool(path_parts and re.fullmatch(r"[A-Za-z0-9_=\-]{12,}", path_parts[-1]))


def _ordinal_number(value: str) -> int:
    normalized = str(value or "").strip()
    if normalized.isdigit():
        return int(normalized)
    if normalized == "十":
        return 10
    if "十" in normalized:
        tens, ones = normalized.split("十", 1)
        return _CHINESE_DIGITS.get(tens, 1) * 10 + _CHINESE_DIGITS.get(ones, 0)
    return _CHINESE_DIGITS.get(normalized, 0)


def _validate_ordinal_replay_target(
    goal: str,
    steps: list[dict[str, Any]],
    traces: list[dict[str, Any]],
) -> None:
    matches = list(_ORDINAL_TARGET_PATTERN.finditer(str(goal or "")))
    if not matches:
        return
    ordinal = _ordinal_number(matches[-1].group("number"))
    if ordinal <= 0:
        return
    expected_index = ordinal - 1
    nth_pattern = re.compile(rf">>\s*nth\s*=\s*{expected_index}(?!\d)")
    declared_targets = [
        (index, step)
        for index, step in enumerate(steps, start=1)
        if step.get("ordinal_target") is True
    ]
    if len(declared_targets) != 1:
        raise ValueError(
            f"目标要求第 {ordinal} 条可见记录，replay_steps 必须且只能标记一个 "
            f"ordinal_target，并在该步骤使用 >> nth={expected_index}"
        )
    target_index, target_step = declared_targets[0]
    if str(target_step.get("action") or "") not in _ORDINAL_TARGET_ACTIONS:
        raise ValueError("ordinal_target 动作不能表达列表目标")
    matching_indexes = [
        index
        for index, step in enumerate(steps, start=1)
        if nth_pattern.search(str(step.get("selector") or ""))
    ]
    if matching_indexes != [target_index]:
        raise ValueError(
            f"目标要求第 {ordinal} 条可见记录，ordinal_target 步骤必须使用稳定列表选择器加 "
            f">> nth={expected_index}，且其他步骤不能冒充该位置目标"
        )
    target_offset = target_index - 1
    exit_offset = next(
        (
            index
            for index in range(target_offset, len(steps))
            if str(steps[index].get("action") or "") in _COLLECTION_EXIT_ACTIONS
        ),
        -1,
    )
    if exit_offset < 0:
        raise ValueError("ordinal_target 必须绑定到后续真实采集出口")
    if any(
        str(steps[index].get("action") or "") in _ORDINAL_SELECTION_ACTIONS
        for index in range(target_offset + 1, exit_offset)
    ):
        raise ValueError("ordinal_target 后存在未绑定的再次选择")
    target_signature = (
        str(target_step.get("action") or ""),
        str(target_step.get("selector") or ""),
        str(target_step.get("frame_selector") or ""),
    )
    successful_traces = [
        trace
        for trace in traces
        if trace.get("outcome") == "success"
        and isinstance(trace.get("action_input"), dict)
    ]
    trace_target_offsets = [
        index
        for index, trace in enumerate(successful_traces)
        if (
            str(trace.get("action") or ""),
            str((trace.get("action_input") or {}).get("selector") or ""),
            str((trace.get("action_input") or {}).get("frame_selector") or ""),
        ) == target_signature
    ]
    if not trace_target_offsets:
        raise ValueError("ordinal_target 未绑定本轮真实成功执行的第 N 条动作")
    trace_target_offset = trace_target_offsets[-1]
    trace_exit_offset = next(
        (
            index
            for index in range(trace_target_offset, len(successful_traces))
            if str(successful_traces[index].get("action") or "")
            in _COLLECTION_EXIT_ACTIONS
        ),
        -1,
    )
    if trace_exit_offset < 0:
        raise ValueError("ordinal_target 尚未被本轮成功采集动作消费")
    if any(
        str(successful_traces[index].get("action") or "")
        in _ORDINAL_SELECTION_ACTIONS
        for index in range(trace_target_offset + 1, trace_exit_offset)
    ):
        raise ValueError("ordinal_target 后的真实轨迹发生再次选择")


def _canonical_steps(result_contract: dict[str, Any]) -> list[dict[str, Any]] | None:
    replay_steps = result_contract.get("replay_steps")
    if replay_steps is None:
        return None
    if not isinstance(replay_steps, list) or not replay_steps:
        raise ValueError("replay_steps 必须是非空动作列表")
    steps: list[dict[str, Any]] = []
    navigate_count = 0
    for index, raw_step in enumerate(replay_steps, start=1):
        if not isinstance(raw_step, dict):
            raise ValueError("replay_steps 每一项必须是对象")
        if "params" in raw_step:
            raise ValueError("replay_steps 动作参数不得嵌套 params")
        action = str(raw_step.get("action") or "").strip()
        if action not in _SUPPORTED_ACTIONS:
            raise ValueError(f"replay_steps 包含不支持动作: {action}")
        step = {key: value for key, value in raw_step.items() if key != "id"}
        step["id"] = f"step_{index:03d}_{_slug(action, 'action')}"
        step["action"] = action
        selector_fields = [
            "selector", "username_selector", "username_submit_selector",
            "password_selector", "submit_selector", "frame_selector",
            "post_login_wait_selector",
        ]
        if any(_unstable_selector(str(step.get(field) or "")) for field in selector_fields):
            raise ValueError(f"replay_steps 包含不稳定选择器: {step['id']}")
        if action == "navigate":
            navigate_count += 1
            url = str(step.get("url") or "").strip()
            if _account_specific_url(url, allow_entry_url=navigate_count == 1):
                raise ValueError(f"replay_steps 包含账号或会话专属 URL: {step['id']}")
        if action in {"login", "login_if_needed"}:
            if step.get("username_value") or step.get("password_value"):
                raise ValueError("replay_steps 登录动作不得包含明文账号密码")
            step["username_value_from"] = "params.login_username"
            step["password_value_from"] = "params.login_password"
        steps.append(step)
    return steps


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
        credential_field = str(raw.get("credential_field") or "")
        if action == "fill" and credential_field not in {"username", "password"}:
            raise ValueError("脱敏表单字段无法从 trace 生成，请由 Agent 提交 replay_steps")
        return None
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
    output_mode = str(result_contract.get("output_mode") or "records").strip().lower()
    if output_mode not in {"records", "file"}:
        raise ValueError("结果契约 output_mode 必须是 records 或 file")
    fields = result_contract.get("fields")
    if output_mode == "file" and (not isinstance(fields, list) or not fields):
        fields = [
            {"name": "file_name", "type": "string", "required": False, "semantic_name": "文件名"},
            {"name": "biz_date", "type": "date", "required": False, "semantic_name": "业务日期"},
            {"name": "file_size", "type": "decimal", "required": False, "semantic_name": "文件大小"},
        ]
    if not isinstance(fields, list) or not fields:
        raise ValueError("记录型结果契约必须包含 fields")
    columns = []
    for field in fields:
        if not isinstance(field, dict) or not str(field.get("name") or "").strip():
            raise ValueError("结果字段必须包含 name")
        columns.append({
            "name": str(field["name"]).strip(),
            "type": _normalize_column_type(field.get("type")),
            "required": bool(field.get("required", True)),
            "semantic_name": str(field.get("semantic_name") or field["name"]),
        })
    column_names = {item["name"] for item in columns}
    date_field = str(
        result_contract.get("date_field") or ("biz_date" if output_mode == "file" else "")
    ).strip()
    amount_field = str(
        result_contract.get("amount_field") or ("file_size" if output_mode == "file" else "")
    ).strip()
    if date_field not in column_names or amount_field not in column_names:
        raise ValueError("结果契约的 date_field 和 amount_field 必须存在于 fields")

    steps = _canonical_steps(result_contract) or []
    uses_canonical_steps = bool(steps)
    if uses_canonical_steps:
        _validate_ordinal_replay_target(
            str(session.get("natural_language_goal") or ""),
            steps,
            traces,
        )
        _validate_container_text_selectors(steps)
        _validate_replay_action_trace_grounding(steps, traces)
        _validate_collection_exit_trace_match(output_mode, steps, traces)
    credential_selectors: dict[str, str] = {}
    credential_frame_selectors: dict[str, str] = {}
    login_trace_indexes: set[int] = set()
    submit_selector = ""
    waiting_for_submit = False
    for trace_index, trace in enumerate(traces if not uses_canonical_steps else []):
        action_input = trace.get("action_input") if isinstance(trace.get("action_input"), dict) else {}
        field = str(action_input.get("credential_field") or "")
        if trace.get("outcome") == "success" and trace.get("action") == "fill" and field in {"username", "password"}:
            credential_selectors[field] = best_selector(trace.get("selector_evidence") or {}, str(action_input.get("selector") or ""))
            credential_frame_selectors[field] = str(action_input.get("frame_selector") or "").strip()
            login_trace_indexes.add(trace_index)
            waiting_for_submit = len(credential_selectors) == 2
            continue
        if waiting_for_submit and trace.get("outcome") == "success" and trace.get("action") == "click":
            submit_selector = best_selector(trace.get("selector_evidence") or {}, str(action_input.get("selector") or ""))
            if submit_selector:
                login_trace_indexes.add(trace_index)
                break
    previous_signature = None
    for trace_index, trace in enumerate(traces if not uses_canonical_steps else []):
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
            "frame_selector": (
                credential_frame_selectors.get("username")
                if credential_frame_selectors.get("username") == credential_frame_selectors.get("password")
                else ""
            ),
            "post_login_wait_selector": str(result_contract.get("logged_in_selector") or ""),
            "wait_for_post_login_selector": bool(result_contract.get("logged_in_selector")),
            "timeout_ms": 30000,
        })
        for index, step in enumerate(steps, start=1):
            if step["id"] != "step_login":
                step["id"] = f"step_{index:03d}_{_slug(step['action'], 'action')}"
    if not steps:
        raise ValueError("没有可编译的成功动作轨迹")
    if not uses_canonical_steps:
        _validate_container_text_selectors(steps)
    has_record_exit = any(
        step["action"] in {"parse_table", "paginate_capture_json"} for step in steps
    )
    has_file_exit = any(
        step["action"] in {
            "download", "save_current_document", "download_history_file", "download_qianniu_export_report",
            "download_bill_summary_detail_files",
        }
        for step in steps
    )
    if output_mode == "file" and not has_file_exit:
        raise ValueError("文件型成功轨迹缺少 download 采集出口")
    if output_mode == "records" and not has_record_exit:
        raise ValueError("成功轨迹缺少 parse_table 或 paginate_capture_json 采集出口")

    start_url = next((str(step.get("url") or "") for step in steps if step["action"] == "navigate"), "")
    host = urlparse(start_url).hostname or "browser"
    platform = str(result_contract.get("platform") or host.split(".")[0] or "browser").strip()
    business_object = str(result_contract.get("business_object") or "collection").strip()
    title = str(
        result_contract.get("title")
        or result_contract.get("summary")
        or "浏览器采集模板"
    ).strip()
    playbook_id = str(result_contract.get("playbook_id") or f"{_slug(platform, 'browser')}-{_slug(business_object, 'collection')}")
    item_keys = [str(item) for item in (result_contract.get("item_key_fields") or []) if str(item) in column_names]
    if not item_keys:
        item_keys = [columns[0]["name"]]
    summary_step = next((step["id"] for step in steps if step["action"] == "extract_summary"), "")

    has_login = any(step["action"] in {"login", "login_if_needed"} for step in steps)
    required_params = ["biz_date"]
    param_properties: dict[str, dict[str, str]] = {
        "biz_date": {"type": "date", "format": "YYYY-MM-DD"},
    }
    if has_login:
        required_params.extend(["login_username", "login_password"])
        param_properties.update({
            "login_username": {"type": "string"},
            "login_password": {"type": "string"},
        })

    body = {
        "schema_version": "1.0",
        "playbook_id": playbook_id,
        "title": title,
        "target": {"platform": platform, "business_object": business_object, "timezone": "Asia/Shanghai"},
        "params_schema": {"required": required_params, "properties": param_properties},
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
    validated = PlaybookBody.model_validate(body).model_dump(mode="json", exclude_none=True)
    return validated, {
        "trace_count": len(traces),
        "compiled_step_count": len(steps),
        "discarded_trace_count": max(0, len(traces) - len(steps)),
        "output_mode": output_mode,
        "source": "replay_steps" if uses_canonical_steps else "traces",
        "result_contract_digest": json_payload_digest(result_contract),
    }
