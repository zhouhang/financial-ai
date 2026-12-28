"""Run the complete browser-authoring flow with the real DeepSeek Agent."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = ROOT.parents[1]
DATA_AGENT_ROOT = ROOT.parent / "data-agent"
FINANCE_MCP_ROOT = PROJECT_ROOT / "finance-mcp"
load_dotenv(PROJECT_ROOT / ".env")
for path in (ROOT, DATA_AGENT_ROOT, FINANCE_MCP_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from browser_playbook.authoring_compiler import compile_playbook
from finance_browser_agent.authoring import runtime as runtime_module
from finance_browser_agent.authoring.browser_session import AuthoringBrowserSession
from finance_browser_agent.authoring.coordinator import BrowserTemplateAuthoringCoordinator
from finance_browser_agent.authoring.models import AuthoringRuntimeSettings
from finance_browser_agent.playwright_runner import (
    PlaywrightRunConfig,
    run_playbook_with_playwright,
)
from services.browser_model_proxy import create_model_token


_ACCOUNTS = {
    "authoring-account": {
        "password": "authoring-password",
        "attachment": "invoice-authoring.csv",
        "row": "AUTHORING-001,2026-07-28,12.30\n",
    },
    "replay-account": {
        "password": "replay-password",
        "attachment": "invoice-replay.csv",
        "row": "REPLAY-001,2026-07-28,45.60\n",
    },
}


class LoginInboxHandler(BaseHTTPRequestHandler):
    server_version = "AuthoringLoginSmoke/1.0"

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/":
            if self._account_from_cookie():
                self._redirect("/inbox")
                return
            self._html(
                """
                <form method="post" action="/login">
                  <label>用户名 <input id="username" name="username" /></label>
                  <label>密码 <input id="password" name="password" type="password" /></label>
                  <button id="login" type="submit">登录</button>
                </form>
                """
            )
            return
        if self.path == "/inbox":
            if not self._require_account():
                return
            self._html(
                """
                <main id="inbox">
                  <a class="invoice-mail" href="/message/invoice">电子发票 2026-07-28</a>
                  <a class="normal-mail" href="/message/notice">系统通知</a>
                </main>
                """
            )
            return
        if self.path == "/message/invoice":
            if not self._require_account():
                return
            self._html(
                """
                <article id="invoice-message">
                  <h1>电子发票 2026-07-28</h1>
                  <a id="download-attachment" href="/attachment">下载附件</a>
                </article>
                """
            )
            return
        if self.path == "/message/notice":
            if not self._require_account():
                return
            self._html("<article><h1>系统通知</h1></article>")
            return
        if self.path == "/attachment":
            account_name = self._require_account()
            if not account_name:
                return
            account = _ACCOUNTS[account_name]
            content = (
                "order_no,biz_date,amount\n" + str(account["row"])
            ).encode()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{account["attachment"]}"',
            )
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/login":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        length = int(self.headers.get("Content-Length") or "0")
        values = parse_qs(self.rfile.read(length).decode())
        username = str((values.get("username") or [""])[0])
        password = str((values.get("password") or [""])[0])
        account = _ACCOUNTS.get(username)
        if not account or password != account["password"]:
            self.send_error(HTTPStatus.UNAUTHORIZED)
            return
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Set-Cookie", f"account={username}; Path=/; HttpOnly")
        self.send_header("Location", "/inbox")
        self.end_headers()

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _account_from_cookie(self) -> str:
        cookie = SimpleCookie(self.headers.get("Cookie") or "")
        account = str(cookie.get("account").value) if cookie.get("account") else ""
        return account if account in _ACCOUNTS else ""

    def _require_account(self) -> str:
        account = self._account_from_cookie()
        if not account:
            self._redirect("/")
        return account

    def _redirect(self, location: str) -> None:
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        self.end_headers()

    def _html(self, body: str) -> None:
        content = f"<!doctype html><html><body>{body}</body></html>".encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def _print_event(payload: dict[str, Any]) -> None:
    event_type = str(payload.get("type") or "")
    if event_type not in {
        "authoring_status",
        "authoring_assistant_delta",
        "authoring_tool_started",
        "authoring_tool_completed",
        "authoring_result_candidate",
        "authoring_validation_result",
        "authoring_done",
        "authoring_error",
    }:
        return
    detail = (
        payload.get("status")
        or payload.get("tool")
        or payload.get("error")
        or payload.get("text")
        or payload.get("result")
        or ""
    )
    print(event_type, str(detail)[:500])


async def run_smoke() -> None:
    if os.getenv("BROWSER_TEMPLATE_SMOKE_DEBUG_MESSAGES", "") == "1":
        original_normalizer = runtime_module._normalize_sdk_message

        def debug_normalizer(message):
            content = getattr(message, "content", None)
            block_types = [
                type(block).__name__ for block in content
            ] if isinstance(content, list) else []
            print("sdk_message", type(message).__name__, block_types)
            return original_normalizer(message)

        runtime_module._normalize_sdk_message = debug_normalizer

    proxy_base_url = os.getenv(
        "BROWSER_TEMPLATE_SMOKE_PROXY_URL",
        "http://127.0.0.1:8100/browser-template-model",
    ).rstrip("/")
    server = ThreadingHTTPServer(("127.0.0.1", 0), LoginInboxHandler)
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
                _print_event(payload)
                return {"success": True}

            settings = AuthoringRuntimeSettings(
                enabled=True,
                runtime="claude",
                model="deepseek-v4-pro",
                max_turns=50,
                timeout_seconds=300,
            )
            coordinator = BrowserTemplateAuthoringCoordinator(
                send_event=send_event,
                session_factory=open_session,
                settings=settings,
                enabled=True,
                frame_interval_seconds=0.5,
            )
            session_id = "deepseek-login-smoke"
            fixture_url = f"http://127.0.0.1:{server.server_port}/"
            authoring_username = "authoring-account"
            authoring_password = str(_ACCOUNTS[authoring_username]["password"])
            goal = (
                f"打开 {fixture_url}，输入用户名 {authoring_username}，"
                f"密码 {authoring_password}，登录收件箱。找到主题包含电子发票的第一封邮件，"
                "打开邮件并下载附件，最后生成可重复执行的浏览器采集模板。"
            )
            await coordinator.handle_event({
                "event": "authoring_start",
                "session_id": session_id,
                "natural_language_goal": goal,
                "model": "deepseek-v4-pro",
                "model_base_url": proxy_base_url,
                "model_token": create_model_token(
                    session_id=session_id,
                    agent_id="deepseek-smoke-agent",
                    ttl_seconds=900,
                ),
                "browser_profile_reference": "deepseek-authoring-profile",
            })
            await coordinator.wait(session_id)

            errors = [
                event for event in emitted if event.get("type") == "authoring_error"
            ]
            if errors:
                raise RuntimeError(str(errors[-1].get("error") or errors[-1]))
            candidates = [
                event
                for event in emitted
                if event.get("type") == "authoring_result_candidate"
            ]
            if not candidates:
                raise AssertionError("real Agent did not submit a template result candidate")
            candidate = candidates[-1]
            result_contract = candidate.get("result_contract")
            if not isinstance(result_contract, dict):
                raise AssertionError("result candidate did not include a result contract")
            traces = [
                event["trace"]
                for event in emitted
                if event.get("type") == "authoring_trace"
                and isinstance(event.get("trace"), dict)
            ]
            playbook, _summary = compile_playbook(
                session={"natural_language_goal": goal},
                traces=traces,
                result_contract=result_contract,
            )
            serialized = json.dumps(playbook, ensure_ascii=False)
            if authoring_username in serialized or authoring_password in serialized:
                raise AssertionError("generated playbook leaked authoring credentials")
            if ": null" in serialized:
                raise AssertionError("generated playbook contains null fields")
            login_step = next(
                (
                    step
                    for step in playbook.get("steps") or []
                    if step.get("action") == "login_if_needed"
                ),
                None,
            )
            if not login_step:
                raise AssertionError("generated playbook did not include login_if_needed")
            if login_step.get("username_value_from") != "params.login_username":
                raise AssertionError("generated login step did not parameterize username")
            if login_step.get("password_value_from") != "params.login_password":
                raise AssertionError("generated login step did not parameterize password")

            if created_session is None:
                raise AssertionError("authoring browser session was not created")
            state = coordinator._states[session_id]
            await coordinator._call_in_session_thread(
                state,
                created_session.page.context.clear_cookies,
            )
            validation_start = len(emitted)
            await coordinator.handle_event({
                "event": "authoring_replay",
                "session_id": session_id,
                "draft_revision": 1,
                "playbook_body": playbook,
            })
            validation_events = [
                event
                for event in emitted[validation_start:]
                if event.get("type") == "authoring_validation_result"
            ]
            if not validation_events or validation_events[-1].get("status") != "success":
                raise AssertionError(
                    f"captured authoring credentials did not pass replay: {validation_events}"
                )

            replay_username = "replay-account"
            replay_job = {
                "job_id": "deepseek-login-smoke-replay",
                "shop_id": replay_username,
                "playbook_id": str(playbook.get("playbook_id") or "deepseek-login-smoke"),
                "playbook_version": "draft",
                "playbook_body": playbook,
                "params": {
                    "biz_date": "2026-07-28",
                    "login_username": replay_username,
                    "login_password": _ACCOUNTS[replay_username]["password"],
                },
                "runtime_profile_ref": "deepseek-replay-profile",
            }
            replay_result = await asyncio.to_thread(
                run_playbook_with_playwright,
                replay_job,
                config=config,
            )
            if replay_result.get("status") != "success":
                raise AssertionError(f"second-account replay failed: {replay_result}")
            capture_files = replay_result.get("capture_files") or []
            expected_name = str(_ACCOUNTS[replay_username]["attachment"])
            if len(capture_files) != 1:
                raise AssertionError(f"second-account replay captured wrong files: {capture_files}")
            actual_name = Path(str(capture_files[0]["storage_path"])).name
            if actual_name != expected_name:
                raise AssertionError(
                    f"second-account replay downloaded {actual_name}, expected {expected_name}"
                )
            print(
                "browser authoring DeepSeek smoke: PASS "
                "(natural language login, candidate, compile, replay, second account)"
            )
    finally:
        if coordinator is not None:
            await coordinator.cancel_all()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == "__main__":
    asyncio.run(run_smoke())
