from __future__ import annotations

from finance_browser_agent.authoring import browser_session as session_module
from finance_browser_agent.authoring.browser_session import (
    AuthoringBrowserSession,
    _frame_element_selector,
)


class FakeLocator:
    def evaluate_all(self, _script):
        return [{
            "tag": "button",
            "text": "订单管理",
            "selector": "#orders-menu",
            "role": "button",
        }]


class FakePage:
    url = "https://fixture.test/"
    viewport_size = {"width": 1200, "height": 800}

    def title(self):
        return "Browser authoring fixture"

    def content(self):
        return "<html><body><button id='orders-menu'>订单管理</button></body></html>"

    def inner_text(self, _selector):
        return "订单管理"

    def screenshot(self, **_kwargs):
        return b"jpeg-bytes"

    def locator(self, _selector):
        return FakeLocator()


def test_observe_page_returns_full_dom_and_interactive_elements(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    session = AuthoringBrowserSession.from_page(FakePage())

    result = session.observe_page()

    assert result["url"] == "https://fixture.test/"
    assert "<html" in result["dom"].lower()
    assert result["visible_text"] == "订单管理"
    assert result["interactive_elements"][0]["selector"] == "#orders-menu"
    assert result["screenshot_base64"]


def test_execute_action_delegates_to_existing_playbook_executor(tmp_path, monkeypatch) -> None:
    captured = {}

    def fake_execute(page, action, **kwargs):
        captured["page"] = page
        captured["action"] = action
        captured["kwargs"] = kwargs
        page.url = "https://fixture.test/orders"
        return {}

    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    monkeypatch.setattr(session_module, "_execute_action", fake_execute)
    page = FakePage()
    page.url = "https://fixture.test/"
    session = AuthoringBrowserSession.from_page(page)

    result = session.execute_action("click", selector="#orders-menu", timeout_ms=1000)

    assert captured["action"]["action"] == "click"
    assert captured["action"]["selector"] == "#orders-menu"
    assert result == {
        "success": True,
        "action": "click",
        "before_url": "https://fixture.test/",
        "after_url": "https://fixture.test/orders",
    }


def test_capture_frame_has_stable_transport_shape(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    session = AuthoringBrowserSession.from_page(FakePage())

    frame = session.capture_frame()

    assert frame["frame_id"] == 1
    assert frame["mime"] == "image/jpeg"
    assert (frame["width"], frame["height"]) == (1200, 800)
    assert frame["data"]


def test_frame_selector_supports_numeric_dom_ids() -> None:
    assert _frame_element_selector("1784260980613_frameBody", "") == (
        'iframe[id="1784260980613_frameBody"]'
    )
    assert _frame_element_selector("x-URS-iframe123", "") == (
        "iframe[id^='x-URS-iframe']"
    )
