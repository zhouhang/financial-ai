"""Run a real-Chrome smoke against the controlled browser-authoring fixture."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finance_browser_agent.authoring.browser_session import AuthoringBrowserSession
from finance_browser_agent.authoring.runtime import FakeAuthoringRuntime, RuntimeRequest
from finance_browser_agent.playwright_runner import PlaywrightRunConfig


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format: str, *_args) -> None:
        return


async def _planned_actions(fixture_url: str) -> list[dict]:
    runtime = FakeAuthoringRuntime([
        {"type": "tool_call", "name": "navigate", "input": {"url": fixture_url}},
        {"type": "tool_call", "name": "click", "input": {"selector": "#orders-menu"}},
        {
            "type": "tool_call",
            "name": "fill",
            "input": {"selector": "#shop-name", "value": "万游"},
        },
        {"type": "tool_call", "name": "click", "input": {"selector": "#search-orders"}},
        {"type": "tool_call", "name": "wait_for", "input": {"selector": "#order-table"}},
        {"type": "done"},
    ])
    request = RuntimeRequest(
        session_id="fixture",
        goal="打开订单页面并查询万游店铺订单",
        model="fake",
        model_base_url="http://unused",
        model_token="unused",
    )
    actions: list[dict] = []
    async for event in runtime.run(request):
        if event.get("type") == "tool_call":
            actions.append(event)
    return actions


def main() -> None:
    fixture_dir = ROOT / "tests" / "fixtures" / "browser_authoring"
    handler = partial(QuietHandler, directory=str(fixture_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    session: AuthoringBrowserSession | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="tally-authoring-fixture-") as temp_root:
            root = Path(temp_root)
            fixture_url = f"http://127.0.0.1:{server.server_port}/index.html"
            actions = asyncio.run(_planned_actions(fixture_url))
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
            session = AuthoringBrowserSession.open(
                browser_profile_reference="fixture-profile",
                config=config,
            )
            for event in actions:
                session.execute_action(
                    str(event["name"]),
                    **dict(event.get("input") or {}),
                )
            table = session.page.locator("#order-table")
            if not table.is_visible() or "O-1001" not in table.inner_text():
                raise AssertionError("fixture order table did not show O-1001")
            print("browser authoring fixture: PASS (order O-1001 visible)")
    finally:
        if session is not None:
            session.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == "__main__":
    main()
