from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any
from urllib.parse import urlparse

from finance_browser_agent.authoring.browser_session import AuthoringBrowserSession


AsyncCall = Callable[[Callable[[], Any]], Awaitable[Any]]


class BrowserActionToolServer:
    SERVER_NAME = "browser_authoring"
    TOOL_NAMES = (
        "observe_page",
        "navigate",
        "click",
        "fill",
        "wait_for",
        "finish_exploration",
    )

    def __init__(
        self,
        *,
        session: AuthoringBrowserSession,
        run_sync: AsyncCall | None = None,
    ) -> None:
        self.session = session
        self._run_sync = run_sync or self._default_run_sync
        self.finished_summary = ""

    @staticmethod
    async def _default_run_sync(call: Callable[[], Any]) -> Any:
        return await asyncio.to_thread(call)

    async def observe_page(self) -> dict[str, Any]:
        return await self._run_sync(self.session.observe_page)

    async def navigate(self, *, url: str, timeout_ms: int = 30000) -> dict[str, Any]:
        if urlparse(str(url or "")).scheme.lower() not in {"http", "https"}:
            return {"success": False, "error": "navigate only supports http and https URLs"}
        return await self._execute("navigate", url=url, timeout_ms=timeout_ms)

    async def click(self, *, selector: str, timeout_ms: int = 30000) -> dict[str, Any]:
        return await self._execute("click", selector=selector, timeout_ms=timeout_ms)

    async def fill(
        self, *, selector: str, value: str, timeout_ms: int = 30000
    ) -> dict[str, Any]:
        return await self._execute(
            "fill", selector=selector, value=value, timeout_ms=timeout_ms
        )

    async def wait_for(self, *, selector: str, timeout_ms: int = 30000) -> dict[str, Any]:
        return await self._execute("wait_for", selector=selector, timeout_ms=timeout_ms)

    async def finish_exploration(self, *, summary: str) -> dict[str, Any]:
        self.finished_summary = str(summary or "").strip()
        if not self.finished_summary:
            return {"success": False, "error": "summary is required"}
        return {"success": True, "summary": self.finished_summary}

    async def _execute(self, action: str, **input_data: Any) -> dict[str, Any]:
        return await self._run_sync(partial(self.session.execute_action, action, **input_data))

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

        @tool("click", "Click an element using a Playwright selector.", {"selector": str, "timeout_ms": int})
        async def click_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.click(**args))

        @tool("fill", "Fill an input using a Playwright selector.", {"selector": str, "value": str, "timeout_ms": int})
        async def fill_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.fill(**args))

        @tool("wait_for", "Wait for an element using a Playwright selector.", {"selector": str, "timeout_ms": int})
        async def wait_for_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.wait_for(**args))

        @tool("finish_exploration", "Finish only after the requested visible result exists.", {"summary": str})
        async def finish_tool(args: dict[str, Any]) -> dict[str, Any]:
            return result(await self.finish_exploration(**args))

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
            ],
        )
        return {self.SERVER_NAME: server}
