from __future__ import annotations

from finance_browser_agent.authoring.tools import BrowserActionToolServer


class FakeSession:
    def __init__(self):
        self.calls = []

    def observe_page(self):
        self.calls.append(("observe_page", {}))
        return {
            "url": "https://fixture.test", "dom": "<html></html>",
            "screenshot_base64": "must-not-reach-model",
            "interactive_elements": [], "frames": [],
        }

    def execute_action(self, action, **kwargs):
        self.calls.append((action, kwargs))
        return {"success": True, "action": action}

    def state_summary(self):
        return {"url": "https://fixture.test", "title": "Fixture", "page_fingerprint": "abc"}

    def selector_evidence(self, selector):
        return {"selector": selector, "tag": "button"}


async def test_basic_tools_delegate_only_supported_action_fields() -> None:
    session = FakeSession()
    server = BrowserActionToolServer(session=session)

    observed = await server.observe_page()
    clicked = await server.click(selector="#orders-menu", timeout_ms=1200)
    filled = await server.fill(selector="#shop-name", value="测试店铺")
    waited = await server.wait_for(selector="#order-table")

    assert observed["url"] == "https://fixture.test"
    assert "dom" not in observed
    assert "screenshot_base64" not in observed
    assert clicked["success"] and filled["success"] and waited["success"]
    assert session.calls[1] == ("click", {"selector": "#orders-menu", "timeout_ms": 1200})
    assert set(server.allowed_tool_names()) == {
        f"mcp__browser_authoring__{name}" for name in server.TOOL_NAMES
    }


async def test_finish_exploration_requires_summary() -> None:
    server = BrowserActionToolServer(session=FakeSession())

    assert (await server.finish_exploration(summary=""))["success"] is False
    assert await server.finish_exploration(summary="订单表格已显示") == {
        "success": True,
        "summary": "订单表格已显示",
    }


async def test_navigate_rejects_local_file_urls() -> None:
    session = FakeSession()
    server = BrowserActionToolServer(session=session)

    result = await server.navigate(url="file:///etc/passwd")

    assert result["success"] is False
    assert session.calls == []


async def test_action_trace_redacts_password_values() -> None:
    traces = []
    async def record_trace(trace):
        traces.append(trace)
    session = FakeSession()
    session.selector_evidence = lambda selector: {
        "selector": selector, "tag": "input", "name": "password", "type": "password"
    }
    server = BrowserActionToolServer(session=session, on_trace=record_trace)

    await server.fill(selector="#password", value="secret")

    assert traces[0]["action_input"] == {
        "selector": "#password", "timeout_ms": 30000,
        "sensitive": True, "credential_field": "password",
    }
    assert "secret" not in str(traces)


async def test_action_trace_redacts_email_login_values_inside_frame() -> None:
    traces = []

    async def record_trace(trace):
        traces.append(trace)

    session = FakeSession()
    session.selector_evidence = lambda selector, **_kwargs: {
        "selector": selector, "tag": "input", "name": "email", "type": "text"
    }
    server = BrowserActionToolServer(session=session, on_trace=record_trace)

    await server.fill(
        selector='input[name="email"]', value="private@example.com",
        frame_selector="iframe#login",
    )

    assert traces[0]["action_input"]["credential_field"] == "username"
    assert traces[0]["action_input"]["frame_selector"] == "iframe#login"
    assert "private@example.com" not in str(traces)
