from __future__ import annotations

import contextlib
import threading

import pytest

from finance_browser_agent import playwright_runner


class _FakePage:
    pass


class _FakeContext:
    def __init__(self) -> None:
        self.pages = [_FakePage()]

    def new_page(self):
        raise AssertionError("existing fake page should be reused")


class _FakeBrowser:
    def __init__(self) -> None:
        self.contexts = [_FakeContext()]
        self.closed = False

    def new_context(self, **_kwargs):
        raise AssertionError("existing fake context should be reused")

    def close(self) -> None:
        self.closed = True


class _FakeChromium:
    def __init__(self, browser: _FakeBrowser) -> None:
        self._browser = browser

    def connect_over_cdp(self, _cdp_url: str) -> _FakeBrowser:
        return self._browser


class _FakePlaywright:
    def __init__(self, browser: _FakeBrowser) -> None:
        self.chromium = _FakeChromium(browser)


class _FakePlaywrightManager:
    def __init__(self, browser: _FakeBrowser) -> None:
        self._playwright = _FakePlaywright(browser)

    def __enter__(self) -> _FakePlaywright:
        return self._playwright

    def __exit__(self, *_args) -> None:
        return None


class _FakeChrome:
    cdp_url = "http://fixture.invalid"

    def __init__(self) -> None:
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True


def _run_with_action_error(monkeypatch, tmp_path, error: Exception) -> dict:
    browser = _FakeBrowser()
    chrome = _FakeChrome()

    @contextlib.contextmanager
    def fake_profile_lock(_user_data_dir: str, _cancel_event=None):
        yield

    def fail_action(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(playwright_runner, "_profile_file_lock", fake_profile_lock)
    monkeypatch.setattr(playwright_runner, "launch_chrome", lambda **_kwargs: chrome)
    monkeypatch.setattr(
        playwright_runner,
        "sync_playwright",
        lambda: _FakePlaywrightManager(browser),
    )
    monkeypatch.setattr(playwright_runner, "_execute_action", fail_action)

    config = playwright_runner.PlaywrightRunConfig(
        profile_root=str(tmp_path / "profiles"),
        download_root=str(tmp_path / "downloads"),
        headless=True,
        timezone_id="UTC",
        browser_channel="fixture",
        step_delay_min_ms=0,
        step_delay_max_ms=0,
        click_delay_min_ms=0,
        click_delay_max_ms=0,
        type_delay_ms=0,
    )
    message = {
        "job_id": "job-error-context",
        "shop_id": "fixture-shop",
        "playbook_id": "fixture-playbook",
        "playbook_body": {
            "steps": [
                {
                    "id": "step_download",
                    "action": "download",
                    "selector": "#download",
                },
            ],
        },
        "params": {
            "login_username": "must-not-leak",
            "value": "must-not-leak-either",
        },
    }
    playwright_runner.validate_step_actions(message["playbook_body"]["steps"])

    result = playwright_runner.run_playbook_with_playwright(message, config=config)

    assert browser.closed is True
    assert chrome.terminated is True
    return result


def test_timeout_error_includes_current_download_step(monkeypatch, tmp_path) -> None:
    result = _run_with_action_error(
        monkeypatch,
        tmp_path,
        playwright_runner.PlaywrightTimeoutError("download timed out"),
    )

    assert result["status"] == "failed"
    assert result["fail_reason"] == "PAGE_CHANGED"
    assert result["error_info"]["step_id"] == "step_download"
    assert result["error_info"]["action"] == "download"
    assert "params" not in result["error_info"]
    assert "value" not in result["error_info"]
    assert "must-not-leak" not in str(result)


def test_pre_cancelled_run_stops_before_launching_chrome(monkeypatch, tmp_path) -> None:
    cancel_event = threading.Event()
    cancel_event.set()
    monkeypatch.setattr(
        playwright_runner,
        "launch_chrome",
        lambda **_kwargs: pytest.fail("cancelled validation must not launch Chrome"),
    )
    config = playwright_runner.PlaywrightRunConfig(
        profile_root=str(tmp_path / "profiles"),
        download_root=str(tmp_path / "downloads"),
        headless=True,
        timezone_id="UTC",
        browser_channel="fixture",
    )

    result = playwright_runner.run_playbook_with_playwright({
        "job_id": "job-cancelled",
        "shop_id": "fixture-shop",
        "playbook_body": {"steps": []},
        "cancel_event": cancel_event,
    }, config=config)

    assert result["status"] == "failed"
    assert result["fail_reason"] == "CANCELLED"


@pytest.mark.parametrize(
    ("error", "expected_fail_reason"),
    [
        (playwright_runner.BrowserActionError("OTHER", "action failed"), "OTHER"),
        (RuntimeError("runner crashed"), "OTHER"),
    ],
)
def test_other_runner_errors_preserve_current_step(
    monkeypatch, tmp_path, error, expected_fail_reason,
) -> None:
    result = _run_with_action_error(monkeypatch, tmp_path, error)

    assert result["status"] == "failed"
    assert result["fail_reason"] == expected_fail_reason
    assert result["error_info"]["step_id"] == "step_download"
    assert result["error_info"]["action"] == "download"
    assert set(result["error_info"]) == {"message", "step_id", "action"}


def test_teardown_error_after_success_does_not_keep_previous_step(monkeypatch, tmp_path) -> None:
    browser = _FakeBrowser()

    class FailingTeardownChrome(_FakeChrome):
        def terminate(self) -> None:
            self.terminated = True
            raise RuntimeError("teardown failed")

    chrome = FailingTeardownChrome()

    @contextlib.contextmanager
    def fake_profile_lock(_user_data_dir: str, _cancel_event=None):
        yield

    monkeypatch.setattr(playwright_runner, "_profile_file_lock", fake_profile_lock)
    monkeypatch.setattr(playwright_runner, "launch_chrome", lambda **_kwargs: chrome)
    monkeypatch.setattr(
        playwright_runner,
        "sync_playwright",
        lambda: _FakePlaywrightManager(browser),
    )
    monkeypatch.setattr(playwright_runner, "_execute_action", lambda *_args, **_kwargs: {})
    config = playwright_runner.PlaywrightRunConfig(
        profile_root=str(tmp_path / "profiles"),
        download_root=str(tmp_path / "downloads"),
        headless=True,
        timezone_id="UTC",
        browser_channel="fixture",
        step_delay_min_ms=0,
        step_delay_max_ms=0,
        click_delay_min_ms=0,
        click_delay_max_ms=0,
        type_delay_ms=0,
    )

    result = playwright_runner.run_playbook_with_playwright({
        "job_id": "job-teardown-context",
        "shop_id": "fixture-shop",
        "playbook_body": {
            "steps": [{"id": "step_download", "action": "download", "selector": "#download"}],
        },
    }, config=config)

    assert result["status"] == "failed"
    assert result["fail_reason"] == "OTHER"
    assert result["error_info"]["step_id"] == ""
    assert result["error_info"]["action"] == ""
