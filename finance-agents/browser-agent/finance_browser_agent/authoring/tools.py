from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any
from urllib.parse import parse_qsl, urlparse

from finance_browser_agent.authoring.browser_session import AuthoringBrowserSession


AsyncCall = Callable[[Callable[[], Any]], Awaitable[Any]]
TraceCall = Callable[[dict[str, Any]], Awaitable[None]]
ResultCall = Callable[[dict[str, Any]], Awaitable[None]]
CredentialCall = Callable[[str, str], Awaitable[None]]
SecretCall = Callable[[str], Awaitable[None]]
RedactCall = Callable[[Any], Any]
GoalCall = Callable[[], str]

_REPLAY_ACTIONS = {
    "navigate", "navigate_to_href", "login_if_needed", "click", "click_if_present", "fill", "press",
    "wait_for", "wait_ms", "download", "ensure_page_ready", "parse_table",
    "paginate_capture_json",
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

_CREDENTIAL_METADATA_FIELDS = (
    "name", "id", "autocomplete", "placeholder", "aria-label", "aria_label", "accessible_name",
)
_SAFE_EVIDENCE_FIELDS = {
    "selector", "frame_selector", "tag", "id", "test_id", "name", "role", "accessible_name",
    "aria-label", "aria_label", "placeholder", "type", "autocomplete",
}
_PASSWORD_IDENTIFIERS = {"password", "passwd", "pwd"}
_USERNAME_IDENTIFIERS = {"username", "account", "email", "mobile", "phone"}
_LOGIN_IDENTIFIERS = {"login", "signin", "signon"}
_LOGIN_ANCESTOR_IDENTIFIERS = _LOGIN_IDENTIFIERS | {"auth", "authentication"}
_BUSINESS_CONTEXT_IDENTIFIERS = {
    "passenger", "billing", "shipping", "recipient", "contact", "notification",
}
_TARGET_USERNAME = "username"
_TARGET_PASSWORD = "password"
_TARGET_BUSINESS = "business"
_TARGET_AMBIGUOUS_LOGIN = "ambiguous_login"
_TARGET_NORMAL = "normal"
_OBSERVED_ELEMENT_FIELDS = (
    "tag", "text", "selector", "role", "type", "name", "placeholder", "id", "test_id",
    "accessible_name", "autocomplete",
)


def _identifier_tokens(value: Any) -> tuple[str, ...]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(value or "").strip())
    return tuple(token for token in re.split(r"[^a-z0-9]+", text.lower()) if token)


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


def _split_top_level_selector_list(value: Any) -> list[str]:
    selector = str(value or "").strip()
    parts: list[str] = []
    part_start = 0
    bracket_depth = 0
    paren_depth = 0
    quote = ""
    escaped = False
    for index, char in enumerate(selector):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in {'"', "'"}:
            quote = char
            continue
        if char == "[":
            bracket_depth += 1
            continue
        if char == "]" and bracket_depth:
            bracket_depth -= 1
            continue
        if bracket_depth:
            continue
        if char == "(":
            paren_depth += 1
            continue
        if char == ")" and paren_depth:
            paren_depth -= 1
            continue
        if char == "," and not paren_depth:
            part = selector[part_start:index].strip()
            if part:
                parts.append(part)
            part_start = index + 1
    final_part = selector[part_start:].strip()
    if final_part:
        parts.append(final_part)
    return parts or ([selector] if selector else [])


def _matching_selector_paren(selector: str, open_index: int) -> int:
    depth = 0
    bracket_depth = 0
    quote = ""
    escaped = False
    for index in range(open_index, len(selector)):
        char = selector[index]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in {'"', "'"}:
            quote = char
            continue
        if char == "[":
            bracket_depth += 1
            continue
        if char == "]" and bracket_depth:
            bracket_depth -= 1
            continue
        if bracket_depth:
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _selector_choice_pseudo(selector: str) -> tuple[int, int, int] | None:
    bracket_depth = 0
    quote = ""
    escaped = False
    lowered = selector.lower()
    for index, char in enumerate(selector):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in {'"', "'"}:
            quote = char
            continue
        if char == "[":
            bracket_depth += 1
            continue
        if char == "]" and bracket_depth:
            bracket_depth -= 1
            continue
        if bracket_depth or char != ":":
            continue
        for prefix in (":is(", ":where("):
            if lowered.startswith(prefix, index):
                open_index = index + len(prefix) - 1
                close_index = _matching_selector_paren(selector, open_index)
                if close_index >= 0:
                    return index, open_index, close_index
    return None


def _expanded_selector_branches(value: Any) -> list[str]:
    expanded: list[str] = []
    for selector in _split_top_level_selector_list(value):
        choice = _selector_choice_pseudo(selector)
        if choice is None:
            expanded.append(selector)
            continue
        start, open_index, close_index = choice
        options = _split_top_level_selector_list(selector[open_index + 1:close_index])
        prefix = selector[:start]
        suffix = selector[close_index + 1:]
        for option in options:
            expanded.extend(_expanded_selector_branches(f"{prefix}{option}{suffix}"))
    return expanded


def _target_selector_parts(value: Any) -> tuple[str, str]:
    selector = str(value or "").strip()
    target_start = 0
    bracket_depth = 0
    paren_depth = 0
    quote = ""
    escaped = False
    for index, char in enumerate(selector):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in {'"', "'"}:
            quote = char
            continue
        if char == "[":
            bracket_depth += 1
            continue
        if char == "]" and bracket_depth:
            bracket_depth -= 1
            continue
        if bracket_depth:
            continue
        if char == "(":
            paren_depth += 1
            continue
        if char == ")" and paren_depth:
            paren_depth -= 1
            continue
        if paren_depth:
            continue
        if char.isspace() or char in {">", "+", "~"}:
            target_start = index + 1
    target = selector[target_start:].strip() or selector
    return selector[:target_start].strip(), target


def _classify_identifier_tokens(tokens: set[str], *, field_type: str = "") -> str:
    if field_type == "password" or tokens.intersection(_PASSWORD_IDENTIFIERS):
        return _TARGET_PASSWORD
    if tokens.intersection(_BUSINESS_CONTEXT_IDENTIFIERS):
        return _TARGET_BUSINESS
    if field_type in {"email", "tel"}:
        return _TARGET_USERNAME
    if tokens.intersection(_USERNAME_IDENTIFIERS):
        return _TARGET_USERNAME
    if tokens.intersection(_LOGIN_IDENTIFIERS):
        return _TARGET_USERNAME
    return _TARGET_NORMAL


def _classify_selector_branch(selector: str) -> str:
    ancestor, target = _target_selector_parts(selector)
    target_class = _classify_identifier_tokens(set(_identifier_tokens(target)))
    if target_class != _TARGET_NORMAL:
        return target_class
    if set(_identifier_tokens(ancestor)).intersection(_LOGIN_ANCESTOR_IDENTIFIERS):
        return _TARGET_AMBIGUOUS_LOGIN
    return _TARGET_NORMAL


def _classify_selector(value: Any) -> tuple[str, bool]:
    branches = _expanded_selector_branches(value)
    classifications = [_classify_selector_branch(branch) for branch in branches]
    has_alternatives = len(branches) > 1
    if not has_alternatives:
        return (classifications[0] if classifications else _TARGET_NORMAL), False
    classification_set = set(classifications)
    if classification_set == {_TARGET_PASSWORD}:
        return _TARGET_PASSWORD, True
    if classification_set == {_TARGET_USERNAME}:
        return _TARGET_USERNAME, True
    if classification_set.intersection({
        _TARGET_PASSWORD, _TARGET_USERNAME, _TARGET_AMBIGUOUS_LOGIN,
    }):
        return _TARGET_AMBIGUOUS_LOGIN, True
    if _TARGET_BUSINESS in classifications:
        return _TARGET_BUSINESS, True
    return _TARGET_NORMAL, True


def _should_redact_fill(evidence: dict[str, Any]) -> bool:
    field_type = str(evidence.get("type") or "").lower()
    field_name = str(evidence.get("name") or "").lower()
    return field_type == "password" or any(
        marker in field_name for marker in (
            "password", "passwd", "pwd", "username", "account", "email", "phone", "mobile"
        )
    )


def _classify_credential_target(
    evidence: dict[str, Any], *, prefer_metadata: bool = False,
) -> str:
    selector_class, selector_has_alternatives = _classify_selector(evidence.get("selector"))
    metadata_tokens = {
        token
        for field in _CREDENTIAL_METADATA_FIELDS
        for token in _identifier_tokens(evidence.get(field))
    }
    metadata_class = _classify_identifier_tokens(
        metadata_tokens,
        field_type=str(evidence.get("type") or "").strip().lower(),
    )
    if prefer_metadata and metadata_class in {_TARGET_PASSWORD, _TARGET_USERNAME}:
        return metadata_class
    if prefer_metadata and metadata_class == _TARGET_BUSINESS:
        if selector_class == _TARGET_PASSWORD:
            return selector_class
        if selector_has_alternatives and selector_class in {
            _TARGET_USERNAME, _TARGET_AMBIGUOUS_LOGIN,
        }:
            return selector_class
        return metadata_class
    if selector_class in {_TARGET_PASSWORD, _TARGET_USERNAME}:
        return selector_class
    if selector_has_alternatives and selector_class == _TARGET_AMBIGUOUS_LOGIN:
        return metadata_class if metadata_class in {_TARGET_PASSWORD, _TARGET_USERNAME} else selector_class
    precedence = {
        _TARGET_NORMAL: 0,
        _TARGET_AMBIGUOUS_LOGIN: 1,
        _TARGET_BUSINESS: 2,
        _TARGET_USERNAME: 3,
        _TARGET_PASSWORD: 4,
    }
    return max((selector_class, metadata_class), key=precedence.__getitem__)


def _safe_selector_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in evidence.items() if key in _SAFE_EVIDENCE_FIELDS}


def _safe_observed_elements(value: Any, *, limit: int) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for element in value[:limit] if isinstance(value, list) else []:
        if not isinstance(element, dict):
            continue
        safe = {
            key: element[key]
            for key in _OBSERVED_ELEMENT_FIELDS
            if key in element
        }
        if str(safe.get("tag") or "").lower() in {"input", "textarea"}:
            safe.pop("text", None)
        result.append(safe)
    return result


def _strip_fill_values(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_fill_values(item)
            for key, item in value.items()
            if not (
                isinstance(key, str)
                and (key.lower() == "value" or key.lower().endswith("_value"))
            )
        }
    if isinstance(value, list):
        return [_strip_fill_values(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_strip_fill_values(item) for item in value)
    return value


def _ambiguous_replay_fill_selector(value: Any) -> bool:
    selector = str(value or "").strip()
    if "\\" in selector:
        return True
    if len(_split_top_level_selector_list(selector)) > 1:
        return True
    return bool(re.search(r":[A-Za-z_-][A-Za-z0-9_-]*\s*\(", selector))


def _unstable_replay_selector(value: str) -> bool:
    selector = str(value or "").strip()
    return bool(
        "nth-of-type(" in selector
        or "nth-child(" in selector
        or ":first-child" in selector
        or ":first-of-type" in selector
        or re.search(r"auto-id-\d+", selector, re.IGNORECASE)
        or re.search(r"#_mail_(?:component|input|link)_\d+_\d+", selector)
        or re.search(r"\d{10,}", selector)
        or re.search(r"#[A-Za-z0-9_\\-]{48,}", selector)
    )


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
    *,
    executed_actions: list[dict[str, Any]] | None = None,
) -> str:
    matches = list(_ORDINAL_TARGET_PATTERN.finditer(str(goal or "")))
    if not matches:
        return ""
    ordinal = _ordinal_number(matches[-1].group("number"))
    if ordinal <= 0:
        return ""
    expected_index = ordinal - 1
    nth_pattern = re.compile(rf">>\s*nth\s*=\s*{expected_index}(?!\d)")
    declared_targets = [
        (index, step)
        for index, step in enumerate(steps, start=1)
        if step.get("ordinal_target") is True
    ]
    if len(declared_targets) != 1:
        return (
            f"目标要求第 {ordinal} 条可见记录；replay_steps 必须且只能将真实目标步骤标记为 "
            f"`ordinal_target: true`，并在该步骤使用 `>> nth={expected_index}`"
        )
    target_index, target_step = declared_targets[0]
    if str(target_step.get("action") or "") not in _ORDINAL_TARGET_ACTIONS:
        return f"replay_steps[{target_index}] 的 ordinal_target 动作不能表达列表目标"
    matching_indexes = [
        index
        for index, step in enumerate(steps, start=1)
        if nth_pattern.search(str(step.get("selector") or ""))
    ]
    if matching_indexes != [target_index]:
        return (
            f"目标要求第 {ordinal} 条可见记录；ordinal_target 步骤必须使用稳定列表选择器加 "
            f"`>> nth={expected_index}`，且其他步骤不能冒充该位置目标"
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
        return "ordinal_target 必须绑定到后续真实采集出口"
    intervening = [
        index + 1
        for index in range(target_offset + 1, exit_offset)
        if str(steps[index].get("action") or "") in _ORDINAL_SELECTION_ACTIONS
    ]
    if intervening:
        return "ordinal_target 后存在未绑定的再次选择，无法证明采集结果来自第 N 条记录"
    if executed_actions is not None:
        target_signature = (
            str(target_step.get("action") or ""),
            str(target_step.get("selector") or ""),
            str(target_step.get("frame_selector") or ""),
        )
        executed_target_offsets = [
            index
            for index, item in enumerate(executed_actions)
            if (
                str(item.get("action") or ""),
                str(item.get("selector") or ""),
                str(item.get("frame_selector") or ""),
            ) == target_signature
        ]
        if not executed_target_offsets:
            return "ordinal_target 必须与本轮浏览器中真实成功执行的第 N 条动作一致"
        executed_target_offset = executed_target_offsets[-1]
        executed_exit_offset = next(
            (
                index
                for index in range(executed_target_offset, len(executed_actions))
                if str(executed_actions[index].get("action") or "")
                in _COLLECTION_EXIT_ACTIONS
            ),
            -1,
        )
        if executed_exit_offset < 0:
            return "ordinal_target 尚未被本轮成功采集动作消费"
        if any(
            str(executed_actions[index].get("action") or "")
            in _ORDINAL_SELECTION_ACTIONS
            for index in range(executed_target_offset + 1, executed_exit_offset)
        ):
            return "ordinal_target 后的真实轨迹发生再次选择，采集结果未绑定第 N 条记录"
    return ""


def _account_specific_replay_url(url: str, *, allow_entry_url: bool) -> bool:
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
    return bool(
        path_parts
        and re.fullmatch(r"[A-Za-z0-9_=\-]{12,}", path_parts[-1])
    )


def _validate_replay_steps(steps: list[dict[str, Any]]) -> str:
    has_login = False
    navigate_count = 0
    for index, step in enumerate(steps, start=1):
        if "params" in step:
            return f"replay_steps[{index}] 必须直接写 action 参数，不得嵌套 params"
        action = str(step.get("action") or "").strip()
        if action not in _REPLAY_ACTIONS:
            return f"replay_steps[{index}] 包含不可重放动作 {action or '<empty>'}"
        if action == "navigate":
            navigate_count += 1
            if _account_specific_replay_url(
                str(step.get("url") or ""),
                allow_entry_url=navigate_count == 1,
            ):
                return (
                    f"replay_steps[{index}] 包含账号或会话专属 URL；"
                    "请改用 navigate_to_href 加稳定链接选择器"
                )
        for field in (
            "selector", "frame_selector", "username_selector", "password_selector",
            "submit_selector", "post_login_wait_selector",
        ):
            if _unstable_replay_selector(str(step.get(field) or "")):
                return (
                    f"replay_steps[{index}] 的 {field} 不稳定；请改用 name、aria-label、"
                    "role、data-testid 或稳定可见文字"
                )
        if action == "login_if_needed":
            has_login = True
            required = {"username_selector", "password_selector", "submit_selector"}
            if any(not str(step.get(field) or "").strip() for field in required):
                return f"replay_steps[{index}] login_if_needed 缺少登录选择器"
            if step.get("username_value") or step.get("password_value"):
                return f"replay_steps[{index}] 不得包含明文账号密码"
            if step.get("username_value_from") not in {None, "params.login_username"}:
                return f"replay_steps[{index}] 用户名必须来自 params.login_username"
            if step.get("password_value_from") not in {None, "params.login_password"}:
                return f"replay_steps[{index}] 密码必须来自 params.login_password"
            if not str(step.get("post_login_wait_selector") or "").strip():
                return f"replay_steps[{index}] login_if_needed 必须提供 post_login_wait_selector"
        if action == "fill":
            value = step.get("value")
            if value is not None and str(value) and _ambiguous_replay_fill_selector(
                step.get("selector")
            ):
                return (
                    "replay_steps fill 必须使用无转义、无函数伪类、单一、稳定、"
                    "无歧义的目标 selector；"
                    "请由 Agent 改写 selector"
                )
            classification = _classify_credential_target(step)
            if value is not None and str(value) and classification in {
                _TARGET_USERNAME, _TARGET_PASSWORD, _TARGET_AMBIGUOUS_LOGIN,
            }:
                return "replay_steps 不得用 fill 写入明文登录凭据，请合并为 login_if_needed"
        if action == "parse_table":
            if str(step.get("selector") or "").strip():
                if not isinstance(step.get("field_map"), dict) or not step.get("field_map"):
                    return f"replay_steps[{index}] DOM parse_table 缺少 field_map"
            elif (
                step.get("source") != "last_download"
                or step.get("format") not in {"csv", "xlsx"}
            ):
                return (
                    f"replay_steps[{index}] parse_table 必须提供 selector+field_map，"
                    "或 source=last_download+format"
                )
        if action == "paginate_capture_json" and (
            not str(step.get("capture_url_contains") or "").strip()
            or not isinstance(step.get("field_map"), dict)
            or not step.get("field_map")
        ):
            return f"replay_steps[{index}] paginate_capture_json 缺少接口特征或 field_map"
    return ""


def _validate_result_contract_fields(contract: dict[str, Any], output_mode: str) -> str:
    fields = contract.get("fields")
    if output_mode == "file" and (fields is None or fields == []):
        fields = [
            {"name": "file_name"},
            {"name": "biz_date"},
            {"name": "file_size"},
        ]
    if not isinstance(fields, list) or not fields:
        return "record result contract fields must be a non-empty list"

    field_names: set[str] = set()
    for field in fields:
        if not isinstance(field, dict) or not str(field.get("name") or "").strip():
            return "each result field must be an object with a non-empty name"
        field_names.add(str(field["name"]).strip())

    date_field = str(
        contract.get("date_field") or ("biz_date" if output_mode == "file" else "")
    ).strip()
    amount_field = str(
        contract.get("amount_field") or ("file_size" if output_mode == "file" else "")
    ).strip()
    if date_field not in field_names or amount_field not in field_names:
        return "date_field and amount_field must reference declared result fields"
    return ""


def _validate_collection_exit(
    output_mode: str,
    replay_steps: list[dict[str, Any]],
    successful_actions: list[dict[str, Any]],
) -> str:
    expected = (
        {"parse_table", "paginate_capture_json"}
        if output_mode == "records"
        else {
            "download",
            "download_history_file",
            "download_qianniu_export_report",
            "download_bill_summary_detail_files",
        }
    )
    replay_exits = [
        step for step in replay_steps
        if str(step.get("action") or "") in expected
    ]
    if not replay_exits:
        required = "parse_table or paginate_capture_json" if output_mode == "records" else "download"
        return f"replay_steps must contain a {required} collection exit"
    if not any(
        successful.get("collection_signature")
        == _collection_exit_signature(replay_exit)
        for replay_exit in replay_exits
        for successful in successful_actions
    ):
        required = ", ".join(sorted({
            str(step.get("action") or "") for step in replay_exits
        }))
        return (
            f"before preview, actually execute a matching {required} action with the same "
            "selector, frame and collection mapping; declaring different parameters in "
            "replay_steps is not sufficient"
        )
    return ""


class BrowserActionToolServer:
    SERVER_NAME = "browser_authoring"
    TOOL_NAMES = (
        "observe_page",
        "navigate",
        "click",
        "fill",
        "press",
        "wait_for",
        "download",
        "finish_exploration",
        "playbook_action",
        "preview_collection_result",
    )

    def __init__(
        self,
        *,
        session: AuthoringBrowserSession,
        run_sync: AsyncCall | None = None,
        on_trace: TraceCall | None = None,
        on_result: ResultCall | None = None,
        on_credential: CredentialCall | None = None,
        on_secret: SecretCall | None = None,
        redact_output: RedactCall | None = None,
        goal_provider: GoalCall | None = None,
    ) -> None:
        self.session = session
        self._run_sync = run_sync or self._default_run_sync
        self._on_trace = on_trace
        self._on_result = on_result
        self._on_credential = on_credential
        self._on_secret = on_secret
        self._redact_output = redact_output or (lambda value: value)
        self._goal_provider = goal_provider or (lambda: "")
        self.finished_summary = ""
        self._successful_actions: list[dict[str, Any]] = []

    @staticmethod
    async def _default_run_sync(call: Callable[[], Any]) -> Any:
        return await asyncio.to_thread(call)

    async def observe_page(self) -> dict[str, Any]:
        observed = await self._run_sync(self.session.observe_page)
        compact_frames = []
        for frame in list(observed.get("frames") or [])[:20]:
            if not isinstance(frame, dict):
                continue
            compact_frames.append({
                "frame_selector": frame.get("frame_selector"),
                "url": frame.get("url"),
                "name": frame.get("name"),
                "visible_text": str(frame.get("visible_text") or "")[:4000],
                "interactive_elements": _safe_observed_elements(
                    frame.get("interactive_elements"), limit=100,
                ),
            })
        return self._redact_output({
            "url": observed.get("url"),
            "title": observed.get("title"),
            "visible_text": str(observed.get("visible_text") or "")[:8000],
            "interactive_elements": _safe_observed_elements(
                observed.get("interactive_elements"), limit=200,
            ),
            "frames": compact_frames,
        })

    async def navigate(self, *, url: str, timeout_ms: int = 30000) -> dict[str, Any]:
        if urlparse(str(url or "")).scheme.lower() not in {"http", "https"}:
            return {"success": False, "error": "navigate only supports http and https URLs"}
        return await self._execute("navigate", url=url, timeout_ms=timeout_ms)

    async def click(self, *, selector: str, frame_selector: str = "", timeout_ms: int = 30000) -> dict[str, Any]:
        payload = {"selector": selector, "timeout_ms": timeout_ms}
        if frame_selector:
            payload["frame_selector"] = frame_selector
        return await self._execute("click", **payload)

    async def fill(
        self, *, selector: str, value: str, frame_selector: str = "", timeout_ms: int = 30000
    ) -> dict[str, Any]:
        payload = {"selector": selector, "value": value, "timeout_ms": timeout_ms}
        if frame_selector:
            payload["frame_selector"] = frame_selector
        return await self._execute("fill", **payload)

    async def press(
        self, *, selector: str, key: str, frame_selector: str = "", timeout_ms: int = 30000
    ) -> dict[str, Any]:
        payload = {"selector": selector, "key": key, "timeout_ms": timeout_ms}
        if frame_selector:
            payload["frame_selector"] = frame_selector
        return await self._execute("press", **payload)

    async def wait_for(self, *, selector: str, frame_selector: str = "", timeout_ms: int = 30000) -> dict[str, Any]:
        payload = {"selector": selector, "timeout_ms": timeout_ms}
        if frame_selector:
            payload["frame_selector"] = frame_selector
        return await self._execute("wait_for", **payload)

    async def download(
        self,
        *,
        selector: str,
        frame_selector: str = "",
        timeout_ms: int = 30000,
        download_timeout_ms: int = 600000,
    ) -> dict[str, Any]:
        payload = {
            "selector": selector,
            "timeout_ms": timeout_ms,
            "download_timeout_ms": download_timeout_ms,
        }
        if frame_selector:
            payload["frame_selector"] = frame_selector
        return await self._execute("download", **payload)

    async def finish_exploration(self, *, summary: str) -> dict[str, Any]:
        self.finished_summary = str(summary or "").strip()
        if not self.finished_summary:
            return {"success": False, "error": "summary is required"}
        return {"success": True, "summary": self.finished_summary}

    async def playbook_action(self, *, action: str, input_json: str = "{}") -> dict[str, Any]:
        try:
            payload = json.loads(input_json or "{}")
        except json.JSONDecodeError as exc:
            return {"success": False, "error": f"invalid input_json: {exc}"}
        if not isinstance(payload, dict):
            return {"success": False, "error": "input_json must decode to an object"}
        return await self._execute(str(action or "").strip(), **payload)

    async def preview_collection_result(self, *, result_contract_json: str, summary: str = "") -> dict[str, Any]:
        try:
            contract = json.loads(result_contract_json or "{}")
        except json.JSONDecodeError as exc:
            return {"success": False, "error": f"invalid result_contract_json: {exc}"}
        if not isinstance(contract, dict):
            return {"success": False, "error": "result contract must be an object"}
        output_mode = str(contract.get("output_mode") or "records").strip().lower()
        if output_mode not in {"records", "file"}:
            return {"success": False, "error": "result contract output_mode must be records or file"}
        fields_error = _validate_result_contract_fields(contract, output_mode)
        if fields_error:
            return {"success": False, "error": fields_error}
        replay_steps = contract.get("replay_steps")
        if (
            not isinstance(replay_steps, list)
            or not replay_steps
            or not all(isinstance(step, dict) for step in replay_steps)
        ):
            return {"success": False, "error": "replay_steps must be a non-empty action list"}
        replay_error = _validate_replay_steps(replay_steps)
        if replay_error:
            return {"success": False, "error": replay_error}
        ordinal_error = _validate_ordinal_replay_target(
            self._goal_provider(),
            replay_steps,
            executed_actions=self._successful_actions,
        )
        if ordinal_error:
            return {"success": False, "error": ordinal_error}
        exit_error = _validate_collection_exit(
            output_mode,
            replay_steps,
            self._successful_actions,
        )
        if exit_error:
            return {"success": False, "error": exit_error}
        payload = self._redact_output({
            "result_contract": contract,
            "summary": str(summary or "").strip(),
        })
        if self._on_result is not None:
            await self._on_result(payload)
        return {"success": True, **payload}

    async def _execute(self, action: str, **input_data: Any) -> dict[str, Any]:
        before = await self._run_sync(self.session.state_summary)
        selector = str(input_data.get("selector") or "")
        frame_selector = str(input_data.get("frame_selector") or "")
        evidence_call = (
            partial(self.session.selector_evidence, selector, frame_selector=frame_selector)
            if frame_selector else partial(self.session.selector_evidence, selector)
        )
        evidence = await self._run_sync(evidence_call) if selector else {}
        classification_evidence = dict(evidence)
        classification_evidence["selector"] = selector
        safe_input = dict(input_data)
        safe_evidence = evidence
        sensitive = False
        classification = (
            _classify_credential_target(classification_evidence, prefer_metadata=True)
            if action == "fill"
            else _TARGET_NORMAL
        )
        credential_field = None
        if classification == _TARGET_USERNAME:
            credential_field = "login_username"
        elif classification == _TARGET_PASSWORD:
            credential_field = "login_password"
        credential_value: str | None = None
        if action == "fill":
            sensitive = _should_redact_fill(evidence) or classification != _TARGET_NORMAL
            safe_input.pop("value", None)
            safe_evidence = _safe_selector_evidence(evidence)
            if sensitive:
                safe_input["sensitive"] = True
                if credential_field is not None:
                    safe_input["credential_field"] = credential_field.removeprefix("login_")
            if credential_field is not None:
                credential_value = str(input_data.get("value") or "")
            if sensitive and self._on_secret is not None:
                try:
                    await self._on_secret(str(input_data.get("value") or ""))
                except Exception:
                    pass
        try:
            result = await self._run_sync(partial(self.session.execute_action, action, **input_data))
        except Exception:
            result = None
            outcome = "failed"
            raise
        else:
            outcome = "success"
            successful_action = {
                "action": action,
                "selector": str(input_data.get("selector") or ""),
                "frame_selector": str(input_data.get("frame_selector") or ""),
            }
            if action in _COLLECTION_EXIT_ACTIONS:
                successful_action["collection_signature"] = _collection_exit_signature({
                    "action": action,
                    **input_data,
                })
            self._successful_actions.append(successful_action)
            if len(self._successful_actions) > 500:
                del self._successful_actions[:-500]
            if credential_field is not None and self._on_credential is not None:
                try:
                    await self._on_credential(credential_field, credential_value or "")
                except Exception:
                    # Credential retention is best-effort and cannot change a successful browser action.
                    pass
            if action == "fill":
                result = _strip_fill_values(result)
        finally:
            after = await self._run_sync(self.session.state_summary)
            if self._on_trace is not None:
                await self._on_trace({
                    "actor": "agent", "action": action, "action_input": safe_input,
                    "selector_evidence": safe_evidence, "before_state": before,
                    "after_state": after, "outcome": outcome,
                })
        return self._redact_output(result)

    def allowed_tool_names(self) -> tuple[str, ...]:
        return tuple(f"mcp__{self.SERVER_NAME}__{name}" for name in self.TOOL_NAMES)

    def sdk_mcp_servers(self) -> dict[str, Any]:
        try:
            from claude_agent_sdk import create_sdk_mcp_server, tool
        except ImportError as exc:
            raise RuntimeError("claude-agent-sdk is required for authoring tools") from exc

        def result(value: dict[str, Any]) -> dict[str, Any]:
            return {
                "content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]
            }

        @tool("observe_page", "Observe the current page DOM, visible text, controls and screenshot.", {})
        async def observe_page_tool(_args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.observe_page())

        @tool("navigate", "Navigate to an HTTP or HTTPS URL.", {"url": str, "timeout_ms": int})
        async def navigate_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.navigate(**args))

        @tool("click", "Click an element. Set frame_selector when the element is inside an iframe.", {"selector": str, "frame_selector": str, "timeout_ms": int})
        async def click_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.click(**args))

        @tool("fill", "Fill an input. Set frame_selector when the input is inside an iframe.", {"selector": str, "value": str, "frame_selector": str, "timeout_ms": int})
        async def fill_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.fill(**args))

        @tool("press", "Press a keyboard key on an element, for example Enter on a search input. Set frame_selector for iframe elements.", {"selector": str, "key": str, "frame_selector": str, "timeout_ms": int})
        async def press_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.press(**args))

        @tool("wait_for", "Wait for an element. Set frame_selector when it is inside an iframe.", {"selector": str, "frame_selector": str, "timeout_ms": int})
        async def wait_for_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.wait_for(**args))

        @tool("download", "Click a control that starts a file download and wait until the file is saved. Use this instead of click for download buttons or links. Set frame_selector when the control is inside an iframe.", {"selector": str, "frame_selector": str, "timeout_ms": int, "download_timeout_ms": int})
        async def download_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.download(**args))

        @tool("finish_exploration", "Finish only after the requested visible result exists.", {"summary": str})
        async def finish_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.finish_exploration(**args))

        @tool("playbook_action", "Execute one deterministic Playbook action. To collect a visible HTML table, use action=parse_table with input_json containing selector and field_map (output field name to visible column header). To capture XHR/JSON, use paginate_capture_json. A record template must successfully execute one of these actions before preview.", {"action": str, "input_json": str})
        async def playbook_action_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.playbook_action(**args))

        @tool("preview_collection_result", "Submit the discovered result for administrator confirmation. For downloaded-file-only tasks use output_mode=file; record tasks use output_mode=records and fields.", {"result_contract_json": str, "summary": str})
        async def preview_result_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.preview_collection_result(**args))

        server = create_sdk_mcp_server(
            name=self.SERVER_NAME,
            version="1.0.0",
            tools=[
                observe_page_tool,
                navigate_tool,
                click_tool,
                fill_tool,
                press_tool,
                wait_for_tool,
                download_tool,
                finish_tool,
                playbook_action_tool,
                preview_result_tool,
            ],
        )
        return {self.SERVER_NAME: server}
