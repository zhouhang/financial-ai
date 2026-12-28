from __future__ import annotations

import base64
import contextlib
import hashlib
import re
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

from finance_browser_agent.authoring.challenge_detection import classify_challenge
from finance_browser_agent.chrome_launcher import launch_chrome
from finance_browser_agent.playwright_runner import (
    PlaywrightRunConfig,
    _execute_action,
    _profile_file_lock,
    _set_browser_window_bounds,
    build_user_data_dir,
    sanitize_profile_key,
)


_INTERACTIVE_SELECTOR = "a,button,input,textarea,select,[role],[contenteditable='true'],[tabindex]"
_INTERACTIVE_FIELDS = (
    "tag", "text", "selector", "role", "type", "name", "placeholder", "id", "test_id",
    "accessible_name", "autocomplete",
)
_PLAYBOOK_ACTIONS = {
    "navigate", "navigate_to_href", "click", "click_if_present", "fill", "press", "ensure_page_ready", "set_date",
    "set_range_calendar_day", "wait_for", "wait_ms", "extract_text", "extract_summary",
    "stop_if_summary_zero", "select_checkboxes", "download", "download_history_file",
    "save_current_document",
    "download_qianniu_export_report", "download_bill_summary_detail_files", "parse_table",
    "paginate_capture_json", "assert",
}
_INTERACTIVE_SCRIPT = r"""
elements => elements.filter(element => {
  const style = window.getComputedStyle(element);
  const rect = element.getBoundingClientRect();
  return style.visibility !== 'hidden' && style.display !== 'none' && rect.width > 0 && rect.height > 0;
}).slice(0, 500).map((element, index) => {
  const tag = element.tagName.toLowerCase();
  const id = element.id ? `#${CSS.escape(element.id)}` : '';
  const testId = element.getAttribute('data-testid');
  const name = element.getAttribute('name');
  const ariaLabel = (element.getAttribute('aria-label') || '').trim();
  const role = (element.getAttribute('role') || '').trim();
  const exposesFormValue = tag === 'input' || tag === 'textarea';
  const text = (exposesFormValue ? ariaLabel : (element.innerText || ariaLabel || ''))
    .trim().replace(/\s+/g, ' ');
  const quoted = value => value.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  let selector = id;
  if (!selector && testId) selector = `[data-testid="${CSS.escape(testId)}"]`;
  if (!selector && name) selector = `${tag}[name="${CSS.escape(name)}"]`;
  if (!selector && ariaLabel) selector = `${tag}[aria-label="${quoted(ariaLabel)}"]`;
  if (!selector && role && text && text.length <= 80) selector = `[role="${quoted(role)}"]:has-text("${quoted(text)}")`;
  if (!selector && text && text.length <= 80) selector = `${tag}:has-text("${quoted(text)}")`;
  if (!selector) selector = `${tag}:nth-of-type(${index + 1})`;
  return {
    tag,
    text: text.slice(0, 500),
    selector,
    role,
    type: element.getAttribute('type') || '',
    name: name || '',
    placeholder: element.getAttribute('placeholder') || '',
  };
})
"""
_PAGE_SNAPSHOT_SCRIPT = r"""
() => {
  if (!document.documentElement) return {dom: '', visible_text: ''};
  const root = document.documentElement.cloneNode(true);
  root.querySelectorAll('input,textarea').forEach(element => {
    element.removeAttribute('value');
    if (element.tagName.toLowerCase() === 'textarea') element.textContent = '';
  });
  const body = root.querySelector('body');
  return {
    dom: root.outerHTML,
    visible_text: body ? (body.innerText || body.textContent || '') : '',
  };
}
"""

_PASSWORD_TOKENS = {"password", "passwd", "pwd", "secret"}
_USERNAME_TOKENS = {
    "user", "username", "userid", "account", "email", "mobile", "phone", "login", "loginid",
    "signin",
}
_BUSINESS_TOKENS = {"passenger", "billing", "shipping", "recipient", "contact", "notification"}
_VERIFICATION_MARKERS = (
    "captcha", "verify", "verification", "sms", "otp", "code", "验证码", "校验码",
)


def _safe_interactive_elements(value: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for element in value if isinstance(value, list) else []:
        if not isinstance(element, dict):
            continue
        safe = {field: element[field] for field in _INTERACTIVE_FIELDS if field in element}
        if str(safe.get("tag") or "").lower() in {"input", "textarea"}:
            safe.pop("text", None)
        result.append(safe)
    return result


def _human_input_marker(evidence: dict[str, Any]) -> str:
    return " ".join(
        re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(evidence.get(field) or "")).lower()
        for field in (
            "id", "test_id", "name", "role", "accessible_name", "placeholder", "type",
            "autocomplete",
        )
    )


def _human_login_credential_field(evidence: dict[str, Any]) -> str:
    marker = _human_input_marker(evidence)
    tokens = set(token for token in re.split(r"[^a-z0-9]+", marker) if token)
    field_type = str(evidence.get("type") or "").lower()
    autocomplete = str(evidence.get("autocomplete") or "").lower()
    if (
        field_type == "password"
        or "password" in autocomplete
        or tokens.intersection(_PASSWORD_TOKENS)
        or "密码" in marker
        or "口令" in marker
    ):
        return "login_password"
    if tokens.intersection(_BUSINESS_TOKENS):
        return ""
    if (
        autocomplete == "username"
        or field_type in {"email", "tel"}
        or tokens.intersection(_USERNAME_TOKENS)
        or "用户名" in marker
        or "账号" in marker
        or "帐号" in marker
        or "手机号" in marker
    ):
        return "login_username"
    return ""


def _is_verification_target(evidence: dict[str, Any]) -> bool:
    marker = _human_input_marker(evidence)
    return any(item in marker for item in _VERIFICATION_MARKERS)


def _frame_element_selector(frame_id: str, frame_name: str) -> str:
    if frame_id.startswith("x-URS-iframe"):
        return "iframe[id^='x-URS-iframe']"
    if frame_id:
        escaped = frame_id.replace("\\", "\\\\").replace('"', '\\"')
        return f'iframe[id="{escaped}"]'
    if frame_name:
        escaped = frame_name.replace("\\", "\\\\").replace('"', '\\"')
        return f'iframe[name="{escaped}"]'
    return "iframe"


class AuthoringBrowserSession:
    """A persistent, synchronous Playwright session owned by one authoring thread."""

    def __init__(
        self,
        *,
        page: Any,
        config: PlaywrightRunConfig | None = None,
        playwright: Any = None,
        browser: Any = None,
        context: Any = None,
        chrome: Any = None,
        profile_lock: contextlib.AbstractContextManager | None = None,
        owns_resources: bool = False,
        download_dir: Path | None = None,
    ) -> None:
        self.page = page
        self.config = config or PlaywrightRunConfig.from_env()
        self._playwright = playwright
        self._browser = browser
        self._context = context
        self._chrome = chrome
        self._profile_lock = profile_lock
        self._owns_resources = owns_resources
        self._download_dir = download_dir or Path(self.config.download_root) / "authoring"
        self._download_dir.mkdir(parents=True, exist_ok=True)
        self._frame_id = 0
        self._closed = False
        self._known_page_ids = {id(candidate) for candidate in self._context_pages()}

    @classmethod
    def open(
        cls,
        *,
        browser_profile_reference: str,
        config: PlaywrightRunConfig | None = None,
    ) -> "AuthoringBrowserSession":
        run_config = config or PlaywrightRunConfig.from_env()
        user_data_dir = build_user_data_dir(
            config=run_config,
            shop_id=browser_profile_reference,
            runtime_profile_ref=browser_profile_reference,
        )
        download_dir = (
            Path(run_config.download_root)
            / "authoring"
            / sanitize_profile_key(browser_profile_reference)
        )
        download_dir.mkdir(parents=True, exist_ok=True)
        profile_lock = _profile_file_lock(user_data_dir)
        profile_lock.__enter__()
        chrome = playwright = browser = None
        try:
            chrome = launch_chrome(
                user_data_dir=user_data_dir,
                headless=run_config.headless,
                channel=run_config.browser_channel,
                timezone_id=run_config.timezone_id,
                window_width=run_config.window_width,
                window_height=run_config.window_height,
                window_x=run_config.window_x,
                window_y=run_config.window_y,
            )
            playwright = sync_playwright().start()
            browser = playwright.chromium.connect_over_cdp(chrome.cdp_url)
            context = browser.contexts[0] if browser.contexts else browser.new_context(accept_downloads=True)
            page = context.pages[0] if context.pages else context.new_page()
            _set_browser_window_bounds(page, run_config)
            return cls(
                page=page,
                config=run_config,
                playwright=playwright,
                browser=browser,
                context=context,
                chrome=chrome,
                profile_lock=profile_lock,
                owns_resources=True,
                download_dir=download_dir,
            )
        except Exception:
            if browser is not None:
                with contextlib.suppress(Exception):
                    browser.close()
            if playwright is not None:
                with contextlib.suppress(Exception):
                    playwright.stop()
            if chrome is not None:
                with contextlib.suppress(Exception):
                    chrome.terminate()
            profile_lock.__exit__(None, None, None)
            raise

    @classmethod
    def from_page(cls, page: Any) -> "AuthoringBrowserSession":
        return cls(page=page, owns_resources=False)

    def observe_page(self) -> dict[str, Any]:
        self._ensure_active_page()
        screenshot = self.page.screenshot(type="jpeg", quality=60, full_page=False)
        snapshot = self.page.evaluate(_PAGE_SNAPSHOT_SCRIPT)
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        interactive = _safe_interactive_elements(
            self.page.locator(_INTERACTIVE_SELECTOR).evaluate_all(_INTERACTIVE_SCRIPT)
        )
        frames = []
        for frame in list(getattr(self.page, "frames", []) or [])[1:]:
            try:
                element = frame.frame_element()
                frame_id = str(element.get_attribute("id") or "")
                frame_name = str(element.get_attribute("name") or "")
                frame_src = str(element.get_attribute("src") or "")
                frame_selector = _frame_element_selector(frame_id, frame_name)
                frame_snapshot = frame.evaluate(_PAGE_SNAPSHOT_SCRIPT)
                frame_snapshot = frame_snapshot if isinstance(frame_snapshot, dict) else {}
                frame_interactive = _safe_interactive_elements(
                    frame.locator(_INTERACTIVE_SELECTOR).evaluate_all(_INTERACTIVE_SCRIPT)
                )
                frames.append({
                    "frame_selector": frame_selector,
                    "url": str(frame.url or frame_src),
                    "name": frame_name,
                    "visible_text": str(frame_snapshot.get("visible_text") or "")[:5000],
                    "interactive_elements": frame_interactive,
                })
            except Exception:
                continue
        return {
            "url": str(self.page.url or ""),
            "title": str(self.page.title() or ""),
            "dom": str(snapshot.get("dom") or ""),
            "visible_text": str(snapshot.get("visible_text") or ""),
            "interactive_elements": interactive,
            "frames": frames,
            "screenshot_base64": base64.b64encode(screenshot).decode("ascii"),
            "screenshot_mime": "image/jpeg",
        }

    def challenge_contexts(self) -> list[Any]:
        self._ensure_active_page()
        result = [self.page]
        for frame in list(getattr(self.page, "frames", []) or []):
            if frame is not self.page:
                result.append(frame)
        return result

    @property
    def chrome_handle(self) -> Any:
        return self._chrome

    def detect_challenge(self) -> str:
        visible_texts: list[str] = []
        for context in self.challenge_contexts():
            try:
                visible_texts.append(
                    str(
                        context.locator("body").first.inner_text(
                            timeout=2000
                        )
                        or ""
                    )
                )
            except Exception:
                continue
        return classify_challenge(visible_texts)

    def _context_pages(self) -> list[Any]:
        context = self._context or getattr(self.page, "context", None)
        return list(getattr(context, "pages", []) or []) if context is not None else []

    @staticmethod
    def _page_is_closed(page: Any) -> bool:
        if page is None:
            return True
        is_closed = getattr(page, "is_closed", None)
        if not callable(is_closed):
            return False
        try:
            return bool(is_closed())
        except Exception:
            return True

    def _open_context_pages(self) -> list[Any]:
        return [page for page in self._context_pages() if not self._page_is_closed(page)]

    def _activate_page(self, page: Any) -> None:
        self.page = page
        self._known_page_ids.add(id(page))
        with contextlib.suppress(Exception):
            page.wait_for_load_state("domcontentloaded", timeout=5000)
        with contextlib.suppress(Exception):
            page.bring_to_front()

    def _ensure_active_page(self, *, adopt_unseen: bool = True) -> bool:
        open_pages = self._open_context_pages()
        unseen_pages = [
            page for page in open_pages
            if id(page) not in self._known_page_ids
        ]
        if adopt_unseen and unseen_pages:
            self._known_page_ids.update(id(page) for page in unseen_pages)
            self._activate_page(unseen_pages[-1])
            return True
        current_is_open = not self._page_is_closed(self.page)
        current_is_available = any(page is self.page for page in open_pages)
        if current_is_open and (current_is_available or not open_pages):
            return False
        if open_pages:
            self._activate_page(open_pages[-1])
            return True
        raise RuntimeError("authoring browser has no open page")

    def _adopt_new_page(
        self,
        previous_pages: list[Any],
        *,
        wait_timeout_ms: int = 0,
    ) -> bool:
        previous_ids = {id(page) for page in previous_pages}
        deadline = time.monotonic() + max(0, wait_timeout_ms) / 1000
        new_pages: list[Any] = []
        while True:
            new_pages = [
                page for page in self._open_context_pages()
                if id(page) not in previous_ids
            ]
            if new_pages or time.monotonic() >= deadline:
                break
            wait_page = None if self._page_is_closed(self.page) else self.page
            if wait_page is None:
                open_pages = self._open_context_pages()
                wait_page = open_pages[-1] if open_pages else None
            wait_for_timeout = getattr(wait_page, "wait_for_timeout", None)
            if not callable(wait_for_timeout):
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
                continue
            try:
                wait_for_timeout(
                    min(100, max(1, int((deadline - time.monotonic()) * 1000)))
                )
            except Exception:
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        if not new_pages:
            return False
        self._known_page_ids.update(id(page) for page in new_pages)
        self._activate_page(new_pages[-1])
        return True

    def execute_action(self, action: str, **input_data: Any) -> dict[str, Any]:
        if action not in _PLAYBOOK_ACTIONS:
            raise ValueError(f"unsupported authoring action: {action}")
        self._ensure_active_page()
        step = {"id": f"authoring_{action}", "action": action, **input_data}
        before_url = str(self.page.url or "")
        previous_pages = self._context_pages()
        wait_timeout_ms = 3000 if action == "download" else (
            1500 if action in {"click", "click_if_present", "press"} else 0
        )
        try:
            action_result = _execute_action(
                self.page,
                step,
                params={},
                extracted={},
                capture_files=[],
                download_dir=self._download_dir,
                run_config=self.config,
                chrome=self._chrome,
                overlays=[],
            )
        except Exception:
            self._adopt_new_page(previous_pages, wait_timeout_ms=wait_timeout_ms)
            with contextlib.suppress(Exception):
                self._ensure_active_page()
            raise
        opened_new_page = self._adopt_new_page(
            previous_pages,
            wait_timeout_ms=wait_timeout_ms,
        )
        result = {
            "success": True,
            "action": action,
            "before_url": before_url,
            "after_url": str(self.page.url or ""),
        }
        if opened_new_page:
            result["opened_new_page"] = True
        rows = action_result.get("rows") if isinstance(action_result, dict) else None
        if isinstance(rows, list):
            result["row_count"] = len(rows)
            result["columns"] = list(rows[0]) if rows and isinstance(rows[0], dict) else []
        return result

    def state_summary(self) -> dict[str, Any]:
        self._ensure_active_page()
        content = str(self.page.content() or "")
        return {
            "url": str(self.page.url or ""),
            "title": str(self.page.title() or ""),
            "page_fingerprint": hashlib.sha256(content.encode("utf-8")).hexdigest()[:24],
        }

    def selector_evidence(self, selector: str, *, frame_selector: str = "") -> dict[str, Any]:
        self._ensure_active_page()
        selector = str(selector or "").strip()
        if not selector:
            return {}
        scope = self.page.frame_locator(frame_selector) if frame_selector else self.page
        locator = scope.locator(selector).first
        try:
            return locator.evaluate(
                """element => ({
                    selector: '',
                    tag: element.tagName.toLowerCase(),
                    id: element.id || '',
                    test_id: element.getAttribute('data-testid') || '',
                    name: element.getAttribute('name') || '',
                    role: element.getAttribute('role') || '',
                    accessible_name: element.getAttribute('aria-label') || '',
                    text: ['input', 'textarea'].includes(element.tagName.toLowerCase())
                        ? '' : (element.innerText || '').trim().slice(0, 120),
                    type: element.getAttribute('type') || ''
                })"""
            )
        except Exception:
            return {"selector": selector, "frame_selector": frame_selector}

    def handle_human_input(self, event: dict[str, Any]) -> dict[str, Any]:
        kind = str(event.get("kind") or "")
        before = self.state_summary()
        evidence: dict[str, Any] = {}
        action = ""
        action_input: dict[str, Any] = {}
        if kind in {"click", "move", "wheel"}:
            x = float(event.get("x") or 0)
            y = float(event.get("y") or 0)
            if kind == "move":
                self.page.mouse.move(x, y)
                return {"trace": None}
            if kind == "wheel":
                self.page.mouse.wheel(float(event.get("delta_x") or 0), float(event.get("delta_y") or 0))
                return {"trace": None}
            evidence = self.page.evaluate(
                """({x,y}) => { const e=document.elementFromPoint(x,y); if(!e) return {};
                return {tag:e.tagName.toLowerCase(),id:e.id||'',test_id:e.getAttribute('data-testid')||'',
                name:e.getAttribute('name')||'',role:e.getAttribute('role')||'',
                accessible_name:e.getAttribute('aria-label')||'',type:e.getAttribute('type')||'',
                text:['input','textarea'].includes(e.tagName.toLowerCase())
                    ? '' : (e.innerText||'').trim().slice(0,120)} }""",
                {"x": x, "y": y},
            )
            self.page.mouse.click(x, y, button=str(event.get("button") or "left"))
            action = "click"
            action_input = {"selector": ""}
        elif kind == "type":
            evidence = self.page.evaluate(
                """() => { const e=document.activeElement; if(!e) return {};
                return {tag:e.tagName.toLowerCase(),id:e.id||'',test_id:e.getAttribute('data-testid')||'',
                name:e.getAttribute('name')||'',role:e.getAttribute('role')||'',
                accessible_name:e.getAttribute('aria-label')||'',placeholder:e.getAttribute('placeholder')||'',
                type:e.getAttribute('type')||'',autocomplete:e.getAttribute('autocomplete')||''} }"""
            )
            text = str(event.get("text") or "")
            self.page.keyboard.type(text)
            action = "fill"
            is_verification = _is_verification_target(evidence)
            credential_field = "" if is_verification else _human_login_credential_field(evidence)
            sensitive = bool(credential_field or is_verification)
            action_input = {"selector": "", "sensitive": sensitive}
            if credential_field:
                action_input["credential_field"] = credential_field.removeprefix("login_")
            outcome = "excluded" if is_verification else "success"
            result = {"trace": {"actor": "admin", "action": action, "action_input": action_input,
                "selector_evidence": evidence, "before_state": before, "after_state": self.state_summary(),
                "outcome": outcome, "exclusion_reason": "risk_verification" if is_verification else ""}}
            if credential_field:
                current_value = self.page.evaluate(
                    """() => { const e=document.activeElement;
                    return e && ['input','textarea'].includes(e.tagName.toLowerCase())
                        ? String(e.value || '') : '' }"""
                )
                result["credential"] = {
                    "field": credential_field,
                    "value": str(current_value or ""),
                }
            if sensitive:
                result["sensitive_value"] = str(
                    result.get("credential", {}).get("value") or text
                )
            return result
        elif kind == "key":
            evidence = self.page.evaluate(
                """() => { const e=document.activeElement; if(!e) return {};
                return {tag:e.tagName.toLowerCase(),id:e.id||'',test_id:e.getAttribute('data-testid')||'',
                name:e.getAttribute('name')||'',role:e.getAttribute('role')||'',
                accessible_name:e.getAttribute('aria-label')||'',placeholder:e.getAttribute('placeholder')||'',
                type:e.getAttribute('type')||'',autocomplete:e.getAttribute('autocomplete')||''} }"""
            )
            credential_field = "" if _is_verification_target(evidence) else _human_login_credential_field(evidence)
            if not credential_field:
                self.page.keyboard.press(str(event.get("key") or ""))
                return {"trace": None}
            previous_value = self.page.evaluate(
                """() => { const e=document.activeElement;
                return e && ['input','textarea'].includes(e.tagName.toLowerCase())
                    ? String(e.value || '') : '' }"""
            )
            key = str(event.get("key") or "")
            self.page.keyboard.press(key)
            current_value = previous_value
            if key in {"Backspace", "Delete"}:
                with contextlib.suppress(Exception):
                    current_value = self.page.evaluate(
                        """() => { const e=document.activeElement;
                        return e && ['input','textarea'].includes(e.tagName.toLowerCase())
                            ? String(e.value || '') : '' }"""
                    )
            return {
                "trace": None,
                "credential": {
                    "field": credential_field,
                    "value": str(current_value or ""),
                },
                "sensitive_value": str(current_value or ""),
            }
        else:
            raise ValueError(f"unsupported human input: {kind}")
        return {"trace": {"actor": "admin", "action": action, "action_input": action_input,
            "selector_evidence": evidence, "before_state": before, "after_state": self.state_summary(),
            "outcome": "success", "exclusion_reason": ""}}

    def capture_frame(self) -> dict[str, Any]:
        self._ensure_active_page()
        data = self.page.screenshot(type="jpeg", quality=45, full_page=False)
        viewport = getattr(self.page, "viewport_size", None) or {}
        if not viewport:
            viewport = self.page.evaluate(
                "() => ({width: window.innerWidth, height: window.innerHeight})"
            )
        self._frame_id += 1
        return {
            "frame_id": self._frame_id,
            "mime": "image/jpeg",
            "width": int(viewport.get("width") or 0),
            "height": int(viewport.get("height") or 0),
            "data": base64.b64encode(data).decode("ascii"),
        }

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if not self._owns_resources:
            return
        if self._browser is not None:
            with contextlib.suppress(Exception):
                self._browser.close()
        if self._playwright is not None:
            with contextlib.suppress(Exception):
                self._playwright.stop()
        if self._chrome is not None:
            with contextlib.suppress(Exception):
                self._chrome.terminate()
        if self._profile_lock is not None:
            with contextlib.suppress(Exception):
                self._profile_lock.__exit__(None, None, None)
