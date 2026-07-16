from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any
from urllib.parse import urlparse

from finance_browser_agent.authoring.browser_session import AuthoringBrowserSession


AsyncCall = Callable[[Callable[[], Any]], Awaitable[Any]]
TraceCall = Callable[[dict[str, Any]], Awaitable[None]]
ResultCall = Callable[[dict[str, Any]], Awaitable[None]]


class BrowserActionToolServer:
    SERVER_NAME = "browser_authoring"
    TOOL_NAMES = (
        "observe_page",
        "navigate",
        "click",
        "fill",
        "wait_for",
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
    ) -> None:
        self.session = session
        self._run_sync = run_sync or self._default_run_sync
        self._on_trace = on_trace
        self._on_result = on_result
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

    async def wait_for(self, *, selector: str, frame_selector: str = "", timeout_ms: int = 30000) -> dict[str, Any]:
        payload = {"selector": selector, "timeout_ms": timeout_ms}
        if frame_selector:
            payload["frame_selector"] = frame_selector
        return await self._execute("wait_for", **payload)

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
        if not isinstance(contract, dict) or not isinstance(contract.get("fields"), list):
            return {"success": False, "error": "result contract must contain fields"}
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
        if action == "fill":
            field_type = str(evidence.get("type") or "").lower()
            field_name = str(evidence.get("name") or "").lower()
            sensitive = field_type == "password" or any(
                marker in field_name for marker in (
                    "password", "passwd", "pwd", "username", "account", "email", "phone", "mobile"
                )
            )
            if sensitive:
                safe_input.pop("value", None)
                safe_input["sensitive"] = True
                safe_input["credential_field"] = "password" if field_type == "password" or "pass" in field_name else "username"
        try:
            result = await self._run_sync(partial(self.session.execute_action, action, **input_data))
            outcome = "success"
        except Exception:
            result = None
            outcome = "failed"
            raise
        finally:
            after = await self._run_sync(self.session.state_summary)
            if self._on_trace is not None:
                await self._on_trace({
                    "actor": "agent", "action": action, "action_input": safe_input,
                    "selector_evidence": evidence, "before_state": before,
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

        @tool("wait_for", "Wait for an element. Set frame_selector when it is inside an iframe.", {"selector": str, "frame_selector": str, "timeout_ms": int})
        async def wait_for_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.wait_for(**args))

        @tool("finish_exploration", "Finish only after the requested visible result exists.", {"summary": str})
        async def finish_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.finish_exploration(**args))

        @tool("playbook_action", "Execute one deterministic Playbook action. action must be a Playbook action and input_json its validated fields.", {"action": str, "input_json": str})
        async def playbook_action_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.playbook_action(**args))

        @tool("preview_collection_result", "Submit the discovered collection result contract for administrator confirmation.", {"result_contract_json": str, "summary": str})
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
                wait_for_tool,
                finish_tool,
                playbook_action_tool,
                preview_result_tool,
            ],
        )
        return {self.SERVER_NAME: server}
