"""Run the real Claude Agent SDK through the data-agent DeepSeek proxy."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DATA_AGENT_ROOT = ROOT.parent / "data-agent"
for path in (ROOT, DATA_AGENT_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from finance_browser_agent.authoring.browser_session import AuthoringBrowserSession
from finance_browser_agent.authoring.coordinator import BrowserTemplateAuthoringCoordinator
from finance_browser_agent.authoring.models import AuthoringRuntimeSettings
from finance_browser_agent.authoring import runtime as runtime_module
from finance_browser_agent.playwright_runner import PlaywrightRunConfig
from services.browser_model_proxy import create_model_token


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format: str, *_args) -> None:
        return


async def run_smoke() -> None:
    if os.getenv("BROWSER_TEMPLATE_SMOKE_DEBUG_MESSAGES", "") == "1":
        original_normalizer = runtime_module._normalize_sdk_message

        def debug_normalizer(message):
            content = getattr(message, "content", None)
            block_types = [type(block).__name__ for block in content] if isinstance(content, list) else []
            print("sdk_message", type(message).__name__, block_types)
            return original_normalizer(message)

        runtime_module._normalize_sdk_message = debug_normalizer

    proxy_base_url = os.getenv(
        "BROWSER_TEMPLATE_SMOKE_PROXY_URL",
        "http://127.0.0.1:18111/browser-template-model",
    ).rstrip("/")
    fixture_dir = ROOT / "tests" / "fixtures" / "browser_authoring"
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        partial(QuietHandler, directory=str(fixture_dir)),
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    coordinator: BrowserTemplateAuthoringCoordinator | None = None
    created_session: AuthoringBrowserSession | None = None
    emitted: list[dict[str, Any]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="tally-authoring-deepseek-") as temp_root:
            root = Path(temp_root)
            config = PlaywrightRunConfig(
                profile_root=str(root / "profiles"),
                download_root=str(root / "downloads"),
                headless=os.getenv("BROWSER_AGENT_HEADLESS", "1") == "1",
                timezone_id="Asia/Shanghai",
                browser_channel=os.getenv("BROWSER_AGENT_BROWSER_CHANNEL", "chrome"),
                step_delay_min_ms=0,
                step_delay_max_ms=0,
                click_delay_min_ms=0,
                click_delay_max_ms=0,
                type_delay_ms=0,
            )

            def open_session(**kwargs) -> AuthoringBrowserSession:
                nonlocal created_session
                created_session = AuthoringBrowserSession.open(config=config, **kwargs)
                return created_session

            async def send_event(payload: dict[str, Any]) -> dict[str, Any]:
                emitted.append(dict(payload))
                event_type = str(payload.get("type") or "")
                if event_type in {
                    "authoring_status",
                    "authoring_assistant_delta",
                    "authoring_tool_started",
                    "authoring_tool_completed",
                    "authoring_done",
                    "authoring_error",
                }:
                    detail = (
                        payload.get("status")
                        or payload.get("tool")
                        or payload.get("error")
                        or payload.get("text")
                        or payload.get("result")
                        or ""
                    )
                    print(
                        event_type,
                        str(detail)[:500],
                    )
                return {"success": True}

            settings = AuthoringRuntimeSettings(
                enabled=True,
                runtime="claude",
                model="deepseek-v4-pro",
                max_turns=30,
                timeout_seconds=240,
            )
            coordinator = BrowserTemplateAuthoringCoordinator(
                send_event=send_event,
                session_factory=open_session,
                settings=settings,
                enabled=True,
                frame_interval_seconds=0.5,
            )
            session_id = "deepseek-smoke"
            fixture_url = f"http://127.0.0.1:{server.server_port}/index.html"
            await coordinator.handle_event({
                "event": "authoring_start",
                "session_id": session_id,
                "natural_language_goal": (
                    f"先观察当前页面，然后打开 {fixture_url}。点击订单管理，"
                    "在店铺名称中填写万游，点击查询，等待订单表格出现，"
                    "确认页面中可以看到订单 O-1001，最后调用 finish_exploration。"
                ),
                "model": "deepseek-v4-pro",
                "model_base_url": proxy_base_url,
                "model_token": create_model_token(
                    session_id=session_id,
                    agent_id="deepseek-smoke-agent",
                    ttl_seconds=600,
                ),
                "browser_profile_reference": "deepseek-smoke-profile",
            })
            await coordinator.wait(session_id)

            errors = [
                event for event in emitted if event.get("type") == "authoring_error"
            ]
            if errors:
                raise RuntimeError(str(errors[-1].get("error") or errors[-1]))
            if created_session is None:
                raise AssertionError("authoring browser session was not created")
            state = coordinator._states[session_id]

            def inspect_order_table() -> tuple[bool, str]:
                table = created_session.page.locator("#order-table")
                return table.is_visible(), table.inner_text()

            visible, table_text = await coordinator._call_in_session_thread(
                state,
                inspect_order_table,
            )
            if not visible or "O-1001" not in table_text:
                raise AssertionError("real Agent did not reveal order O-1001")
            tool_names = [
                str(event.get("tool") or "")
                for event in emitted
                if event.get("type") == "authoring_tool_started"
            ]
            required = {
                "observe_page",
                "navigate",
                "click",
                "fill",
                "finish_exploration",
            }
            missing = sorted(required - set(tool_names))
            if missing:
                raise AssertionError(f"real Agent did not call required tools: {missing}")
            print("browser authoring DeepSeek smoke: PASS (real SDK, proxy, Chrome)")
    finally:
        if coordinator is not None:
            await coordinator.cancel_all()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == "__main__":
    asyncio.run(run_smoke())
