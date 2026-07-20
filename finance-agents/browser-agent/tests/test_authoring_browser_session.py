from __future__ import annotations

import json

import pytest

from finance_browser_agent.authoring import browser_session as session_module
from finance_browser_agent.authoring.browser_session import (
    AuthoringBrowserSession,
    _frame_element_selector,
)


class FakeLocator:
    def evaluate_all(self, script):
        assert "element.value" not in script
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

    def evaluate(self, script, *_args):
        assert "cloneNode" in script
        return {"dom": self.content(), "visible_text": self.inner_text("body")}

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


def test_observe_page_never_reads_or_returns_form_control_values(tmp_path, monkeypatch) -> None:
    secret = "current-form-control-secret"

    class SensitiveLocator:
        def evaluate_all(self, script):
            assert "element.value" not in script
            return [
                {
                    "tag": "input",
                    "text": secret,
                    "value": secret,
                    "selector": "#username",
                    "name": "username",
                },
                {
                    "tag": "textarea",
                    "text": secret,
                    "value": secret,
                    "selector": "#notes",
                    "name": "notes",
                },
            ]

    class SensitivePage(FakePage):
        def content(self):
            raise AssertionError("observe_page must not read the live DOM serialization")

        def inner_text(self, _selector):
            raise AssertionError("observe_page must use the scrubbed DOM clone")

        def evaluate(self, script, *_args):
            assert "cloneNode" in script
            assert ".value" not in script
            return {
                "dom": "<html><body><input id='username'><textarea></textarea></body></html>",
                "visible_text": "登录表单",
            }

        def locator(self, _selector):
            return SensitiveLocator()

    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    session = AuthoringBrowserSession.from_page(SensitivePage())

    result = session.observe_page()

    serialized = json.dumps(result, ensure_ascii=False)
    assert secret not in serialized
    assert all("value" not in element for element in result["interactive_elements"])
    assert all("text" not in element for element in result["interactive_elements"])


@pytest.mark.parametrize(
    ("evidence", "expected_field"),
    [
        (
            {
                "tag": "input",
                "id": "login-account",
                "name": "account",
                "placeholder": "账号",
                "type": "text",
            },
            "login_username",
        ),
        (
            {
                "tag": "input",
                "id": "login-secret",
                "name": "secret",
                "autocomplete": "current-password",
                "type": "password",
            },
            "login_password",
        ),
        (
            {
                "tag": "input",
                "id": "loginId",
                "name": "user",
                "type": "text",
            },
            "login_username",
        ),
    ],
)
def test_human_type_returns_ephemeral_login_credential_without_tracing_value(
    tmp_path, monkeypatch, evidence, expected_field,
) -> None:
    secret = f"human-{expected_field}-secret"

    class Keyboard:
        def __init__(self, page):
            self.page = page

        def type(self, text):
            assert text == secret
            self.page.current_value += text

    class HumanInputPage(FakePage):
        def __init__(self):
            self.current_value = ""
            self.keyboard = Keyboard(self)

        def evaluate(self, script, *_args):
            if "String(e.value" in script:
                return self.current_value
            if "document.activeElement" in script:
                assert ".value" not in script
                return evidence
            return super().evaluate(script)

    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    session = AuthoringBrowserSession.from_page(HumanInputPage())

    result = session.handle_human_input({"kind": "type", "text": secret})

    assert result["credential"] == {"field": expected_field, "value": secret}
    assert secret not in json.dumps(result["trace"], ensure_ascii=False)
    assert "value" not in result["trace"]["action_input"]


def test_human_verification_type_is_sensitive_but_not_retained_as_login_credential(
    tmp_path, monkeypatch,
) -> None:
    secret = "123456"

    class Keyboard:
        def __init__(self, page):
            self.page = page

        def type(self, text):
            assert text == secret
            self.page.current_value += text

    class VerificationPage(FakePage):
        def __init__(self):
            self.current_value = ""
            self.keyboard = Keyboard(self)

        def evaluate(self, script, *_args):
            if "String(e.value" in script:
                return self.current_value
            if "document.activeElement" in script:
                return {
                    "tag": "input",
                    "id": "account-verification-code",
                    "name": "account_code",
                    "placeholder": "验证码",
                    "type": "text",
                }
            return super().evaluate(script)

    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    session = AuthoringBrowserSession.from_page(VerificationPage())

    result = session.handle_human_input({"kind": "type", "text": secret})

    assert "credential" not in result
    assert result["sensitive_value"] == secret
    assert result["trace"]["outcome"] == "excluded"
    assert secret not in json.dumps(result["trace"], ensure_ascii=False)


def test_human_credential_returns_complete_value_after_each_key_and_backspace(
    tmp_path, monkeypatch,
) -> None:
    evidence = {
        "tag": "input",
        "name": "account",
        "placeholder": "账号",
        "type": "text",
    }

    class Keyboard:
        def __init__(self, page):
            self.page = page

        def type(self, text):
            self.page.current_value += text

        def press(self, key):
            if key == "Backspace":
                self.page.current_value = self.page.current_value[:-1]

    class HumanInputPage(FakePage):
        def __init__(self):
            self.current_value = ""
            self.keyboard = Keyboard(self)

        def evaluate(self, script, *_args):
            if "String(e.value" in script:
                return self.current_value
            if "document.activeElement" in script:
                return evidence
            return super().evaluate(script)

    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    session = AuthoringBrowserSession.from_page(HumanInputPage())

    values = [
        session.handle_human_input({"kind": "type", "text": char})["credential"]["value"]
        for char in "alice"
    ]
    after_backspace = session.handle_human_input({"kind": "key", "key": "Backspace"})

    assert values == ["a", "al", "ali", "alic", "alice"]
    assert after_backspace["credential"] == {
        "field": "login_username",
        "value": "alic",
    }


def test_human_enter_preserves_credential_when_focus_leaves_input(
    tmp_path, monkeypatch,
) -> None:
    evidence = {
        "tag": "input",
        "name": "password",
        "type": "password",
        "autocomplete": "current-password",
    }

    class Keyboard:
        def __init__(self, page):
            self.page = page

        def press(self, key):
            assert key == "Enter"
            self.page.focused = False

    class HumanInputPage(FakePage):
        def __init__(self):
            self.focused = True
            self.current_value = "complete-password"
            self.keyboard = Keyboard(self)

        def evaluate(self, script, *_args):
            if "String(e.value" in script:
                return self.current_value if self.focused else ""
            if "document.activeElement" in script:
                return evidence
            return super().evaluate(script)

    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    session = AuthoringBrowserSession.from_page(HumanInputPage())

    result = session.handle_human_input({"kind": "key", "key": "Enter"})

    assert result["credential"] == {
        "field": "login_password",
        "value": "complete-password",
    }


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


def test_execute_collection_action_returns_only_shape_metadata(tmp_path, monkeypatch) -> None:
    rows = [{"biz_date": "2026-07-16", "amount": "88.00"}]

    def fake_execute(_page, _action, **_kwargs):
        return {"rows": rows}

    monkeypatch.setenv("BROWSER_AGENT_DOWNLOAD_ROOT", str(tmp_path))
    monkeypatch.setattr(session_module, "_execute_action", fake_execute)
    session = AuthoringBrowserSession.from_page(FakePage())

    result = session.execute_action(
        "parse_table",
        selector="#orders",
        field_map={"biz_date": "业务日期", "amount": "金额"},
    )

    assert result["row_count"] == 1
    assert result["columns"] == ["biz_date", "amount"]
    assert "2026-07-16" not in json.dumps(result)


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
