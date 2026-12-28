from __future__ import annotations

import asyncio
import contextlib
import logging
import json
import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from finance_browser_agent.authoring.browser_session import AuthoringBrowserSession
from finance_browser_agent.authoring.models import AuthoringRuntimeSettings
from finance_browser_agent.authoring.runtime import (
    AuthoringRuntime,
    ClaudeAuthoringRuntime,
    RuntimeRequest,
)
from finance_browser_agent.authoring.tools import BrowserActionToolServer

logger = logging.getLogger(__name__)

SendEvent = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]
SessionFactory = Callable[..., AuthoringBrowserSession]

_SYSTEM_PROMPT = """你是浏览器采集模板探索 Agent。
开始和每次页面变化后必须先调用 observe_page，再决定下一步。
只能使用提供的浏览器工具，不得使用 Bash、文件系统、任意 JavaScript、Web Search 或 computer-use。
选择器和动作必须能映射到确定性的 Playbook action。
执行时优先使用稳定的语义选择器（data-testid、name、aria-label、role、稳定可见文字），不得把时间戳、随机长 ID、nth-of-type 或账号专属资源 ID 当作可复用选择器。
不得在 replay_steps 中使用裸 `div:has-text(...)`、`section:has-text(...)` 或 `*:has-text(...)`，这类选择器会先命中包含整页文字的祖先容器。应结合 observe_page 返回的 role、稳定属性或类名限定目标，例如 `div[role="treeitem"]:has-text("收件箱")`；没有稳定结构属性时使用 Playwright `text=关键字` 命中最小文本节点。
用户目标明确要求“第 N 封/条/个/项/行”时，replay_steps 必须保留位置语义：在真实选择该记录的唯一一步写 `ordinal_target: true`，并使用稳定的可见列表项选择器加 Playwright `>> nth=N-1`。不得把本次第 N 条恰好出现的发件人、品牌、标题或内容当作重放选择器，也不得把 ordinal_target 标在侧栏等无关步骤。
只有当用户要求的可见结果已经在页面中出现后，才能调用 finish_exploration。
发现可采集结果后必须调用 preview_collection_result。表格或 JSON 数据使用 output_mode=records 并提交字段、主键、日期字段和金额字段；只下载文件的任务使用 output_mode=file，不要求虚构数据字段。
observe_page 返回 frames 时，iframe 内元素必须使用该 frame 的 frame_selector 调用 click、fill 或 wait_for，不要猜测主页面选择器。
基础工具不足时使用 playbook_action，但 action 必须是现有确定性 Playbook action。
记录型任务在提交候选前必须真实执行一次采集动作并成功：页面已有 HTML 表格时，使用 playbook_action(action=parse_table)，input_json 提供稳定表格 selector 和 field_map（结果字段名映射到可见列标题）；XHR/JSON 表格才使用 paginate_capture_json。不得只在 replay_steps 中虚构采集动作。parse_table 的相同参数必须写入 replay_steps。
点击按钮或链接会触发文件下载时必须调用 download 工具，不得使用普通 click；只有 download 成功返回后才能认为附件已下载。
附件列表里的单个下载链接即使只在悬停时可见，也应直接对带稳定附件类型或文件名模式的链接调用 download；download 会在链接不可见但存在 href 时使用当前登录会话直接保存文件。不得先用普通 click 打开附件。
附件打开成当前页 PDF、OFD、图片或其他浏览器文档且不触发下载事件时，调用 save_current_document 保存当前文档；成功后将相同动作写入 replay_steps。
只下载文件的目标在 download 成功后，应立即用 output_mode=file 调用 preview_collection_result，再调用 finish_exploration，不要继续无关页面探索。
只有 preview_collection_result 返回 success=true 后才能调用 finish_exploration；若候选校验失败，只修正错误指出的 replay_steps，不得改找其他邮件或重复已经成功的采集。
preview_collection_result 的 result_contract_json 必须包含 replay_steps：这是从初始网址重放当前最终目标的最短确定性动作序列，只保留最终有效路径，排除失败尝试、被用户纠正的旧动作和临时跳转。每个 replay_steps 元素必须把 action、selector、url、value、key、frame_selector 等字段直接放在同一层，禁止嵌套 params，也禁止写 playbook_action。登录必须合并成一个 login_if_needed 动作，使用稳定的 username_selector、password_selector、submit_selector，并通过 username_value_from=params.login_username、password_value_from=params.login_password 取值；若页面先提交账号再显示密码，还必须写 username_submit_selector；不得写入真实账号密码。搜索提交直接使用 press 动作。不得在 replay_steps 中写入会话 sid、邮件 ID、发票 ID、一次性 token 或具体账号专属 URL。用户要求任意品牌或宽泛类别时，重放选择器也不得绑定本次恰好出现的具体品牌。
replay_steps 第一项必须是本轮实际执行过的初始网址 navigate，不能用 navigate_to_href 代替，也不能因为当前浏览器已经登录而省略。
replay_steps 中每个 click、click_if_present、press、navigate_to_href 都必须按实际发生顺序对应本轮真实成功执行的动作；可以把动态选择器改写成同一元素的稳定 role/文字选择器，但禁止补写未成功执行的动作，禁止调整成功动作的先后顺序。
探索过程中实际遇到并处理过的确认弹窗、遮罩或“继续前往”页面属于最终路径的一部分，必须用稳定文字选择器写入 replay_steps；不一定每次出现的动作使用 click_if_present，避免重放时因弹窗存在或不存在而失败。
页面同时保留隐藏旧节点和可见新节点时，replay_steps 的 click、fill、wait_for、download 选择器必须使用 :visible 或其他稳定可见条件，不能依赖默认命中的第一个隐藏节点。
当链接使用 target=_blank、会弹出“继续前往”确认或包含账号相关的一次性目标 URL 时，replay_steps 不得记录该 URL，也不要依赖新标签页；使用 navigate_to_href 加稳定链接选择器，在每次重放时读取当前 href 并在受控页面内导航。
探索时若 click 返回 `opened_new_page: true`，浏览器工具已自动切换到新页面；必须立即 observe_page。若新页面是 PDF、OFD、图片或附件文档，直接调用 save_current_document，不要返回旧页反复点击链接。
遇到验证码、短信/OTP、扫码确认或风险验证时，必须立即调用 request_human_takeover 并停止本轮操作；不得只在文本中说明，也不得尝试绕过或切换其他验证方式。
不得把用户的宽泛条件擅自收窄为用户未提及的品牌、平台、组织或具体实体；只有用户明确说明或当前页面证据唯一确定时才能使用具体实体。
存在多个合理解释且页面证据不足时，必须停止操作并向用户询问，不得猜测。
"""
_REDACTION_MARKER = "[REDACTED]"
_REDACTED_EVENT_TYPES = {
    "authoring_assistant_delta",
    "authoring_done",
    "authoring_error",
    "authoring_result_candidate",
    "authoring_tool_completed",
    "authoring_trace",
    "authoring_validation_result",
}
_RELIABLE_EVENT_TYPES = {
    "authoring_status",
    "authoring_result_candidate",
    "authoring_validation_result",
    "authoring_handoff_requested",
}
_VERIFICATION_REQUEST_MARKERS = (
    "验证码", "短信验证", "二次验证", "扫码验证", "风险验证", "身份验证",
    "人机验证", "captcha", "verification code", "two-factor", "2fa", "otp",
)
_MANUAL_ACTION_MARKERS = (
    "人工接管", "人工处理", "手动处理", "需要您", "请您", "无法自动",
    "manual takeover", "take over", "human intervention",
)
_CREDENTIAL_LABEL_PATTERN = (
    r"(?:(?<![A-Za-z0-9_])"
    r"(?:login[_ -]?username|login[_ -]?password|user\s*name|username|account|"
    r"e-?mail|mailbox|password|passwd|pwd)"
    r"(?![A-Za-z0-9_])|用户名|用户账号|登录名|登录账号|账号|帐号|邮箱|电子邮箱|密码|口令)"
)
_CREDENTIAL_VALUE_PATTERN = (
    r"(?!\[REDACTED\]|\[已脱敏\])"
    r"(?:(?P<quote>[\"'`])(?P<quoted>[^\"'`\r\n]+)(?P=quote)|"
    r"(?P<plain>[^\s,，;；。!?！？]+))"
)
_COMPACT_CJK_VALUE = r"[\u3400-\u9fffA-Za-z0-9._%+@#$^&*()~=-]"
_COMPACT_CJK_DESCRIPTOR = r"(?:字段|输入框|设置|页面|规则|策略|说明)"
_EXPLICIT_SECRET_PATTERNS = (
    re.compile(
        rf"(?P<label>{_CREDENTIAL_LABEL_PATTERN})"
        rf"(?P<separator>\s*(?:\bis\b|[是为]|[:：=])\s*)"
        rf"{_CREDENTIAL_VALUE_PATTERN}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?P<prefix>^|[\n,，;；。!?！？]|\[REDACTED\]\s+)"
        rf"(?P<leading>\s*)(?P<label>{_CREDENTIAL_LABEL_PATTERN})"
        rf"(?P<separator>\s+){_CREDENTIAL_VALUE_PATTERN}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?P<label>{_CREDENTIAL_LABEL_PATTERN})(?P<separator>)"
        rf"(?P<plain>(?=[!-~]*[0-9@])[!-~]+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?P<label>用户名|用户账号|登录名|登录账号|账号|帐号|邮箱|电子邮箱|密码|口令)"
        r"(?P<separator>)(?P<plain>[A-Za-z][A-Za-z0-9._%+@-]*)"
        r"(?=$|[\s,，;；。!?！？])",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?P<prefix>^|[\n,，;；。!?！？])(?P<leading>\s*)"
        rf"(?P<label>用户名|用户账号|登录名|登录账号|账号|帐号)"
        rf"(?P<separator>)(?P<plain>(?!{_COMPACT_CJK_DESCRIPTOR})"
        rf"(?=[^\s,，;；。!?！？]*[\u3400-\u9fff]){_COMPACT_CJK_VALUE}{{1,64}})"
        r"(?=$|[\s,，;；。!?！？])",
    ),
    re.compile(
        rf"(?P<prefix>^|[\n,，;；。!?！？])(?P<leading>\s*)"
        rf"(?P<label>登录密码|密码|口令)(?P<separator>)"
        rf"(?P<plain>(?!{_COMPACT_CJK_DESCRIPTOR})"
        rf"(?=[^\s,，;；。!?！？]*[\u3400-\u9fff])"
        rf"{_COMPACT_CJK_VALUE}{{2,128}})(?=$|[\s,，;；。!?！？])",
    ),
)


@dataclass
class _AuthoringState:
    session_id: str
    profile_reference: str
    original_goal: str = field(repr=False)
    model: str
    model_base_url: str
    model_token: str = field(repr=False)
    executor: ThreadPoolExecutor
    runtime_config_dir: tempfile.TemporaryDirectory[str] = field(repr=False)
    session: AuthoringBrowserSession | None = None
    tools: BrowserActionToolServer | None = None
    provider_session_id: str = ""
    tool_names: dict[str, str] = field(default_factory=dict)
    validation_params: dict[str, str] = field(default_factory=dict, repr=False)
    redaction_values: set[str] = field(default_factory=set, repr=False)
    successful_actions: list[dict[str, Any]] = field(default_factory=list, repr=False)
    current_goal: str = field(default="", repr=False)
    user_messages: list[str] = field(default_factory=list, repr=False)
    instruction_revision: int = 1
    run_generation: int = 1
    active_task: asyncio.Task[None] | None = None
    restart_task: asyncio.Task[None] | None = None
    restart_pending: bool = False
    result_candidate_emitted: bool = False
    human_takeover_requested: bool = False
    latest_assistant_text: str = field(default="", repr=False)
    restart_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    validation_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cleanup_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    validation_tasks: set[asyncio.Task[Any]] = field(default_factory=set, repr=False)
    validation_runner_task: asyncio.Task[Any] | None = field(default=None, repr=False)
    validation_cancel_event: threading.Event | None = field(default=None, repr=False)
    handoff_task: asyncio.Task[None] | None = field(default=None, repr=False)
    handoff_cancel_event: threading.Event | None = field(default=None, repr=False)
    frame_task: asyncio.Task[None] | None = None
    open_future: asyncio.Future[Any] | None = None
    closed: bool = False
    ready: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class _RecoveryOpenOwnership:
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    cancelled: bool = False
    result_committed: bool = False

    def commit_result(self, *, state_closed: bool) -> bool:
        with self.lock:
            if self.cancelled or state_closed:
                return False
            self.result_committed = True
            return True

    def cancel(self) -> bool:
        with self.lock:
            self.cancelled = True
            return self.result_committed

    def is_abandoned(self, *, state_closed: bool) -> bool:
        with self.lock:
            return self.cancelled or state_closed


def _extract_explicit_secrets(text: str) -> set[str]:
    result: set[str] = set()
    working = str(text or "")
    for pattern in _EXPLICIT_SECRET_PATTERNS:
        while True:
            matched = False

            def replace(match: re.Match[str]) -> str:
                nonlocal matched
                matched = True
                groups = match.groupdict()
                value = str(groups.get("quoted") or groups.get("plain") or "").strip()
                if value:
                    result.add(value)
                return (
                    f"{groups.get('prefix') or ''}{groups.get('leading') or ''}"
                    f"{groups.get('label') or ''}{groups.get('separator') or ''}"
                    f"{_REDACTION_MARKER}"
                )

            updated = pattern.sub(replace, working)
            if not matched or updated == working:
                break
            working = updated
    return result


def _assistant_requests_human_takeover(text: str) -> bool:
    normalized = str(text or "").strip().lower()
    return bool(normalized) and any(
        marker in normalized for marker in _VERIFICATION_REQUEST_MARKERS
    ) and any(marker in normalized for marker in _MANUAL_ACTION_MARKERS)


def _redact_known_secrets(value: Any, secrets: set[str]) -> Any:
    known = sorted((secret for secret in secrets if secret), key=len, reverse=True)
    if not known:
        return value
    pattern = re.compile("|".join(re.escape(secret) for secret in known))

    def redact(item: Any) -> Any:
        if isinstance(item, str):
            return pattern.sub(_REDACTION_MARKER, item)
        if isinstance(item, dict):
            return {
                redact(key) if isinstance(key, str) else key: redact(nested)
                for key, nested in item.items()
            }
        if isinstance(item, list):
            return [redact(nested) for nested in item]
        if isinstance(item, tuple):
            return tuple(redact(nested) for nested in item)
        if isinstance(item, set):
            return {redact(nested) for nested in item}
        return item

    return redact(value)


def _build_multiturn_goal(state: _AuthoringState) -> str:
    lines = [f"原始目标：{state.original_goal}"]
    for index, message in enumerate(state.user_messages, start=1):
        lines.append(f"用户补充 {index}：{message}")
    latest_label = (
        f"用户补充 {len(state.user_messages)}"
        if state.user_messages
        else "原始目标"
    )
    lines.extend([
        "",
        f"{latest_label} 是当前最高优先级指令，覆盖所有与其冲突的旧理解和 Agent 推断。",
        "不得引入用户未明确提出、且当前页面证据不能唯一证明的品牌、平台、组织或实体。",
        "如果历史推断包含用户已经否定的实体，必须放弃该推断，不得继续据此操作。",
        "保留当前浏览器页面状态。继续前必须先调用 observe_page，再决定下一步。",
        "如果仍有多个合理解释且页面证据不足，停止操作并向用户询问，不得猜测。",
    ])
    return "\n".join(lines)


def _validation_error_message(
    result: dict[str, Any], playbook_body: dict[str, Any],
) -> str:
    if result.get("status") == "success":
        return ""
    error_info = result.get("error_info") if isinstance(result.get("error_info"), dict) else {}
    failed_step_id = str(error_info.get("step_id") or result.get("failed_step_id") or "")
    failed_action = str(
        error_info.get("action")
        or error_info.get("step_action")
        or result.get("failed_step_action")
        or ""
    ).strip().lower()
    if not failed_action and failed_step_id:
        for step in list(playbook_body.get("steps") or []):
            if isinstance(step, dict) and str(step.get("id") or "") == failed_step_id:
                failed_action = str(step.get("action") or "").strip().lower()
                break
    raw_error = " ".join(
        str(value or "")
        for value in (
            error_info.get("message"),
            result.get("error"),
            result.get("fail_reason"),
        )
    ).lower()
    if "login action missing resolved username or password" in raw_error:
        return "登录状态已失效，请重新登录后让 Agent 继续制作模板"
    fail_reason = str(result.get("fail_reason") or "").strip().upper()
    if failed_action == "download" or fail_reason.startswith("DOWNLOAD"):
        return "文件下载验证失败，请继续修复下载步骤"
    if (
        str(result.get("fail_reason") or "").upper() == "PAGE_CHANGED"
        or any(marker in raw_error for marker in ("selector", "page changed", "page_changed"))
    ):
        return "页面结构发生变化，模板需要继续修复"
    return "模板重放验证失败，请继续修复"


class BrowserTemplateAuthoringCoordinator:
    def __init__(
        self,
        *,
        send_event: SendEvent,
        runtime: AuthoringRuntime | None = None,
        session_factory: SessionFactory = AuthoringBrowserSession.open,
        settings: AuthoringRuntimeSettings | None = None,
        enabled: bool | None = None,
        frame_interval_seconds: float = 1.0,
        handoff_runner: Any = None,
    ) -> None:
        self._send_event = send_event
        self._runtime = runtime or ClaudeAuthoringRuntime()
        self._session_factory = session_factory
        self._settings = settings or AuthoringRuntimeSettings.from_env()
        self._enabled = self._settings.enabled if enabled is None else enabled
        self._frame_interval_seconds = max(0.05, frame_interval_seconds)
        self._handoff_runner = handoff_runner
        self._states: dict[str, _AuthoringState] = {}

    async def handle_event(self, event: dict[str, Any]) -> bool:
        event_name = str(event.get("event") or "")
        if not event_name.startswith("authoring_"):
            return False
        if event_name == "authoring_start":
            await self._start(event)
        elif event_name == "authoring_user_message":
            await self._continue(event, user_message=True)
        elif event_name == "authoring_resume":
            await self._continue(event, user_message=False)
        elif event_name == "authoring_pause":
            await self._pause(str(event.get("session_id") or ""))
        elif event_name == "authoring_takeover_start":
            await self._takeover(str(event.get("session_id") or ""))
        elif event_name == "authoring_takeover_end":
            await self._return_control(str(event.get("session_id") or ""))
        elif event_name == "authoring_human_input":
            await self._human_input(str(event.get("session_id") or ""), event.get("input") or {})
        elif event_name in {"authoring_replay", "authoring_sample_verify"}:
            await self._validate(event, "replay" if event_name == "authoring_replay" else "sample")
        elif event_name == "authoring_cancel":
            await self.cancel(str(event.get("session_id") or ""))
        else:
            await self._emit({
                "type": "authoring_error",
                "session_id": str(event.get("session_id") or ""),
                "error": f"unsupported authoring event: {event_name}",
            })
        return True

    async def _start(self, event: dict[str, Any]) -> None:
        session_id = str(event.get("session_id") or "").strip()
        if not session_id:
            return
        if not self._enabled:
            await self._emit({
                "type": "authoring_error",
                "session_id": session_id,
                "error": "browser template authoring is disabled on this agent",
            })
            return
        if session_id in self._states:
            await self._emit({
                "type": "authoring_error",
                "session_id": session_id,
                "error": "authoring session already exists",
            })
            return
        goal = str(event.get("natural_language_goal") or "").strip()
        regeneration_context = event.get("regeneration_context")
        runtime_goal = goal
        if isinstance(regeneration_context, dict) and regeneration_context:
            runtime_goal = f"{goal}\n\n这是旧模板和失败证据，只作为修复参考，不得直接假设仍然可用：\n{json.dumps(regeneration_context, ensure_ascii=False)}"
        state = _AuthoringState(
            session_id=session_id,
            profile_reference=str(event.get("browser_profile_reference") or session_id).strip()
            or session_id,
            original_goal=goal,
            current_goal=runtime_goal,
            model=str(event.get("model") or self._settings.model),
            model_base_url=str(event.get("model_base_url") or ""),
            model_token=str(event.get("model_token") or ""),
            executor=ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"authoring-{session_id[:8]}"),
            runtime_config_dir=tempfile.TemporaryDirectory(
                prefix=f"tally-browser-authoring-{session_id[:8]}-",
                ignore_cleanup_errors=True,
            ),
            instruction_revision=max(
                1, int(event.get("instruction_revision") or 1)
            ),
        )
        self._remember_secret(state, state.model_token)
        state.redaction_values.update(_extract_explicit_secrets(goal))
        self._states[session_id] = state
        await self._emit_status(state, "connecting_agent")
        state.active_task = asyncio.create_task(self._open_and_run(state))

    async def _open_and_run(self, state: _AuthoringState) -> None:
        try:
            loop = asyncio.get_running_loop()

            def open_session() -> AuthoringBrowserSession | None:
                session = self._session_factory(
                    browser_profile_reference=state.profile_reference,
                )
                if state.closed:
                    with contextlib.suppress(Exception):
                        session.close()
                    return None
                return session

            open_future = loop.run_in_executor(
                state.executor,
                open_session,
            )
            state.open_future = open_future
            session = await asyncio.shield(open_future)
            if state.open_future is open_future:
                state.open_future = None
            if session is None or state.closed:
                return
            state.session = session
            self._ensure_browser_bound(state)
            state.restart_pending = False
            await self._run_runtime_guarded(state, state.run_generation)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "authoring session failed: session_id=%s error=%s",
                state.session_id,
                _redact_known_secrets(str(exc), state.redaction_values),
            )
            error_message = (
                "Agent 操作超过 300 秒仍未完成。请人工接管当前页面，完成登录或修正页面操作后再交还 Agent。"
                if isinstance(exc, TimeoutError) else str(exc)
            )
            await self._emit({
                "type": "authoring_error",
                "session_id": state.session_id,
                "error": error_message or "浏览器模板制作失败",
            })
            await self._emit_status(state, "failed")
            await self._close_state(state)

    async def _run_runtime_guarded(
        self, state: _AuthoringState, generation: int
    ) -> None:
        try:
            await self._run_runtime(state, generation)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if state.closed or generation != state.run_generation:
                return
            logger.warning(
                "authoring runtime paused: session_id=%s generation=%s error=%s",
                state.session_id,
                generation,
                _redact_known_secrets(str(exc), state.redaction_values),
            )
            if isinstance(exc, TimeoutError):
                message = (
                    "Agent 长时间没有新进展，浏览器页面已保留。"
                    "请发送“继续”或补充、纠正操作。"
                )
            else:
                detail = str(
                    _redact_known_secrets(str(exc), state.redaction_values)
                ).strip() or "Agent 运行中断"
                message = f"本轮 Agent 执行已暂停：{detail}。浏览器页面已保留，可以继续补充或纠正。"
            if (
                not state.result_candidate_emitted
                and not state.human_takeover_requested
            ):
                await self._emit({
                    "type": "authoring_assistant_delta",
                    "session_id": state.session_id,
                    "text": message,
                })
                await self._emit_status(state, "paused")

    async def _run_runtime(self, state: _AuthoringState, generation: int) -> None:
        if state.tools is None:
            raise RuntimeError("authoring browser tools are not ready")
        if generation != state.run_generation:
            return
        self._bind_tools(
            state,
            instruction_revision=state.instruction_revision,
            run_generation=generation,
        )
        if state.tools is None:
            raise RuntimeError("authoring browser tools are not ready")
        state.result_candidate_emitted = False
        state.latest_assistant_text = ""
        await self._emit_status(state, "exploring")
        mcp_servers: dict[str, Any] = {}
        allowed_tools = state.tools.allowed_tool_names()
        if isinstance(self._runtime, ClaudeAuthoringRuntime):
            mcp_servers = state.tools.sdk_mcp_servers()
        request = RuntimeRequest(
            session_id=state.session_id,
            goal=state.current_goal,
            model=state.model,
            model_base_url=state.model_base_url,
            model_token=state.model_token,
            runtime_config_dir=state.runtime_config_dir.name,
            resume_session_id=state.provider_session_id,
            system_prompt=_SYSTEM_PROMPT,
            allowed_tools=allowed_tools,
            mcp_servers=mcp_servers,
            max_turns=self._settings.max_turns,
        )

        runtime_events = self._runtime.run(request).__aiter__()
        while True:
            try:
                runtime_event = await asyncio.wait_for(
                    anext(runtime_events),
                    timeout=self._settings.timeout_seconds,
                )
            except StopAsyncIteration:
                break
            await self._handle_runtime_event(state, runtime_event, generation)
            if state.human_takeover_requested:
                close_runtime = getattr(runtime_events, "aclose", None)
                if callable(close_runtime):
                    with contextlib.suppress(Exception):
                        await close_runtime()
                break
        if (
            not state.closed
            and generation == state.run_generation
            and not state.result_candidate_emitted
            and not state.human_takeover_requested
        ):
            await self._emit_status(state, "paused")

    async def _handle_runtime_event(
        self,
        state: _AuthoringState,
        runtime_event: dict[str, Any],
        generation: int,
    ) -> None:
        if generation != state.run_generation:
            return
        event_type = str(runtime_event.get("type") or "")
        if event_type == "provider_session":
            provider_session_id = str(runtime_event.get("session_id") or "")
            if not provider_session_id or provider_session_id == state.provider_session_id:
                return
            state.provider_session_id = provider_session_id
            await self._emit({
                "type": "authoring_provider_session",
                "session_id": state.session_id,
                "provider_session_id": state.provider_session_id,
            })
            return
        if event_type == "tool_call":
            tool_name = str(runtime_event.get("name") or "")
            call_id = str(runtime_event.get("id") or "")
            if call_id:
                state.tool_names[call_id] = tool_name
            await self._emit({
                "type": "authoring_tool_started",
                "session_id": state.session_id,
                "tool": tool_name,
                "tool_name": tool_name,
                "call_id": call_id,
            })
            return
        if event_type == "tool_result":
            is_error = bool(runtime_event.get("is_error", False))
            call_id = str(runtime_event.get("tool_use_id") or "")
            tool_name = state.tool_names.pop(call_id, "") if call_id else ""
            await self._emit({
                "type": "authoring_tool_completed",
                "session_id": state.session_id,
                "tool": tool_name,
                "tool_name": tool_name,
                "call_id": call_id,
                "success": not is_error,
                "error": str(runtime_event.get("content") or "工具执行失败") if is_error else "",
            })
            return
        if event_type == "error":
            raise RuntimeError(str(runtime_event.get("error") or "authoring runtime failed"))
        if event_type == "assistant_delta":
            state.latest_assistant_text = str(runtime_event.get("text") or "")
        elif (
            event_type == "done"
            and not state.result_candidate_emitted
            and not state.human_takeover_requested
            and _assistant_requests_human_takeover(state.latest_assistant_text)
        ):
            await self._request_human_takeover(state, state.latest_assistant_text)
        mapped_type = {
            "assistant_delta": "authoring_assistant_delta",
            "done": "authoring_done",
        }.get(event_type)
        if mapped_type:
            payload = dict(runtime_event)
            payload["type"] = mapped_type
            payload["session_id"] = state.session_id
            await self._emit(payload)

    async def _continue(self, event: dict[str, Any], *, user_message: bool) -> None:
        session_id = str(event.get("session_id") or "")
        state = self._states.get(session_id)
        if state is None or state.closed:
            await self._emit({
                "type": "authoring_error",
                "session_id": session_id,
                "error": "authoring session not found",
            })
            return
        refreshed_model_token = str(event.get("model_token") or "").strip()
        if refreshed_model_token:
            state.model_token = refreshed_model_token
            self._remember_secret(state, refreshed_model_token)
        if user_message:
            message = str(event.get("message") or event.get("natural_language_goal") or "").strip()
            if not message:
                return
            requested_revision = int(
                event.get("instruction_revision")
                or (state.instruction_revision + 1)
            )
            if requested_revision <= state.instruction_revision:
                return
            state.redaction_values.update(_extract_explicit_secrets(message))
            state.user_messages.append(message)
            state.current_goal = _build_multiturn_goal(state)
            state.instruction_revision = requested_revision
            state.run_generation += 1
            if state.human_takeover_requested:
                return
            if not state.ready.is_set():
                state.restart_pending = True
                return
            if state.active_task and not state.active_task.done():
                state.active_task.cancel()
            if state.restart_task is None or state.restart_task.done():
                state.restart_task = asyncio.create_task(self._restart_latest_runtime(state))
            return
        if state.human_takeover_requested:
            await self._emit_status(
                state,
                "human_control",
                control_actor="admin",
                message="请先完成安全验证，Agent 仍处于停止状态",
            )
            return
        if state.active_task and not state.active_task.done():
            await self._emit({
                "type": "authoring_error",
                "session_id": session_id,
                "error": "authoring session is already running",
            })
            return
        state.run_generation += 1
        state.active_task = asyncio.create_task(
            self._run_runtime_guarded(state, state.run_generation)
        )

    async def _restart_latest_runtime(self, state: _AuthoringState) -> None:
        async with state.restart_lock:
            while not state.closed:
                generation = state.run_generation
                task = state.active_task
                if task and not task.done() and task is not asyncio.current_task():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                await asyncio.sleep(0)
                if generation != state.run_generation:
                    continue
                if not state.ready.is_set():
                    state.restart_pending = True
                    return
                state.current_goal = _build_multiturn_goal(state)
                state.active_task = asyncio.create_task(
                    self._run_runtime_guarded(state, generation)
                )
                return

    async def _cancel_restart_task(self, state: _AuthoringState) -> None:
        state.restart_pending = False
        task = state.restart_task
        state.restart_task = None
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _pause(self, session_id: str) -> None:
        state = self._states.get(session_id)
        if state is None:
            return
        state.run_generation += 1
        await self._cancel_restart_task(state)
        task = state.active_task
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._await_open_session(state)
        if state.closed:
            return
        self._ensure_browser_bound(state)
        await self._emit_status(state, "paused")

    async def _takeover(self, session_id: str) -> None:
        await self._pause(session_id)
        state = self._states.get(session_id)
        if state is not None:
            state.human_takeover_requested = True
            await self._emit_status(state, "human_control", control_actor="admin")

    async def _return_control(self, session_id: str) -> None:
        state = self._states.get(session_id)
        if state is None:
            return
        if state.handoff_task is not None and not state.handoff_task.done():
            await self._emit_status(
                state,
                "human_control",
                control_actor="admin",
                message="请在远程接管页面点击“我已完成验证”",
            )
            return
        if state.session is not None:
            detect_challenge = getattr(state.session, "detect_challenge", None)
            if callable(detect_challenge):
                challenge_type = await self._call_in_session_thread(
                    state,
                    detect_challenge,
                )
                if challenge_type:
                    await self._emit_status(
                        state,
                        "human_control",
                        control_actor="admin",
                        message="安全验证尚未完成，Agent 保持停止",
                    )
                    return
        state.human_takeover_requested = False
        state.current_goal = (
            f"{_build_multiturn_goal(state)}\n"
            "管理员已完成人工操作。请重新观察当前页面，分析人工轨迹并继续原目标。"
        )
        await self._emit_status(state, "paused", control_actor="agent")

    async def _request_human_takeover(
        self,
        state: _AuthoringState,
        reason: str,
    ) -> None:
        if state.closed or state.human_takeover_requested:
            return
        state.human_takeover_requested = True
        challenge_type = "RISK_VERIFICATION"
        if state.session is not None:
            detect_challenge = getattr(state.session, "detect_challenge", None)
            if callable(detect_challenge):
                with contextlib.suppress(Exception):
                    detected = await self._call_in_session_thread(
                        state,
                        detect_challenge,
                    )
                    if str(detected or "") in {
                        "SLIDER_CAPTCHA",
                        "SMS_OTP",
                        "QR_CONFIRMATION",
                        "CAPTCHA",
                        "RISK_VERIFICATION",
                    }:
                        challenge_type = str(detected)
        logger.info(
            "authoring human takeover requested: session_id=%s challenge_type=%s",
            state.session_id,
            challenge_type,
        )
        await self._emit_status(
            state,
            "human_control",
            control_actor="admin",
            message="Agent 已停止操作，正在发送远程接管链接",
        )
        await self._emit({
            "type": "authoring_handoff_requested",
            "session_id": state.session_id,
            "instruction_revision": state.instruction_revision,
            "challenge_type": challenge_type,
        })
        if self._handoff_runner is not None:
            event_loop = asyncio.get_running_loop()
            cancel_event = threading.Event()
            state.handoff_cancel_event = cancel_event
            state.handoff_task = asyncio.create_task(
                self._wait_for_authoring_handoff(
                    state,
                    event_loop=event_loop,
                    cancel_event=cancel_event,
                )
            )

    async def _wait_for_authoring_handoff(
        self,
        state: _AuthoringState,
        *,
        event_loop: asyncio.AbstractEventLoop,
        cancel_event: threading.Event,
    ) -> None:
        current_task = asyncio.current_task()
        try:
            session = state.session
            if session is None or state.closed:
                return
            cleared = await self._call_in_session_thread(
                state,
                lambda: self._handoff_runner.run(
                    session=session,
                    session_id=state.session_id,
                    event_loop=event_loop,
                    cancel_event=cancel_event,
                ),
            )
            if (
                not cleared
                or cancel_event.is_set()
                or state.closed
                or state.session is not session
            ):
                if not state.closed and not cancel_event.is_set():
                    await self._emit_status(
                        state,
                        "human_control",
                        control_actor="admin",
                        message=(
                            "远程接管尚未完成，Agent 保持停止。"
                            "请重新打开接管链接完成验证。"
                        ),
                    )
                return
            active_task = state.active_task
            while (
                active_task is not None
                and active_task is not current_task
                and not active_task.done()
                and not state.closed
                and not cancel_event.is_set()
            ):
                await asyncio.sleep(0)
            if state.closed or cancel_event.is_set():
                return
            state.human_takeover_requested = False
            state.current_goal = (
                f"{_build_multiturn_goal(state)}\n"
                "管理员已完成安全验证。必须先重新调用 observe_page，"
                "确认当前页面状态后再继续原目标。"
            )
            state.run_generation += 1
            await self._emit_status(state, "paused", control_actor="agent")
            state.active_task = asyncio.create_task(
                self._run_runtime_guarded(state, state.run_generation)
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "authoring handoff stopped: session_id=%s error=%s",
                state.session_id,
                _redact_known_secrets(str(exc), state.redaction_values),
            )
            if not state.closed and not cancel_event.is_set():
                await self._emit_status(
                    state,
                    "human_control",
                    control_actor="admin",
                    message="远程接管连接中断，Agent 保持停止，请重试接管",
                )
        finally:
            if state.handoff_task is current_task:
                state.handoff_task = None
            if state.handoff_cancel_event is cancel_event:
                state.handoff_cancel_event = None

    async def _human_input(self, session_id: str, event: dict[str, Any]) -> None:
        state = self._states.get(session_id)
        if state is None or state.session is None:
            return
        result = await self._call_in_session_thread(state, lambda: state.session.handle_human_input(event))
        sensitive_value = str(result.get("sensitive_value") or "") if isinstance(result, dict) else ""
        credential = result.get("credential") if isinstance(result, dict) else None
        if isinstance(credential, dict):
            await self._retain_validation_credential(
                state,
                str(credential.get("field") or ""),
                str(credential.get("value") or ""),
            )
        elif sensitive_value:
            self._remember_secret(state, sensitive_value)
        trace = result.get("trace") if isinstance(result, dict) else None
        if isinstance(trace, dict):
            await self._emit({"type": "authoring_trace", "session_id": session_id, "trace": trace})

    async def _validate(self, event: dict[str, Any], validation_type: str) -> None:
        from finance_browser_agent.playwright_runner import run_playbook_with_playwright
        session_id = str(event.get("session_id") or "")
        state = self._states.get(session_id)
        if state is None:
            return
        current_task = asyncio.current_task()
        if current_task is not None:
            state.validation_tasks.add(current_task)
        try:
            async with state.validation_lock:
                if state.closed:
                    return
                params_snapshot = dict(state.validation_params)
                profile = str(event.get("browser_profile_reference") or state.profile_reference)
                draft_revision = int(event.get("draft_revision") or 0)
                body = event.get("playbook_body") if isinstance(event.get("playbook_body"), dict) else {}
                try:
                    await self._pause(session_id)
                    if state.closed:
                        return
                    state.ready.clear()
                    await self._discard_browser_session(state)
                    if state.closed:
                        return
                    await self._emit_status(state, "validating", control_actor="none")
                    validation_generation = state.run_generation
                    validation_cancel_event = threading.Event()
                    job = {
                        "job_id": f"authoring-{validation_type}-{session_id}",
                        "shop_id": profile,
                        "playbook_id": str(body.get("playbook_id") or "authoring-draft"),
                        "playbook_version": "draft",
                        "playbook_body": body,
                        "params": {
                            "biz_date": str(event.get("biz_date") or ""),
                            **params_snapshot,
                        },
                        "runtime_profile_ref": profile,
                        "cancel_event": validation_cancel_event,
                    }
                    state.validation_runner_task = current_task
                    state.validation_cancel_event = validation_cancel_event
                    try:
                        result = await self._call_in_session_thread(
                            state, lambda: run_playbook_with_playwright(job),
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception:  # noqa: BLE001
                        logger.warning(
                            "authoring validation runner failed: session_id=%s validation_type=%s",
                            session_id,
                            validation_type,
                        )
                        result = {"status": "failed", "fail_reason": "OTHER", "error_info": {}}
                    finally:
                        if state.validation_runner_task is current_task:
                            state.validation_runner_task = None
                            state.validation_cancel_event = None
                    if state.closed:
                        return
                    if (
                        state.run_generation != validation_generation
                        or state.restart_pending
                    ):
                        return
                    status = "success" if result.get("status") == "success" else "failed"
                    error_info = (
                        result.get("error_info")
                        if isinstance(result.get("error_info"), dict)
                        else {}
                    )
                    await self._emit({
                        "type": "authoring_validation_result", "session_id": session_id,
                        "validation_type": validation_type, "browser_profile_reference": profile,
                        "draft_revision": draft_revision,
                        "status": status,
                        "result_summary": {
                            "record_count": len(result.get("records") or []),
                            "capture_file_count": len(result.get("capture_files") or []),
                            "quality_summary": result.get("quality_summary") or {},
                        },
                        "failed_step_id": str(
                            error_info.get("step_id") or result.get("failed_step_id") or ""
                        ),
                        "error_message": _validation_error_message(result, body),
                    })
                finally:
                    if not state.closed and state.session is None:
                        await self._restore_validation_session(state)
        finally:
            if current_task is not None:
                state.validation_tasks.discard(current_task)

    async def _frame_loop(self, state: _AuthoringState) -> None:
        while not state.closed:
            try:
                if state.session is None:
                    return
                frame = await self._call_in_session_thread(state, state.session.capture_frame)
                await self._emit({
                    "type": "authoring_frame",
                    "session_id": state.session_id,
                    **frame,
                })
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "authoring frame capture stopped: session_id=%s error=%s",
                    state.session_id,
                    _redact_known_secrets(str(exc), state.redaction_values),
                )
                return
            await asyncio.sleep(self._frame_interval_seconds)

    async def wait(self, session_id: str) -> None:
        state = self._states.get(session_id)
        if state is None:
            return
        current_task = asyncio.current_task()
        while True:
            tasks = {
                task
                for task in (
                    state.restart_task,
                    state.active_task,
                    state.handoff_task,
                    *state.validation_tasks,
                )
                if task and task is not current_task and not task.done()
            }
            if not tasks:
                await asyncio.sleep(0)
                tasks = {
                    task
                    for task in state.validation_tasks
                    if task is not current_task and not task.done()
                }
                if not tasks:
                    return
            await asyncio.gather(*tasks, return_exceptions=True)

    async def cancel(self, session_id: str) -> None:
        state = self._states.get(session_id)
        if state is None:
            return
        async with state.cleanup_lock:
            if self._states.get(session_id) is not state:
                return
            state.closed = True
            state.ready.clear()
            self._clear_state_secrets(state)
            state.run_generation += 1
            cancel_event = state.validation_cancel_event
            validation_runner_task = state.validation_runner_task
            if cancel_event is not None:
                cancel_event.set()
            handoff_cancel_event = state.handoff_cancel_event
            if handoff_cancel_event is not None:
                handoff_cancel_event.set()
            await self._cancel_restart_task(state)
            current_task = asyncio.current_task()
            validation_tasks = [
                task
                for task in state.validation_tasks
                if task is not current_task and not task.done()
            ]
            tasks_to_cancel = [
                task
                for task in validation_tasks
                if task is not validation_runner_task or cancel_event is None
            ]
            for validation_task in tasks_to_cancel:
                validation_task.cancel()
            if tasks_to_cancel:
                await asyncio.gather(*tasks_to_cancel, return_exceptions=True)
            if (
                validation_runner_task is not None
                and validation_runner_task is not current_task
                and not validation_runner_task.done()
                and cancel_event is not None
            ):
                await asyncio.gather(validation_runner_task, return_exceptions=True)
            handoff_task = state.handoff_task
            if (
                handoff_task is not None
                and handoff_task is not current_task
                and not handoff_task.done()
            ):
                await asyncio.gather(handoff_task, return_exceptions=True)
            task = state.active_task
            if task and not task.done() and task is not current_task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await self._close_state(state)
            await self._emit_status(state, "cancelled")
            self._states.pop(session_id, None)

    async def cancel_all(self) -> None:
        for session_id in list(self._states):
            await self.cancel(session_id)

    async def _close_state(self, state: _AuthoringState) -> None:
        self._clear_state_secrets(state)
        state.closed = True
        state.ready.clear()
        if state.handoff_cancel_event is not None:
            state.handoff_cancel_event.set()
        handoff_task = state.handoff_task
        if (
            handoff_task is not None
            and handoff_task is not asyncio.current_task()
            and not handoff_task.done()
        ):
            await asyncio.gather(handoff_task, return_exceptions=True)
        await self._cancel_restart_task(state)
        await self._discard_browser_session(state)
        state.executor.shutdown(wait=False, cancel_futures=True)
        with contextlib.suppress(Exception):
            state.runtime_config_dir.cleanup()

    async def _await_open_session(self, state: _AuthoringState) -> None:
        open_future = state.open_future
        if open_future is None:
            return
        try:
            session = await asyncio.shield(open_future)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            state.session = None
            state.tools = None
            return
        finally:
            if state.open_future is open_future:
                state.open_future = None
        if session is None:
            return
        if state.closed:
            with contextlib.suppress(Exception):
                await self._call_in_session_thread(state, session.close)
            return
        state.session = session

    async def _discard_browser_session(self, state: _AuthoringState) -> None:
        await self._stop_frame_task(state)
        session = state.session
        state.session = None
        state.tools = None
        state.ready.clear()
        if session is not None:
            with contextlib.suppress(Exception):
                await self._call_in_session_thread(state, session.close)

    async def _restore_validation_session(self, state: _AuthoringState) -> None:
        if state.closed:
            return
        state.ready.clear()
        ownership = _RecoveryOpenOwnership()

        def open_session() -> AuthoringBrowserSession | None:
            try:
                session = self._session_factory(
                    browser_profile_reference=state.profile_reference,
                )
            except Exception:
                if ownership.is_abandoned(state_closed=state.closed):
                    return None
                raise
            if not ownership.commit_result(state_closed=state.closed):
                with contextlib.suppress(Exception):
                    session.close()
                return None
            return session

        try:
            loop = asyncio.get_running_loop()
            open_future = loop.run_in_executor(
                state.executor,
                open_session,
            )
            session = await self._await_recovery_open(
                state,
                open_future,
                ownership,
            )
            if session is None or state.closed:
                if session is not None:
                    await self._call_in_session_thread(state, session.close)
                return
            state.session = session
            self._bind_tools(state)
            if state.tools is None:
                raise RuntimeError("authoring tools were not restored")
            state.frame_task = asyncio.create_task(self._frame_loop(state))
            if state.closed:
                await self._discard_browser_session(state)
                return
            state.ready.set()
            self._schedule_pending_restart(state)
        except asyncio.CancelledError:
            await self._discard_browser_session(state)
            self._clear_state_secrets(state)
            raise
        except Exception:  # noqa: BLE001
            logger.warning(
                "authoring browser session recovery failed: session_id=%s",
                state.session_id,
            )
            await self._discard_browser_session(state)
            await self._cancel_restart_task(state)
            self._clear_state_secrets(state)
            should_emit_error = not state.closed
            if self._states.get(state.session_id) is state:
                self._states.pop(state.session_id, None)
            await self._close_state(state)
            if should_emit_error:
                with contextlib.suppress(Exception):
                    await self._emit({
                        "type": "authoring_error",
                        "session_id": state.session_id,
                        "error": "浏览器会话恢复失败，请重新开始模板制作",
                    })

    async def _await_recovery_open(
        self,
        state: _AuthoringState,
        open_future: asyncio.Future[Any],
        ownership: _RecoveryOpenOwnership,
    ) -> AuthoringBrowserSession | None:
        try:
            return await asyncio.shield(open_future)
        except asyncio.CancelledError:
            if not ownership.cancel():
                raise
            session = None
            try:
                session = await asyncio.shield(open_future)
            except Exception:
                pass
            if session is not None:
                with contextlib.suppress(Exception):
                    await self._call_in_session_thread(state, session.close)
            raise

    def _bind_tools(
        self,
        state: _AuthoringState,
        *,
        instruction_revision: int | None = None,
        run_generation: int | None = None,
    ) -> None:
        if state.session is None:
            state.tools = None
            return
        state.tools = BrowserActionToolServer(
            session=state.session,
            run_sync=lambda call: self._call_in_session_thread(state, call),
            on_trace=lambda trace: self._emit({
                "type": "authoring_trace",
                "session_id": state.session_id,
                "trace": trace,
            }),
            on_result=lambda result, revision=(
                instruction_revision or state.instruction_revision
            ), generation=(
                run_generation or state.run_generation
            ): self._emit_result_candidate(state, result, revision, generation),
            on_credential=lambda field, value: self._retain_validation_credential(
                state, field, value,
            ),
            on_secret=lambda value: self._retain_redaction_secret(state, value),
            on_human_takeover=lambda reason: self._request_human_takeover(
                state, reason,
            ),
            redact_output=lambda value: _redact_known_secrets(
                value, state.redaction_values,
            ),
            goal_provider=lambda: state.current_goal,
            successful_actions=state.successful_actions,
            human_control_provider=lambda: state.human_takeover_requested,
        )

    async def _emit_result_candidate(
        self,
        state: _AuthoringState,
        result: dict[str, Any],
        instruction_revision: int,
        run_generation: int | None = None,
    ) -> None:
        if (
            state.closed
            or instruction_revision != state.instruction_revision
            or (
                run_generation is not None
                and run_generation != state.run_generation
            )
        ):
            return
        await self._emit({
            "type": "authoring_result_candidate",
            "session_id": state.session_id,
            "instruction_revision": instruction_revision,
            **result,
        })
        state.result_candidate_emitted = True

    def _ensure_browser_bound(self, state: _AuthoringState) -> None:
        if state.closed or state.session is None:
            return
        if state.tools is None or state.tools.session is not state.session:
            self._bind_tools(state)
        if state.frame_task is None or state.frame_task.done():
            state.frame_task = asyncio.create_task(self._frame_loop(state))
        state.ready.set()

    async def _stop_frame_task(self, state: _AuthoringState) -> None:
        task = state.frame_task
        state.frame_task = None
        if task is None or task.done():
            return
        task.cancel()
        if task is not asyncio.current_task():
            await asyncio.gather(task, return_exceptions=True)

    @staticmethod
    def _remember_secret(state: _AuthoringState, value: str) -> None:
        value = str(value or "")
        if value:
            state.redaction_values.add(value)

    @classmethod
    async def _retain_validation_credential(
        cls,
        state: _AuthoringState, field: str, value: str,
    ) -> None:
        if field not in {"login_username", "login_password"}:
            return
        previous = state.validation_params.get(field, "")
        is_incremental_edit = bool(
            previous
            and value
            and (value.startswith(previous) or previous.startswith(value))
        )
        if is_incremental_edit and previous not in {
            item for key, item in state.validation_params.items() if key != field
        }:
            state.redaction_values.discard(previous)
        if value:
            state.validation_params[field] = value
            cls._remember_secret(state, value)
        else:
            state.validation_params.pop(field, None)

    @classmethod
    async def _retain_redaction_secret(
        cls, state: _AuthoringState, value: str,
    ) -> None:
        cls._remember_secret(state, value)

    @staticmethod
    def _clear_state_secrets(state: _AuthoringState) -> None:
        state.validation_params.clear()
        state.redaction_values.clear()
        state.successful_actions.clear()
        state.model_token = ""
        state.original_goal = ""
        state.current_goal = ""
        state.user_messages.clear()

    def _schedule_pending_restart(self, state: _AuthoringState) -> None:
        if state.closed or not state.restart_pending or not state.ready.is_set():
            return
        state.restart_pending = False
        if state.restart_task is None or state.restart_task.done():
            state.restart_task = asyncio.create_task(
                self._restart_latest_runtime(state)
            )

    async def _call_in_session_thread(
        self, state: _AuthoringState, call: Callable[[], Any]
    ) -> Any:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(state.executor, call)

    async def _emit_status(self, state: _AuthoringState, status: str, **extra: Any) -> None:
        await self._emit({
            "type": "authoring_status",
            "session_id": state.session_id,
            "status": status,
            "instruction_revision": state.instruction_revision,
            **extra,
        })

    def active_session_inventory(self) -> list[dict[str, Any]]:
        return [
            {
                "session_id": session_id,
                "instruction_revision": state.instruction_revision,
            }
            for session_id, state in self._states.items()
            if not state.closed
        ]

    async def _emit(self, payload: dict[str, Any]) -> None:
        state = self._states.get(str(payload.get("session_id") or ""))
        safe_payload = (
            _redact_known_secrets(payload, state.redaction_values)
            if state is not None and payload.get("type") in _REDACTED_EVENT_TYPES
            else payload
        )
        result = await self._send_event(safe_payload)
        if isinstance(result, dict) and result.get("success") is False:
            event_type = str(payload.get("type") or "")
            if event_type in _RELIABLE_EVENT_TYPES:
                raise RuntimeError("关键制作事件投递失败，请稍后重试")
            logger.warning(
                "authoring event delivery failed: session_id=%s type=%s",
                str(payload.get("session_id") or ""),
                event_type,
            )
