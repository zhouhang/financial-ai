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
HumanTakeoverCall = Callable[[str], Awaitable[None]]
RedactCall = Callable[[Any], Any]
GoalCall = Callable[[], str]
HumanControlProvider = Callable[[], bool]


def _sdk_tool_result(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
        "is_error": value.get("success") is False,
    }


def _sdk_input_schema(
    *,
    required: dict[str, str] | None = None,
    optional: dict[str, str] | None = None,
) -> dict[str, Any]:
    required_fields = dict(required or {})
    optional_fields = dict(optional or {})
    return {
        "type": "object",
        "properties": {
            name: {"type": field_type}
            for name, field_type in {**required_fields, **optional_fields}.items()
        },
        "required": list(required_fields),
        "additionalProperties": False,
    }


def _safe_trace_state(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    state = dict(value)
    url = str(state.get("url") or "").strip()
    parsed = urlparse(url)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        state["url"] = parsed._replace(query="", fragment="").geturl()
    return state


_REPLAY_ACTIONS = {
    "navigate", "navigate_to_href", "login_if_needed", "click", "click_if_present", "fill", "press",
    "wait_for", "wait_ms", "download", "save_current_document", "ensure_page_ready", "parse_table",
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


def _bare_container_text_selector(value: str) -> bool:
    selector = str(value or "").strip()
    return bool(re.fullmatch(
        r"(?:div|section|main|body|\*):has-text\((?:\"(?:\\.|[^\"])*\"|'(?:\\.|[^'])*')\)"
        r"(?::visible)?(?:\s*>>\s*nth=\d+)?",
        selector,
        flags=re.IGNORECASE,
    ))


def _validate_container_text_selectors(steps: list[dict[str, Any]]) -> str:
    for index, step in enumerate(steps, start=1):
        for field in (
            "selector", "frame_selector", "username_selector", "password_selector",
            "username_submit_selector", "submit_selector", "post_login_wait_selector",
        ):
            if _bare_container_text_selector(str(step.get(field) or "")):
                return (
                    f"replay_steps[{index}] 的 {field} 使用裸容器 :has-text，"
                    "会优先命中整页祖先节点；请加 role、稳定属性或类名限定，"
                    "也可使用 text=文字命中最小文本节点"
                )
    return ""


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


def _selector_matches_successful_action(
    step: dict[str, Any],
    executed: dict[str, Any],
) -> bool:
    action = str(step.get("action") or "")
    executed_action = str(executed.get("action") or "")
    allowed_actions = {
        "click": {"click"},
        "click_if_present": {"click", "click_if_present"},
        "navigate_to_href": {"click", "navigate_to_href"},
        "press": {"press"},
    }.get(action, {action})
    if executed_action not in allowed_actions:
        return False
    if not _frame_selector_matches(
        step.get("frame_selector"), executed.get("frame_selector"),
    ):
        return False
    if action == "press" and str(step.get("key") or "") != str(executed.get("key") or ""):
        return False
    selector = str(step.get("selector") or "").strip()
    executed_selector = str(executed.get("selector") or "").strip()
    if selector == executed_selector:
        return True
    evidence = executed.get("selector_evidence") if isinstance(executed.get("selector_evidence"), dict) else {}
    semantic_text = _normalized_selector_text(_selector_text(selector))
    evidence_text = _normalized_selector_text(evidence.get("text"))
    if len(semantic_text) < 2 or semantic_text not in evidence_text:
        return False
    role_match = re.search(r"\[role=(?:\"([^\"]+)\"|'([^']+)')\]", selector)
    if role_match and str(evidence.get("role") or "") != str(role_match.group(1) or role_match.group(2) or ""):
        return False
    tag_match = re.match(r"([a-z][a-z0-9-]*)", selector, flags=re.IGNORECASE)
    return not tag_match or str(evidence.get("tag") or "").lower() == tag_match.group(1).lower()


def _validate_replay_action_grounding(
    steps: list[dict[str, Any]],
    executed_actions: list[dict[str, Any]],
) -> str:
    cursor = 0
    grounded_actions = {"click", "click_if_present", "navigate_to_href", "press"}
    for index, step in enumerate(steps, start=1):
        action = str(step.get("action") or "")
        if action not in grounded_actions:
            continue
        match_index = next(
            (
                offset for offset in range(cursor, len(executed_actions))
                if _selector_matches_successful_action(step, executed_actions[offset])
            ),
            -1,
        )
        if match_index < 0:
            return (
                f"replay_steps[{index}] 的 {action} 未按顺序对应本轮真实成功动作；"
                "不得在候选中补写未成功执行的点击、按键或链接导航"
            )
        cursor = match_index + 1
    return ""


def _normalize_replay_entry(
    contract: dict[str, Any],
    executed_actions: list[dict[str, Any]],
) -> None:
    replay_steps = contract.get("replay_steps")
    if not isinstance(replay_steps, list) or not all(
        isinstance(step, dict) for step in replay_steps
    ):
        return
    entry_url = next(
        (
            str(action.get("url") or "").strip()
            for action in executed_actions
            if str(action.get("action") or "") == "navigate"
            and str(action.get("url") or "").strip()
        ),
        "",
    )
    if not entry_url:
        return
    steps = [dict(step) for step in replay_steps]
    if steps and str(steps[0].get("action") or "") == "navigate":
        steps[0]["url"] = entry_url
    elif (
        steps
        and str(steps[0].get("action") or "") == "navigate_to_href"
        and not str(steps[0].get("selector") or "").strip()
    ):
        steps[0] = {"action": "navigate", "url": entry_url}
    else:
        steps.insert(0, {"action": "navigate", "url": entry_url})
    for index, step in enumerate(steps):
        if (
            str(step.get("action") or "") != "login_if_needed"
            or str(step.get("post_login_wait_selector") or "").strip()
        ):
            continue
        post_login_selector = next(
            (
                str(candidate.get("selector") or "").strip()
                for candidate in steps[index + 1:]
                if str(candidate.get("selector") or "").strip()
                and not str(candidate.get("frame_selector") or "").strip()
            ),
            "",
        )
        if post_login_selector:
            step["post_login_wait_selector"] = post_login_selector
    contract["replay_steps"] = steps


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
            "username_submit_selector", "submit_selector", "post_login_wait_selector",
        ):
            selector = str(step.get(field) or "")
            if _unstable_replay_selector(selector):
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
            "save_current_document",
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
        "save_current_document",
        "request_human_takeover",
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
        on_human_takeover: HumanTakeoverCall | None = None,
        redact_output: RedactCall | None = None,
        goal_provider: GoalCall | None = None,
        successful_actions: list[dict[str, Any]] | None = None,
        human_control_provider: HumanControlProvider | None = None,
    ) -> None:
        self.session = session
        self._run_sync = run_sync or self._default_run_sync
        self._on_trace = on_trace
        self._on_result = on_result
        self._on_credential = on_credential
        self._on_secret = on_secret
        self._on_human_takeover = on_human_takeover
        self._redact_output = redact_output or (lambda value: value)
        self._goal_provider = goal_provider or (lambda: "")
        self._human_control_provider = human_control_provider or (lambda: False)
        self.finished_summary = ""
        self._result_submitted = False
        self._successful_actions = (
            successful_actions if successful_actions is not None else []
        )

    @staticmethod
    async def _default_run_sync(call: Callable[[], Any]) -> Any:
        return await asyncio.to_thread(call)

    async def observe_page(self) -> dict[str, Any]:
        blocked = self._human_control_block()
        if blocked is not None:
            return blocked
        handoff = await self._challenge_handoff()
        if handoff is not None:
            return handoff
        observed = await self._run_sync(self.session.observe_page)
        handoff = await self._challenge_handoff()
        if handoff is not None:
            return handoff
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

    async def save_current_document(self, *, timeout_ms: int = 30000) -> dict[str, Any]:
        return await self._execute("save_current_document", timeout_ms=timeout_ms)

    async def request_human_takeover(self, *, reason: str) -> dict[str, Any]:
        reason = str(reason or "").strip()
        if not reason:
            return {"success": False, "error": "human takeover reason is required"}
        if self._human_control_provider():
            return {
                "success": True,
                "status": "human_control",
                "reason": reason,
            }
        if self._on_human_takeover is not None:
            await self._on_human_takeover(reason)
        return self._redact_output({
            "success": True,
            "status": "human_control",
            "reason": reason,
        })

    async def finish_exploration(self, *, summary: str) -> dict[str, Any]:
        blocked = self._human_control_block()
        if blocked is not None:
            return blocked
        self.finished_summary = str(summary or "").strip()
        if not self.finished_summary:
            return {"success": False, "error": "summary is required"}
        if not self._result_submitted:
            return {
                "success": False,
                "error": "preview_collection_result must succeed before finish_exploration",
            }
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
        blocked = self._human_control_block()
        if blocked is not None:
            return blocked
        try:
            contract = json.loads(result_contract_json or "{}")
        except json.JSONDecodeError as exc:
            return {"success": False, "error": f"invalid result_contract_json: {exc}"}
        if not isinstance(contract, dict):
            return {"success": False, "error": "result contract must be an object"}
        _normalize_replay_entry(contract, self._successful_actions)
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
        selector_error = _validate_container_text_selectors(replay_steps)
        if selector_error:
            return {"success": False, "error": selector_error}
        grounding_error = _validate_replay_action_grounding(
            replay_steps,
            self._successful_actions,
        )
        if grounding_error:
            return {"success": False, "error": grounding_error}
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
        self._result_submitted = True
        return {"success": True, **payload}

    async def _execute(self, action: str, **input_data: Any) -> dict[str, Any]:
        blocked = self._human_control_block()
        if blocked is not None:
            return blocked
        handoff = await self._challenge_handoff()
        if handoff is not None:
            return handoff
        before = self._redact_output(
            _safe_trace_state(await self._run_sync(self.session.state_summary))
        )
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
        handoff = None
        try:
            result = await self._run_sync(partial(self.session.execute_action, action, **input_data))
        except Exception:
            result = None
            outcome = "failed"
            handoff = await self._challenge_handoff()
            if handoff is None:
                raise
            result = handoff
        else:
            outcome = "success"
            successful_action = {
                "action": action,
                "selector": str(input_data.get("selector") or ""),
                "frame_selector": str(input_data.get("frame_selector") or ""),
                "key": str(input_data.get("key") or ""),
                "url": str(input_data.get("url") or ""),
                "selector_evidence": dict(evidence),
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
            handoff = await self._challenge_handoff()
            if handoff is not None:
                result = handoff
        finally:
            after = self._redact_output(
                _safe_trace_state(await self._run_sync(self.session.state_summary))
            )
            if self._on_trace is not None:
                await self._on_trace({
                    "actor": "agent", "action": action, "action_input": safe_input,
                    "selector_evidence": safe_evidence, "before_state": before,
                    "after_state": after, "outcome": outcome,
                })
        return self._redact_output(result)

    async def _challenge_handoff(self) -> dict[str, Any] | None:
        detect_challenge = getattr(self.session, "detect_challenge", None)
        if not callable(detect_challenge):
            return None
        challenge_type = str(
            await self._run_sync(detect_challenge)
            or ""
        ).strip()
        if not challenge_type:
            return None
        if self._on_human_takeover is not None:
            await self._on_human_takeover(challenge_type)
        return {
            "success": False,
            "error": "security challenge requires human takeover",
            "status": "human_control",
            "challenge_type": challenge_type,
        }

    def _human_control_block(self) -> dict[str, Any] | None:
        if not self._human_control_provider():
            return None
        return {
            "success": False,
            "error": "human takeover active",
            "status": "human_control",
        }

    def allowed_tool_names(self) -> tuple[str, ...]:
        return tuple(f"mcp__{self.SERVER_NAME}__{name}" for name in self.TOOL_NAMES)

    def sdk_mcp_servers(self) -> dict[str, Any]:
        try:
            from claude_agent_sdk import create_sdk_mcp_server, tool
        except ImportError as exc:
            raise RuntimeError("claude-agent-sdk is required for authoring tools") from exc

        @tool("observe_page", "Observe the current page DOM, visible text, controls and screenshot.", {})
        async def observe_page_tool(_args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.observe_page())

        @tool(
            "navigate",
            "Navigate to an HTTP or HTTPS URL.",
            _sdk_input_schema(
                required={"url": "string"},
                optional={"timeout_ms": "integer"},
            ),
        )
        async def navigate_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.navigate(**args))

        @tool(
            "click",
            "Click an element. Set frame_selector when the element is inside an iframe.",
            _sdk_input_schema(
                required={"selector": "string"},
                optional={
                    "frame_selector": "string",
                    "timeout_ms": "integer",
                },
            ),
        )
        async def click_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.click(**args))

        @tool(
            "fill",
            "Fill an input. Set frame_selector when the input is inside an iframe.",
            _sdk_input_schema(
                required={"selector": "string", "value": "string"},
                optional={
                    "frame_selector": "string",
                    "timeout_ms": "integer",
                },
            ),
        )
        async def fill_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.fill(**args))

        @tool(
            "press",
            "Press a browser key on an element. Set frame_selector for iframe elements.",
            _sdk_input_schema(
                required={"selector": "string", "key": "string"},
                optional={
                    "frame_selector": "string",
                    "timeout_ms": "integer",
                },
            ),
        )
        async def press_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.press(**args))

        @tool(
            "wait_for",
            "Wait for an element. Set frame_selector when it is inside an iframe.",
            _sdk_input_schema(
                required={"selector": "string"},
                optional={
                    "frame_selector": "string",
                    "timeout_ms": "integer",
                },
            ),
        )
        async def wait_for_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.wait_for(**args))

        @tool(
            "download",
            "Click a download control and wait until the file is saved.",
            _sdk_input_schema(
                required={"selector": "string"},
                optional={
                    "frame_selector": "string",
                    "timeout_ms": "integer",
                    "download_timeout_ms": "integer",
                },
            ),
        )
        async def download_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.download(**args))

        @tool(
            "save_current_document",
            "Save the current HTTP/HTTPS document with the active browser session.",
            _sdk_input_schema(optional={"timeout_ms": "integer"}),
        )
        async def save_current_document_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.save_current_document(**args))

        @tool("request_human_takeover", "Stop browser actions and give the live browser to the administrator when CAPTCHA, SMS/OTP, QR confirmation, risk verification, or another non-automatable security check is required.", {"reason": str})
        async def request_human_takeover_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.request_human_takeover(**args))

        @tool("finish_exploration", "Finish only after the requested visible result exists.", {"summary": str})
        async def finish_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.finish_exploration(**args))

        @tool(
            "playbook_action",
            "Execute one deterministic Playbook action.",
            _sdk_input_schema(
                required={"action": "string"},
                optional={"input_json": "string"},
            ),
        )
        async def playbook_action_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.playbook_action(**args))

        @tool(
            "preview_collection_result",
            "Submit the discovered result for administrator confirmation.",
            _sdk_input_schema(
                required={"result_contract_json": "string"},
                optional={"summary": "string"},
            ),
        )
        async def preview_result_tool(args: dict[str, Any]) -> dict[str, Any]:
            return _sdk_tool_result(await self.preview_collection_result(**args))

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
                save_current_document_tool,
                request_human_takeover_tool,
                finish_tool,
                playbook_action_tool,
                preview_result_tool,
            ],
        )
        return {self.SERVER_NAME: server}
