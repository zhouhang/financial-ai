from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any
from urllib.parse import urlparse

from finance_browser_agent.authoring.browser_session import AuthoringBrowserSession


AsyncCall = Callable[[Callable[[], Any]], Awaitable[Any]]
TraceCall = Callable[[dict[str, Any]], Awaitable[None]]
ResultCall = Callable[[dict[str, Any]], Awaitable[None]]
CredentialCall = Callable[[str, str], Awaitable[None]]

_REPLAY_ACTIONS = {
    "navigate", "navigate_to_href", "login_if_needed", "click", "click_if_present", "fill", "press",
    "wait_for", "wait_ms", "download", "ensure_page_ready", "parse_table",
    "paginate_capture_json",
}

_CREDENTIAL_IDENTIFIER_FIELDS = (
    "selector", "name", "id", "autocomplete", "placeholder", "aria-label", "aria_label",
    "accessible_name",
)
_SAFE_EVIDENCE_FIELDS = {
    "selector", "frame_selector", "tag", "id", "test_id", "name", "role", "accessible_name",
    "aria-label", "aria_label", "placeholder", "type", "autocomplete",
}
_PASSWORD_IDENTIFIERS = {"password", "passwd", "pwd"}
_DIRECT_USERNAME_IDENTIFIERS = {"username"}
_LOGIN_CONTEXT_IDENTIFIERS = {"login", "signin", "signon"}
_LOGIN_TARGET_IDENTIFIERS = {"id", "user", "account", "email", "mobile", "phone"}
_STANDALONE_USERNAME_IDENTIFIERS = {"account", "email", "mobile", "phone"}
_BUSINESS_CONTEXT_IDENTIFIERS = {
    "passenger", "billing", "shipping", "recipient", "contact", "notification",
}


def _identifier_tokens(value: Any) -> tuple[str, ...]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(value or "").strip())
    return tuple(token for token in re.split(r"[^a-z0-9]+", text.lower()) if token)


def _target_compound_selector(value: Any) -> str:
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
    return selector[target_start:].strip() or selector


def _should_redact_fill(evidence: dict[str, Any]) -> bool:
    field_type = str(evidence.get("type") or "").lower()
    field_name = str(evidence.get("name") or "").lower()
    return field_type == "password" or any(
        marker in field_name for marker in (
            "password", "passwd", "pwd", "username", "account", "email", "phone", "mobile"
        )
    )


def _credential_field(evidence: dict[str, Any]) -> str | None:
    if str(evidence.get("type") or "").strip().lower() == "password":
        return "login_password"

    identifiers = [
        _target_compound_selector(evidence.get(field))
        if field == "selector"
        else evidence.get(field)
        for field in _CREDENTIAL_IDENTIFIER_FIELDS
    ]
    if any(_PASSWORD_IDENTIFIERS.intersection(_identifier_tokens(value)) for value in identifiers):
        return "login_password"

    tokens = {
        token
        for value in identifiers
        for token in _identifier_tokens(value)
    }
    if tokens.intersection(_DIRECT_USERNAME_IDENTIFIERS):
        return "login_username"
    if (
        tokens.intersection(_LOGIN_CONTEXT_IDENTIFIERS)
        and tokens.intersection(_LOGIN_TARGET_IDENTIFIERS)
    ):
        return "login_username"
    if tokens.intersection(_BUSINESS_CONTEXT_IDENTIFIERS):
        return None
    if (
        tokens.intersection(_STANDALONE_USERNAME_IDENTIFIERS)
    ):
        return "login_username"
    return None


def _safe_selector_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in evidence.items() if key in _SAFE_EVIDENCE_FIELDS}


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


def _validate_replay_steps(steps: list[dict[str, Any]]) -> str:
    has_login = False
    for index, step in enumerate(steps, start=1):
        if "params" in step:
            return f"replay_steps[{index}] 必须直接写 action 参数，不得嵌套 params"
        action = str(step.get("action") or "").strip()
        if action not in _REPLAY_ACTIONS:
            return f"replay_steps[{index}] 包含不可重放动作 {action or '<empty>'}"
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
            if value is not None and str(value) and _credential_field(step) is not None:
                return "replay_steps 不得用 fill 写入明文登录凭据，请合并为 login_if_needed"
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
    ) -> None:
        self.session = session
        self._run_sync = run_sync or self._default_run_sync
        self._on_trace = on_trace
        self._on_result = on_result
        self._on_credential = on_credential
        self.finished_summary = ""

    @staticmethod
    async def _default_run_sync(call: Callable[[], Any]) -> Any:
        return await asyncio.to_thread(call)

    async def observe_page(self) -> dict[str, Any]:
        observed = await self._run_sync(self.session.observe_page)
        compact_frames = []
        for frame in list(observed.get("frames") or [])[:20]:
            compact_frames.append({
                "frame_selector": frame.get("frame_selector"),
                "url": frame.get("url"),
                "name": frame.get("name"),
                "visible_text": str(frame.get("visible_text") or "")[:4000],
                "interactive_elements": list(frame.get("interactive_elements") or [])[:100],
            })
        return {
            "url": observed.get("url"),
            "title": observed.get("title"),
            "visible_text": str(observed.get("visible_text") or "")[:8000],
            "interactive_elements": list(observed.get("interactive_elements") or [])[:200],
            "frames": compact_frames,
        }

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
        if output_mode == "records" and not isinstance(contract.get("fields"), list):
            return {"success": False, "error": "record result contract must contain fields"}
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
        payload = {"result_contract": contract, "summary": str(summary or "").strip()}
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
        safe_input = dict(input_data)
        safe_evidence = evidence
        credential_field = _credential_field(evidence) if action == "fill" else None
        credential_value: str | None = None
        if action == "fill":
            sensitive = _should_redact_fill(evidence) or credential_field is not None
            if sensitive:
                safe_input.pop("value", None)
                safe_input["sensitive"] = True
                if credential_field is not None:
                    safe_input["credential_field"] = credential_field.removeprefix("login_")
                safe_evidence = _safe_selector_evidence(evidence)
            if credential_field is not None:
                credential_value = str(input_data.get("value") or "")
        try:
            result = await self._run_sync(partial(self.session.execute_action, action, **input_data))
        except Exception:
            result = None
            outcome = "failed"
            raise
        else:
            outcome = "success"
            if credential_field is not None and self._on_credential is not None:
                try:
                    await self._on_credential(credential_field, credential_value or "")
                except Exception:
                    # Credential retention is best-effort and cannot change a successful browser action.
                    pass
        finally:
            after = await self._run_sync(self.session.state_summary)
            if self._on_trace is not None:
                await self._on_trace({
                    "actor": "agent", "action": action, "action_input": safe_input,
                    "selector_evidence": safe_evidence, "before_state": before,
                    "after_state": after, "outcome": outcome,
                })
        return result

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

        @tool("playbook_action", "Execute one deterministic Playbook action. action must be a Playbook action and input_json its validated fields.", {"action": str, "input_json": str})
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
