"""Regression tests for handoff/collection stability fixes (2026-07-03 博宽排查).

Covers three production defects:
1. handoff_start on the WS event-loop thread called page.evaluate via
   current_focus_editable → greenlet "Cannot switch to a different thread".
   Fix: queue a __focus_resync__ marker; the job thread re-emits focus state.
2. click_if_present committed to a click and a page navigation raced it →
   PlaywrightTimeoutError killed the whole job. Optional clicks must not be fatal.
3. chrome_launcher listed processes with `ps` (absent on Windows) and matched
   only the macOS "Google Chrome" binary; signal.SIGKILL is absent on Windows.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from finance_browser_agent import chrome_launcher
from finance_browser_agent import playwright_runner as pr
from finance_browser_agent.remote_control import (
    PlaywrightControlBackend,
    RemoteControlCoordinator,
)


# --- 1. handoff_start must not touch playwright from the WS thread ---------


class _ExplodingPage:
    """Simulates the greenlet restriction: any playwright call raises."""

    url = "https://example.com"

    def evaluate(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("greenlet: Cannot switch to a different thread")

    def locator(self, *_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("greenlet: Cannot switch to a different thread")


def _make_backend() -> PlaywrightControlBackend:
    return PlaywrightControlBackend(page=_ExplodingPage(), risk_contexts=[])


async def test_handoff_start_does_not_call_playwright_from_ws_thread() -> None:
    coordinator = RemoteControlCoordinator(send_event=AsyncMock(return_value=None))
    backend = _make_backend()
    coordinator.register_backend(sync_job_id="job-1", backend=backend)

    # Would raise RuntimeError before the fix (page.evaluate from WS thread).
    await coordinator.handle_event({
        "event": "handoff_start",
        "sync_job_id": "job-1",
        "handoff_session_id": "hs-1",
        "controller_id": "c-1",
    })


async def test_handoff_start_requests_focus_resync_via_job_thread() -> None:
    coordinator = RemoteControlCoordinator(send_event=AsyncMock(return_value=None))
    backend = _make_backend()
    coordinator.register_backend(sync_job_id="job-1", backend=backend)

    await coordinator.handle_event({
        "event": "handoff_start",
        "sync_job_id": "job-1",
        "handoff_session_id": "hs-1",
        "controller_id": "c-1",
    })

    assert backend.pop_focus_resync_requested() is False  # not drained yet
    backend.drain_pending_input()
    assert backend.pop_focus_resync_requested() is True
    assert backend.pop_focus_resync_requested() is False  # cleared after pop


def test_focus_resync_marker_is_not_applied_as_input() -> None:
    backend = _make_backend()
    backend.apply_input_event = MagicMock()  # type: ignore[method-assign]
    backend.queue_input_event({"kind": "__focus_resync__"})
    backend.drain_pending_input()
    backend.apply_input_event.assert_not_called()


# --- 2. click_if_present must survive a navigation-raced click -------------


class _FakeLocator:
    def __init__(self, visible: bool = True) -> None:
        self._visible = visible

    @property
    def first(self) -> "_FakeLocator":
        return self

    def is_visible(self, **_kw: Any) -> bool:
        return self._visible

    def wait_for(self, **_kw: Any) -> None:
        if not self._visible:
            raise AssertionError("not visible")


class _FakePage:
    url = "https://example.com/page"

    def locator(self, _selector: str) -> _FakeLocator:
        return _FakeLocator(visible=True)


def _timeout_error() -> Exception:
    return pr.PlaywrightTimeoutError("Page.click: Timeout 30000ms exceeded.")


def test_click_if_present_tolerates_click_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_timeout(*_a: Any, **_k: Any) -> None:
        raise _timeout_error()

    monkeypatch.setattr(pr, "_click_like_human", _raise_timeout)
    result = pr._execute_action(
        _FakePage(),
        {"id": "select_shop", "action": "click_if_present", "selector": ".role-item", "timeout_ms": 100},
        params={},
        extracted={},
        capture_files=[],
        download_dir=None,
    )
    assert result.get("click_interrupted") is True


def test_plain_click_timeout_still_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_timeout(*_a: Any, **_k: Any) -> None:
        raise _timeout_error()

    monkeypatch.setattr(pr, "_click_like_human", _raise_timeout)
    with pytest.raises(Exception):
        pr._execute_action(
            _FakePage(),
            {"id": "open_panel", "action": "click", "selector": ".user-name", "timeout_ms": 100},
            params={},
            extracted={},
            capture_files=[],
            download_dir=None,
        )


def test_click_if_present_still_raises_when_page_is_dead(monkeypatch: pytest.MonkeyPatch) -> None:
    class _DeadPage(_FakePage):
        @property
        def url(self) -> str:  # type: ignore[override]
            raise RuntimeError("Target page, context or browser has been closed")

    def _raise_timeout(*_a: Any, **_k: Any) -> None:
        raise _timeout_error()

    monkeypatch.setattr(pr, "_click_like_human", _raise_timeout)
    with pytest.raises(Exception):
        pr._execute_action(
            _DeadPage(),
            {"id": "select_shop", "action": "click_if_present", "selector": ".role-item", "timeout_ms": 100},
            params={},
            extracted={},
            capture_files=[],
            download_dir=None,
        )


# --- 3. chrome process matching must work on Windows -----------------------


WIN_CMD = (
    '"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" '
    "--remote-debugging-port=63877 "
    '"--user-data-dir=C:\\tally\\browser-agent-data\\profiles\\p1" '
    "--no-first-run"
)
MAC_CMD = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome "
    "--remote-debugging-port=9222 "
    "--user-data-dir=/Users/kevin/profiles/p1"
)


def test_match_profile_chrome_windows_command_line() -> None:
    pids = chrome_launcher._match_profile_chrome_processes(
        [(4321, WIN_CMD)],
        user_data_dir="C:\\tally\\browser-agent-data\\profiles\\p1",
        current_pid=1,
    )
    assert pids == [4321]


def test_match_profile_chrome_macos_command_line() -> None:
    pids = chrome_launcher._match_profile_chrome_processes(
        [(1111, MAC_CMD)],
        user_data_dir="/Users/kevin/profiles/p1",
        current_pid=1,
    )
    assert pids == [1111]


def test_match_profile_chrome_ignores_other_profiles_and_plain_chrome() -> None:
    plain = WIN_CMD.replace("--remote-debugging-port=63877 ", "")
    other = WIN_CMD.replace("profiles\\p1", "profiles\\p2")
    pids = chrome_launcher._match_profile_chrome_processes(
        [(1, plain), (2, other), (3, "notepad.exe foo")],
        user_data_dir="C:\\tally\\browser-agent-data\\profiles\\p1",
        current_pid=99,
    )
    assert pids == []


def test_sigkill_fallback_exists() -> None:
    # Windows has no SIGKILL; the launcher must resolve a usable final signal.
    assert chrome_launcher._final_kill_signal() is not None
