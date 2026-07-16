from __future__ import annotations

import asyncio
import contextlib
import logging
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
只有当用户要求的可见结果已经在页面中出现后，才能调用 finish_exploration。
遇到验证码或风险验证时停止操作并说明需要人工接管，不得尝试绕过。
"""


@dataclass
class _AuthoringState:
    session_id: str
    profile_reference: str
    original_goal: str
    model: str
    model_base_url: str
    model_token: str
    executor: ThreadPoolExecutor
    session: AuthoringBrowserSession | None = None
    tools: BrowserActionToolServer | None = None
    provider_session_id: str = ""
    tool_names: dict[str, str] = field(default_factory=dict)
    current_goal: str = ""
    active_task: asyncio.Task[None] | None = None
    frame_task: asyncio.Task[None] | None = None
    open_future: asyncio.Future[Any] | None = None
    closed: bool = False
    ready: asyncio.Event = field(default_factory=asyncio.Event)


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
    ) -> None:
        self._send_event = send_event
        self._runtime = runtime or ClaudeAuthoringRuntime()
        self._session_factory = session_factory
        self._settings = settings or AuthoringRuntimeSettings.from_env()
        self._enabled = self._settings.enabled if enabled is None else enabled
        self._frame_interval_seconds = max(0.05, frame_interval_seconds)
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
        state = _AuthoringState(
            session_id=session_id,
            profile_reference=str(event.get("browser_profile_reference") or session_id).strip()
            or session_id,
            original_goal=goal,
            current_goal=goal,
            model=str(event.get("model") or self._settings.model),
            model_base_url=str(event.get("model_base_url") or ""),
            model_token=str(event.get("model_token") or ""),
            executor=ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"authoring-{session_id[:8]}"),
        )
        self._states[session_id] = state
        await self._emit_status(state, "connecting_agent")
        state.active_task = asyncio.create_task(self._open_and_run(state))

    async def _open_and_run(self, state: _AuthoringState) -> None:
        try:
            loop = asyncio.get_running_loop()

            def open_session() -> AuthoringBrowserSession:
                session = self._session_factory(
                    browser_profile_reference=state.profile_reference,
                )
                state.session = session
                return session

            state.open_future = loop.run_in_executor(
                state.executor,
                open_session,
            )
            state.session = await state.open_future
            state.tools = BrowserActionToolServer(
                session=state.session,
                run_sync=lambda call: self._call_in_session_thread(state, call),
            )
            state.ready.set()
            state.frame_task = asyncio.create_task(self._frame_loop(state))
            await self._run_runtime(state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("authoring session failed: session_id=%s", state.session_id)
            await self._emit({
                "type": "authoring_error",
                "session_id": state.session_id,
                "error": str(exc),
            })
            await self._emit_status(state, "failed")
            await self._close_state(state)

    async def _run_runtime(self, state: _AuthoringState) -> None:
        if state.tools is None:
            raise RuntimeError("authoring browser tools are not ready")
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
            resume_session_id=state.provider_session_id,
            system_prompt=_SYSTEM_PROMPT,
            allowed_tools=allowed_tools,
            mcp_servers=mcp_servers,
            max_turns=self._settings.max_turns,
        )

        async def consume() -> None:
            async for runtime_event in self._runtime.run(request):
                await self._handle_runtime_event(state, runtime_event)

        await asyncio.wait_for(consume(), timeout=self._settings.timeout_seconds)
        if not state.closed:
            await self._emit_status(state, "paused")

    async def _handle_runtime_event(
        self, state: _AuthoringState, runtime_event: dict[str, Any]
    ) -> None:
        event_type = str(runtime_event.get("type") or "")
        if event_type == "provider_session":
            state.provider_session_id = str(runtime_event.get("session_id") or "")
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
                "error": "工具执行失败" if is_error else "",
            })
            return
        mapped_type = {
            "assistant_delta": "authoring_assistant_delta",
            "done": "authoring_done",
            "error": "authoring_error",
        }.get(event_type)
        if mapped_type:
            payload = dict(runtime_event)
            payload["type"] = mapped_type
            payload["session_id"] = state.session_id
            await self._emit(payload)
        if event_type == "error":
            raise RuntimeError(str(runtime_event.get("error") or "authoring runtime failed"))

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
        if state.active_task and not state.active_task.done():
            await self._emit({
                "type": "authoring_error",
                "session_id": session_id,
                "error": "authoring session is already running",
            })
            return
        if user_message:
            message = str(event.get("message") or event.get("natural_language_goal") or "").strip()
            if not message:
                return
            state.current_goal = message
        state.active_task = asyncio.create_task(self._run_runtime(state))

    async def _pause(self, session_id: str) -> None:
        state = self._states.get(session_id)
        if state is None:
            return
        task = state.active_task
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._emit_status(state, "paused")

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
                    exc,
                )
                return
            await asyncio.sleep(self._frame_interval_seconds)

    async def wait(self, session_id: str) -> None:
        state = self._states.get(session_id)
        if state and state.active_task:
            await asyncio.gather(state.active_task, return_exceptions=True)

    async def cancel(self, session_id: str) -> None:
        state = self._states.pop(session_id, None)
        if state is None:
            return
        task = state.active_task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._close_state(state)
        await self._emit_status(state, "cancelled")

    async def cancel_all(self) -> None:
        for session_id in list(self._states):
            await self.cancel(session_id)

    async def _close_state(self, state: _AuthoringState) -> None:
        if state.closed:
            return
        state.closed = True
        if state.frame_task and not state.frame_task.done():
            state.frame_task.cancel()
            if state.frame_task is not asyncio.current_task():
                await asyncio.gather(state.frame_task, return_exceptions=True)
        if state.open_future is not None and not state.open_future.done():
            await asyncio.gather(asyncio.shield(state.open_future), return_exceptions=True)
        if state.session is not None:
            with contextlib.suppress(Exception):
                await self._call_in_session_thread(state, state.session.close)
        state.executor.shutdown(wait=True, cancel_futures=True)

    async def _call_in_session_thread(
        self, state: _AuthoringState, call: Callable[[], Any]
    ) -> Any:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(state.executor, call)

    async def _emit_status(self, state: _AuthoringState, status: str) -> None:
        await self._emit({
            "type": "authoring_status",
            "session_id": state.session_id,
            "status": status,
        })

    async def _emit(self, payload: dict[str, Any]) -> None:
        await self._send_event(payload)
