from __future__ import annotations

import json
import sys
import threading
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "finance-mcp"))

from browser_playbook.authoring_compiler import compile_playbook
from finance_browser_agent.playwright_runner import (
    PlaywrightRunConfig,
    run_playbook_with_playwright,
)


_ACCOUNTS = {
    "account-a": {
        "password": "password-a",
        "messages": [
            ("电子发票 2026-07-17", "invoice-a-latest.csv", "A-NEW,2026-07-17,12.30\n"),
            ("项目周报", "weekly-a.csv", "A-WEEKLY,2026-07-17,1.00\n"),
            ("电子发票 2026-07-10", "invoice-a-old.csv", "A-OLD,2026-07-10,8.00\n"),
        ],
    },
    "account-b": {
        "password": "password-b",
        "messages": [
            ("电子发票 2026-07-17", "invoice-b-latest.csv", "B-NEW,2026-07-17,45.60\n"),
            ("系统通知", "notice-b.csv", "B-NOTICE,2026-07-17,2.00\n"),
        ],
    },
}


class _InboxHandler(BaseHTTPRequestHandler):
    server_version = "AuthoringInboxFixture/1.0"

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/":
            account = self._account_from_cookie()
            if account:
                self._redirect("/inbox")
                return
            self._html(
                """
                <form method="post" action="/login">
                  <input id="username" name="username" />
                  <input id="password" name="password" type="password" />
                  <button id="login" type="submit">登录</button>
                </form>
                """
            )
            return
        if self.path == "/inbox":
            account = self._require_account()
            if not account:
                return
            messages = _ACCOUNTS[account]["messages"]
            links = "".join(
                f'<li><a class="invoice-mail" href="/message/{index}">{subject}</a></li>'
                for index, (subject, _filename, _content) in enumerate(messages)
            )
            self._html(f'<main id="inbox"><ul>{links}</ul></main>')
            return
        if self.path.startswith("/message/"):
            account = self._require_account()
            if not account:
                return
            index = int(self.path.rsplit("/", 1)[-1])
            subject, _filename, _content = _ACCOUNTS[account]["messages"][index]
            self._html(
                f'<article><h1>{subject}</h1>'
                f'<a id="download-attachment" href="/attachment/{index}">下载附件</a></article>'
            )
            return
        if self.path.startswith("/attachment/"):
            account = self._require_account()
            if not account:
                return
            index = int(self.path.rsplit("/", 1)[-1])
            _subject, filename, row = _ACCOUNTS[account]["messages"][index]
            content = f"order_no,biz_date,amount\n{row}".encode()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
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


def _compiled_playbook(base_url: str) -> dict[str, object]:
    traces = [
        {"outcome": "success", "action": "navigate", "action_input": {"url": base_url}},
        {
            "outcome": "success",
            "action": "fill",
            "action_input": {"sensitive": True, "credential_field": "username"},
            "selector_evidence": {"id": "username"},
        },
        {
            "outcome": "success",
            "action": "fill",
            "action_input": {"sensitive": True, "credential_field": "password"},
            "selector_evidence": {"id": "password"},
        },
        {
            "outcome": "success",
            "action": "click",
            "action_input": {},
            "selector_evidence": {"id": "login"},
        },
        {
            "outcome": "success",
            "action": "click",
            "action_input": {
                "selector": 'a.invoice-mail:has-text("电子发票")',
                "timeout_ms": 10000,
            },
        },
        {
            "outcome": "success",
            "action": "download",
            "action_input": {
                "selector": "#download-attachment",
                "timeout_ms": 10000,
                "download_timeout_ms": 10000,
            },
        },
        {
            "outcome": "success",
            "action": "parse_table",
            "action_input": {"source": "last_download", "format": "csv"},
        },
    ]
    result_contract = {
        "playbook_id": "latest-electronic-invoice-attachment",
        "title": "下载最新电子发票邮件附件",
        "platform": "mail-fixture",
        "business_object": "electronic_invoice",
        "fields": [
            {"name": "order_no", "type": "string", "semantic_name": "单号"},
            {"name": "biz_date", "type": "date", "semantic_name": "业务日期"},
            {"name": "amount", "type": "decimal", "semantic_name": "金额"},
        ],
        "item_key_fields": ["order_no"],
        "date_field": "biz_date",
        "amount_field": "amount",
        "logged_in_selector": "#inbox",
    }
    body, _summary = compile_playbook(
        session={"natural_language_goal": "下载最新电子发票邮件附件"},
        traces=traces,
        result_contract=result_contract,
    )
    return body


def test_same_playbook_downloads_latest_invoice_for_two_accounts(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _InboxHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}/"
    playbook = _compiled_playbook(base_url)
    serialized = json.dumps(playbook, ensure_ascii=False)
    config = PlaywrightRunConfig(
        profile_root=str(tmp_path / "profiles"),
        download_root=str(tmp_path / "downloads"),
        headless=True,
        timezone_id="Asia/Shanghai",
        browser_channel="chrome",
        step_delay_min_ms=0,
        step_delay_max_ms=0,
        click_delay_min_ms=0,
        click_delay_max_ms=0,
        type_delay_ms=0,
    )

    try:
        assert "电子发票" in serialized
        assert "阿里云" not in serialized
        assert "第五封" not in serialized
        assert "password-a" not in serialized
        assert "password-b" not in serialized

        results = {}
        for account_name, expected_order in (
            ("account-a", "A-NEW"),
            ("account-b", "B-NEW"),
        ):
            result = run_playbook_with_playwright(
                {
                    "job_id": f"verify-{account_name}",
                    "shop_id": account_name,
                    "playbook_id": "latest-electronic-invoice-attachment",
                    "playbook_version": "draft",
                    "playbook_body": playbook,
                    "params": {
                        "biz_date": "2026-07-17",
                        "login_username": account_name,
                        "login_password": _ACCOUNTS[account_name]["password"],
                    },
                    "runtime_profile_ref": f"profile-{account_name}",
                },
                config=config,
            )
            results[account_name] = result
            assert result["status"] == "success", result
            assert len(result["capture_files"]) == 1
            assert result["records"][0]["payload"]["order_no"] == expected_order

        assert results["account-a"]["records"] != results["account-b"]["records"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
