from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from finance_browser_agent.authoring import coordinator as coordinator_module
from finance_browser_agent.authoring.coordinator import BrowserTemplateAuthoringCoordinator
from finance_browser_agent.authoring.models import AuthoringRuntimeSettings
from finance_browser_agent.authoring.runtime import (
    FakeAuthoringRuntime,
    RuntimeRequest,
)


def test_extract_explicit_secrets_supports_compact_credential_values() -> None:
    values = coordinator_module._extract_explicit_secrets(
        "打开邮箱，输入用户名2006user@example.com，密码19861201。"
    )

    assert values == {"2006user@example.com", "19861201"}


def test_extract_explicit_secrets_supports_mailbox_label() -> None:
    values = coordinator_module._extract_explicit_secrets(
        "打开邮箱，邮箱buyer@example.com，密码huntertwo。"
    )

    assert values == {"buyer@example.com", "huntertwo"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("用户名alice，密码huntertwo", {"alice", "huntertwo"}),
        ("用户名李四，密码测试口令", {"李四", "测试口令"}),
        ("username alice password huntertwo", {"alice", "huntertwo"}),
    ],
)
def test_extract_explicit_secrets_supports_all_letter_values(text, expected) -> None:
    assert coordinator_module._extract_explicit_secrets(text) == expected


def test_extract_explicit_secrets_ignores_field_description() -> None:
    assert coordinator_module._extract_explicit_secrets(
        "打开用户名设置页面并检查账号安全说明"
    ) == set()


def test_extract_explicit_secrets_ignores_mailbox_ordinal_description() -> None:
    assert coordinator_module._extract_explicit_secrets(
        "打开163邮箱收件箱第5封邮件并下载附件"
    ) == set()


def test_extract_explicit_secrets_supports_compact_unicode_credentials() -> None:
    assert coordinator_module._extract_explicit_secrets(
        "用户名张三，密码测试123"
    ) == {"张三", "测试123"}


def test_human_takeover_request_detection_requires_verification_and_manual_action() -> None:
    assert coordinator_module._assistant_requests_human_takeover(
        "登录遇到二次验证，需要短信验证码，请人工接管当前浏览器。"
    ) is True
    assert coordinator_module._assistant_requests_human_takeover(
        "登录页提供验证码登录选项，我继续使用密码登录。"
    ) is False


class FakeSession:
    def __init__(self):
        self.closed = False
        self.close_count = 0
        self.created_thread_id = threading.get_ident()
        self.closed_thread_id = None
        self.frame_id = 0
        self.calls = []

    def capture_frame(self):
        self.frame_id += 1
        return {
            "frame_id": self.frame_id,
            "mime": "image/jpeg",
            "width": 1200,
            "height": 800,
            "data": "ZmFrZQ==",
        }

    def close(self):
        self.closed = True
        self.close_count += 1
        self.closed_thread_id = threading.get_ident()

    def observe_page(self):
        self.calls.append(("observe_page", {}))
        return {
            "url": "https://fixture.test",
            "title": "Fixture",
            "visible_text": "Fixture page",
            "interactive_elements": [],
            "frames": [],
        }

    def execute_action(self, action, **kwargs):
        self.calls.append((action, kwargs))
        return {"success": True, "action": action}

    def state_summary(self):
        return {
            "url": "https://fixture.test",
            "title": "Fixture",
            "page_fingerprint": "fixture",
        }

    def selector_evidence(self, selector, **_kwargs):
        if "password" in selector:
            return {
                "selector": selector, "tag": "input", "name": "password",
                "type": "password",
            }
        if "email" in selector:
            return {
                "selector": selector, "tag": "input", "name": "email", "type": "text",
            }
        return {"selector": selector, "tag": "input", "name": "query", "type": "text"}


class HumanCredentialSession(FakeSession):
    def handle_human_input(self, event):
        value = str(event.get("text") or "")
        return {
            "trace": {
                "actor": "admin",
                "action": "fill",
                "action_input": {
                    "selector": "",
                    "sensitive": True,
                    "credential_field": "username",
                },
                "selector_evidence": {
                    "tag": "input",
                    "name": "account",
                    "type": "text",
                },
                "before_state": self.state_summary(),
                "after_state": self.state_summary(),
                "outcome": "success",
                "exclusion_reason": "",
            },
            "credential": {"field": "login_username", "value": value},
            "sensitive_value": value,
        }


class InterruptibleRuntime:
    def __init__(self) -> None:
        self.requests: list[RuntimeRequest] = []
        self.started = asyncio.Event()
        self.cancelled_generations: list[int] = []

    async def run(self, request: RuntimeRequest) -> AsyncIterator[dict[str, object]]:
        generation = len(self.requests)
        self.requests.append(request)
        if generation == 0:
            yield {"type": "provider_session", "session_id": "provider-1"}
            self.started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled_generations.append(generation)
                yield {"type": "assistant_delta", "text": "旧运行迟到消息"}
                return
        yield {"type": "assistant_delta", "text": "已按最新纠正继续"}
        yield {"type": "done"}


class PausedUntilReleasedRuntime:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def run(self, _request: RuntimeRequest) -> AsyncIterator[dict[str, object]]:
        self.started.set()
        await self.release.wait()
        yield {"type": "done"}


class ProgressingRuntime:
    async def run(self, _request: RuntimeRequest) -> AsyncIterator[dict[str, object]]:
        for index in range(3):
            await asyncio.sleep(0.04)
            yield {"type": "assistant_delta", "text": f"progress-{index}"}
        yield {"type": "done"}


class StalledRuntime:
    async def run(self, _request: RuntimeRequest) -> AsyncIterator[dict[str, object]]:
        yield {"type": "assistant_delta", "text": "started"}
        await asyncio.Event().wait()


class VerificationThenResumeRuntime:
    def __init__(self) -> None:
        self.requests: list[RuntimeRequest] = []

    async def run(self, request: RuntimeRequest) -> AsyncIterator[dict[str, object]]:
        self.requests.append(request)
        if len(self.requests) == 1:
            yield {
                "type": "assistant_delta",
                "text": "检测到安全验证，请人工接管处理验证码。",
            }
        else:
            yield {"type": "assistant_delta", "text": "验证完成，继续制作模板。"}
        yield {"type": "done"}


class SliderSession(FakeSession):
    def detect_challenge(self):
        return "SLIDER_CAPTCHA"


class SuccessfulHandoffRunner:
    def __init__(self) -> None:
        self.calls = []

    def run(self, **kwargs):
        self.calls.append(kwargs)
        return True


async def _wait_for_request_count(runtime: InterruptibleRuntime, count: int) -> None:
    async with asyncio.timeout(1):
        while len(runtime.requests) < count:
            await asyncio.sleep(0.01)


async def test_authoring_start_opens_session_and_streams_events() -> None:
    sent = []
    sessions = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        session = FakeSession()
        sessions.append(session)
        return session

    runtime = FakeAuthoringRuntime([
        {"type": "assistant_delta", "text": "正在打开页面"},
        {"type": "provider_session", "session_id": "provider-1"},
        {"type": "done"},
    ])
    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=runtime,
        session_factory=session_factory,
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
        frame_interval_seconds=0.01,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s1",
        "natural_language_goal": "打开订单页面",
        "model": "deepseek-v4-pro",
        "model_base_url": "http://proxy",
        "model_token": "state-model-token-secret",
        "browser_profile_reference": "authoring-s1",
    })

    await coordinator.wait("s1")

    assert any(item["type"] == "authoring_assistant_delta" for item in sent)
    assert any(item["type"] == "authoring_provider_session" for item in sent)
    assert sum(item["type"] == "authoring_provider_session" for item in sent) == 1
    assert [item["status"] for item in sent if item["type"] == "authoring_status"] == [
        "connecting_agent", "exploring", "paused"
    ]
    assert "state-model-token-secret" not in repr(coordinator._states["s1"])
    runtime_config_dir = Path(runtime.requests[0].runtime_config_dir)
    assert runtime_config_dir.is_dir()
    (runtime_config_dir / "transcript.jsonl").write_text(
        "state-model-token-secret",
        encoding="utf-8",
    )
    await coordinator.cancel_all()
    assert sessions[0].closed is True
    assert runtime_config_dir.exists() is False


async def test_runtime_verification_message_enters_human_control_instead_of_pausing() -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([
            {
                "type": "assistant_delta",
                "text": "登录遇到二次验证，需要短信验证码，请人工接管当前浏览器。",
            },
            {"type": "done"},
        ]),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-verification",
        "natural_language_goal": "登录邮箱并下载发票",
    })

    await coordinator.wait("s-verification")

    statuses = [
        item["status"] for item in sent
        if item["type"] == "authoring_status"
    ]
    assert statuses == ["connecting_agent", "exploring", "human_control"]
    assert coordinator._states["s-verification"].human_takeover_requested is True
    handoff = next(
        item
        for item in sent
        if item["type"] == "authoring_handoff_requested"
    )
    assert handoff["challenge_type"] == "RISK_VERIFICATION"
    assert handoff["instruction_revision"] == 1
    await coordinator.cancel_all()


async def test_successful_remote_handoff_resumes_agent_once() -> None:
    sent = []
    runtime = VerificationThenResumeRuntime()
    handoff_runner = SuccessfulHandoffRunner()

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=runtime,
        session_factory=lambda **_kwargs: SliderSession(),
        handoff_runner=handoff_runner,
        settings=AuthoringRuntimeSettings(
            True, "claude", "deepseek-v4-pro", 80, 30,
        ),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-slider-handoff",
        "natural_language_goal": "登录平台并下载账单",
    })

    await coordinator.wait("s-slider-handoff")

    state = coordinator._states["s-slider-handoff"]
    assert len(runtime.requests) == 2
    assert len(handoff_runner.calls) == 1
    assert handoff_runner.calls[0]["session_id"] == "s-slider-handoff"
    assert state.human_takeover_requested is False
    assert "管理员已完成安全验证" in runtime.requests[1].goal
    handoff = next(
        item
        for item in sent
        if item["type"] == "authoring_handoff_requested"
    )
    assert handoff["challenge_type"] == "SLIDER_CAPTCHA"
    statuses = [
        item["status"]
        for item in sent
        if item["type"] == "authoring_status"
    ]
    assert statuses.count("human_control") == 1
    assert statuses.count("exploring") == 2
    await coordinator.cancel_all()


async def test_non_authoring_event_is_not_consumed() -> None:
    async def send(_payload):
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([]),
        enabled=True,
    )

    assert await coordinator.handle_event({"event": "handoff_start"}) is False


async def test_runtime_tool_events_use_data_agent_contract_names() -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([
            {"type": "tool_call", "id": "t1", "name": "observe_page", "input": {}},
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
            {"type": "done"},
        ]),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-tools",
        "natural_language_goal": "观察页面",
        "model_base_url": "http://proxy",
        "model_token": "token",
    })

    await coordinator.wait("s-tools")

    event_types = [item["type"] for item in sent]
    assert "authoring_tool_started" in event_types
    assert "authoring_tool_completed" in event_types
    assert "authoring_tool_call" not in event_types
    assert "authoring_tool_result" not in event_types
    started = next(item for item in sent if item["type"] == "authoring_tool_started")
    completed = next(item for item in sent if item["type"] == "authoring_tool_completed")
    assert (started["tool"], started["call_id"]) == ("observe_page", "t1")
    assert (completed["tool"], completed["call_id"], completed["success"]) == (
        "observe_page", "t1", True,
    )
    assert "input" not in started
    assert "content" not in completed
    await coordinator.cancel_all()


async def test_runtime_error_pauses_without_closing_browser_session() -> None:
    sent = []
    session = FakeSession()

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([
            {"type": "error", "error": "error_max_turns"},
        ]),
        session_factory=lambda **_kwargs: session,
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-runtime-error",
        "natural_language_goal": "下载附件",
    })
    await coordinator.wait("s-runtime-error")

    assert session.closed is False
    assert any(
        item.get("type") == "authoring_assistant_delta"
        and "error_max_turns" in str(item.get("text") or "")
        for item in sent
    )
    assert [
        item["status"] for item in sent if item.get("type") == "authoring_status"
    ][-1] == "paused"
    assert not any(item.get("type") == "authoring_error" for item in sent)
    await coordinator.cancel_all()


async def test_runtime_timeout_is_measured_between_progress_events() -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=ProgressingRuntime(),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(
            True, "claude", "deepseek-v4-pro", 80, 0.08,
        ),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-progress-timeout",
        "natural_language_goal": "下载附件",
    })
    await coordinator.wait("s-progress-timeout")

    assistant_text = "".join(
        str(item.get("text") or "")
        for item in sent
        if item.get("type") == "authoring_assistant_delta"
    )
    assert assistant_text == "progress-0progress-1progress-2"
    assert "长时间没有新进展" not in assistant_text
    await coordinator.cancel_all()


async def test_runtime_inactivity_timeout_pauses_with_clear_message() -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=StalledRuntime(),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(
            True, "claude", "deepseek-v4-pro", 80, 0.05,
        ),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-inactivity-timeout",
        "natural_language_goal": "下载附件",
    })
    await coordinator.wait("s-inactivity-timeout")

    assert any(
        item.get("type") == "authoring_assistant_delta"
        and "长时间没有新进展" in str(item.get("text") or "")
        for item in sent
    )
    assert [
        item["status"] for item in sent if item.get("type") == "authoring_status"
    ][-1] == "paused"
    await coordinator.cancel_all()


async def test_outbound_assistant_result_and_tool_errors_recursively_redact_session_secrets(
) -> None:
    sent = []
    login_name = "natural-language-username-secret"
    username = "natural-language-account-secret"
    password = "natural-language-password-secret"
    fill_secret = "sensitive-fill-secret"
    model_token = "outbound-model-token-secret"
    runtime = FakeAuthoringRuntime([
        {
            "type": "assistant_delta",
            "text": f"正在使用 {login_name}、{username}、{password} 和 {model_token}",
        },
        {"type": "done", "result": {"account": username, "nested": [{"password": password}]}},
    ])

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=runtime,
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-redaction",
        "natural_language_goal": (
            f"登录系统，用户名={login_name}，账号：{username}，密码为 {password}"
        ),
        "model_token": model_token,
    })
    await coordinator.wait("s-redaction")
    state = coordinator._states["s-redaction"]
    assert state.tools is not None
    await state.tools.fill(selector='input[name="password"]', value=fill_secret)

    await coordinator._handle_runtime_event(
        state,
        {"type": "assistant_delta", "text": f"填入 {fill_secret}"},
        state.run_generation,
    )
    await coordinator._handle_runtime_event(
        state,
        {"type": "tool_call", "id": "fill-1", "name": "fill", "input": {}},
        state.run_generation,
    )
    await coordinator._handle_runtime_event(
        state,
        {
            "type": "tool_result",
            "tool_use_id": "fill-1",
            "content": {"error": fill_secret, "nested": [password]},
            "is_error": True,
        },
        state.run_generation,
    )
    assert state.tools._on_result is not None
    await state.tools._on_result({
        "summary": f"账号 {username}",
        "nested": {"password": password, "fill": [fill_secret]},
    })

    serialized = json.dumps(sent, ensure_ascii=False)
    assert login_name not in serialized
    assert username not in serialized
    assert password not in serialized
    assert fill_secret not in serialized
    assert model_token not in serialized
    assert "[REDACTED]" in serialized
    assert {login_name, username, password, fill_secret, model_token}.issubset(
        state.redaction_values
    )
    assert login_name not in repr(state)
    assert username not in repr(state)
    assert password not in repr(state)
    assert fill_secret not in repr(state)
    assert model_token not in repr(state)
    await coordinator.cancel_all()


async def test_result_candidate_delivery_failure_is_not_marked_complete() -> None:
    async def reject(payload):
        if payload.get("type") == "authoring_result_candidate":
            return {"success": False, "error": "offline"}
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=reject,
        runtime=FakeAuthoringRuntime([]),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-delivery",
        "natural_language_goal": "采集订单",
    })
    await coordinator.wait("s-delivery")
    state = coordinator._states["s-delivery"]

    with pytest.raises(RuntimeError, match="关键制作事件投递失败"):
        await coordinator._emit_result_candidate(
            state,
            {"result_contract": {"output_mode": "file"}},
            state.instruction_revision,
        )

    assert state.result_candidate_emitted is False
    await coordinator.cancel_all()


async def test_stale_result_callback_is_dropped_after_instruction_correction() -> None:
    sent: list[dict] = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([{"type": "done"}]),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-stale-candidate",
        "natural_language_goal": "采集订单",
        "instruction_revision": 4,
    })
    await coordinator.wait("s-stale-candidate")
    state = coordinator._states["s-stale-candidate"]
    assert state.tools is not None and state.tools._on_result is not None
    stale_callback = state.tools._on_result

    await coordinator.handle_event({
        "event": "authoring_user_message",
        "session_id": "s-stale-candidate",
        "message": "改为下载第五封邮件附件",
        "instruction_revision": 5,
    })
    await stale_callback({"result_contract": {"version": "stale"}})
    await coordinator.wait("s-stale-candidate")

    assert state.instruction_revision == 5
    assert not any(
        item.get("type") == "authoring_result_candidate" for item in sent
    )
    await coordinator.cancel_all()


async def test_pause_and_resume_keep_durable_instruction_revision() -> None:
    sent: list[dict] = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([{"type": "done"}]),
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-resume-revision",
        "natural_language_goal": "采集订单",
        "instruction_revision": 7,
    })
    await coordinator.wait("s-resume-revision")
    await coordinator.handle_event({
        "event": "authoring_pause",
        "session_id": "s-resume-revision",
    })
    await coordinator.handle_event({
        "event": "authoring_resume",
        "session_id": "s-resume-revision",
    })
    await coordinator.wait("s-resume-revision")

    state = coordinator._states["s-resume-revision"]
    assert state.instruction_revision == 7
    assert coordinator.active_session_inventory() == [
        {"session_id": "s-resume-revision", "instruction_revision": 7}
    ]
    assert {
        item["instruction_revision"]
        for item in sent
        if item.get("type") == "authoring_status"
    } == {7}
    await coordinator.cancel_all()


async def test_resume_replaces_expired_model_token() -> None:
    sent: list[dict] = []
    runtime = FakeAuthoringRuntime([{"type": "done"}])

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=runtime,
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-refresh-token",
        "natural_language_goal": "采集订单",
        "model_token": "expired-model-token",
    })
    await coordinator.wait("s-refresh-token")
    await coordinator.handle_event({
        "event": "authoring_resume",
        "session_id": "s-refresh-token",
        "model_token": "fresh-model-token",
    })
    await coordinator.wait("s-refresh-token")

    state = coordinator._states["s-refresh-token"]
    assert state.model_token == "fresh-model-token"
    assert runtime.requests[-1].model_token == "fresh-model-token"
    assert "fresh-model-token" not in repr(state)
    await coordinator.cancel_all()


async def test_result_candidate_prevents_trailing_paused_status() -> None:
    sent = []
    runtime = PausedUntilReleasedRuntime()

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=runtime,
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-candidate-status",
        "natural_language_goal": "下载附件",
    })
    await asyncio.wait_for(runtime.started.wait(), timeout=1)
    state = coordinator._states["s-candidate-status"]
    assert state.tools is not None

    try:
        await state.tools.download(selector="#attachment")
        result = await state.tools.preview_collection_result(
            result_contract_json=json.dumps({
                "output_mode": "file",
                "replay_steps": [
                    {"action": "navigate", "url": "https://fixture.test"},
                    {"action": "download", "selector": "#attachment"},
                ],
            }),
            summary="附件已下载",
        )
        assert result["success"] is True
        runtime.release.set()
        await coordinator.wait("s-candidate-status")

        statuses = [
            item["status"]
            for item in sent
            if item.get("type") == "authoring_status"
        ]
        assert statuses[-1] == "exploring"
        assert any(item.get("type") == "authoring_result_candidate" for item in sent)
    finally:
        runtime.release.set()
        await coordinator.cancel_all()


async def test_user_message_interrupts_active_runtime_and_preserves_browser_session() -> None:
    sent = []
    runtime = InterruptibleRuntime()
    session = FakeSession()

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=runtime,
        session_factory=lambda **_kwargs: session,
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-interrupt",
        "natural_language_goal": "打开邮箱并下载第五封邮件的附件",
        "model_base_url": "http://proxy",
        "model_token": "token",
    })
    await asyncio.wait_for(runtime.started.wait(), timeout=1)

    try:
        await coordinator.handle_event({
            "event": "authoring_user_message",
            "session_id": "s-interrupt",
            "message": "不是阿里云发票，只要电子发票邮件即可",
        })
        await _wait_for_request_count(runtime, 2)
        await coordinator.wait("s-interrupt")

        assert runtime.cancelled_generations == [0]
        assert runtime.requests[1].resume_session_id == "provider-1"
        assert session.closed is False
        assert not any(
            item.get("error") == "authoring session is already running" for item in sent
        )
        assert not any(item.get("text") == "旧运行迟到消息" for item in sent)
    finally:
        await coordinator.cancel_all()


async def test_follow_up_goal_preserves_history_and_latest_correction_priority() -> None:
    runtime = FakeAuthoringRuntime([{"type": "done"}])

    async def send(_payload):
        return {"success": True}

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=runtime,
        session_factory=lambda **_kwargs: FakeSession(),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-history",
        "natural_language_goal": "打开邮箱并下载第五封邮件的附件",
        "model_base_url": "http://proxy",
        "model_token": "token",
    })
    await coordinator.wait("s-history")
    await coordinator.handle_event({
        "event": "authoring_user_message",
        "session_id": "s-history",
        "message": "找到最新的一封电子发票有关的邮件，下载附件吧",
    })
    await coordinator.wait("s-history")
    await coordinator.handle_event({
        "event": "authoring_user_message",
        "session_id": "s-history",
        "message": "不是阿里云发票，只要是电子发票邮件即可",
    })
    await coordinator.wait("s-history")

    final_goal = runtime.requests[-1].goal
    assert "原始目标：打开邮箱并下载第五封邮件的附件" in final_goal
    assert "用户补充 1：找到最新的一封电子发票有关的邮件，下载附件吧" in final_goal
    assert "用户补充 2：不是阿里云发票，只要是电子发票邮件即可" in final_goal
    assert "用户补充 2 是当前最高优先级指令" in final_goal
    assert "不得引入用户未明确提出" in final_goal
    assert "必须先调用 observe_page" in final_goal
    await coordinator.cancel_all()


async def test_cancel_during_browser_open_does_not_block_later_sessions() -> None:
    open_started = threading.Event()
    release_open = threading.Event()
    opened_sessions = []
    call_count = 0

    async def send(_payload):
        return {"success": True}

    def session_factory(**_kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            open_started.set()
            release_open.wait(timeout=2)
        session = FakeSession()
        opened_sessions.append(session)
        return session

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([{"type": "done"}]),
        session_factory=session_factory,
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-blocked-open",
        "natural_language_goal": "打开页面",
    })
    assert await asyncio.to_thread(open_started.wait, 1)

    try:
        await asyncio.wait_for(coordinator.cancel("s-blocked-open"), timeout=0.2)
        await coordinator.handle_event({
            "event": "authoring_start",
            "session_id": "s-next",
            "natural_language_goal": "打开另一个页面",
        })
        await asyncio.wait_for(coordinator.wait("s-next"), timeout=1)
        assert call_count == 2
    finally:
        release_open.set()
        await asyncio.sleep(0.05)
        await coordinator.cancel_all()

    assert opened_sessions[0].closed is True


@pytest.mark.parametrize(
    ("pause_event", "return_event"),
    [
        ("authoring_pause", None),
        ("authoring_takeover_start", "authoring_takeover_end"),
    ],
)
async def test_pause_or_takeover_during_open_preserves_live_browser(
    pause_event, return_event,
) -> None:
    sent = []
    sessions = []
    open_started = threading.Event()
    release_open = threading.Event()
    runtime = FakeAuthoringRuntime([{"type": "done"}])

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        open_started.set()
        release_open.wait(timeout=2)
        session = FakeSession()
        sessions.append(session)
        return session

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=runtime,
        session_factory=session_factory,
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-paused-open",
        "natural_language_goal": "打开页面后暂停",
    })
    assert await asyncio.to_thread(open_started.wait, 1)
    pause = asyncio.create_task(coordinator.handle_event({
        "event": pause_event,
        "session_id": "s-paused-open",
    }))

    try:
        await asyncio.sleep(0.05)
        assert pause.done() is False
        release_open.set()
        await asyncio.wait_for(pause, timeout=1)
        state = coordinator._states["s-paused-open"]
        assert len(sessions) == 1
        assert sessions[0].closed is False
        assert state.session is sessions[0]
        assert state.tools is not None
        assert state.tools.session is state.session
        assert state.frame_task is not None and not state.frame_task.done()
        assert state.ready.is_set() is True
        if return_event:
            await coordinator.handle_event({
                "event": return_event,
                "session_id": "s-paused-open",
            })
        await coordinator.handle_event({
            "event": "authoring_resume",
            "session_id": "s-paused-open",
        })
        await coordinator.wait("s-paused-open")
        assert len(runtime.requests) == 1
    finally:
        release_open.set()
        await coordinator.cancel_all()

    assert sessions[0].closed is True


async def _start_validation_coordinator(*, send_event, session_factory=None, runtime=None):
    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send_event,
        runtime=runtime or FakeAuthoringRuntime([{"type": "done"}]),
        session_factory=session_factory or (lambda **_kwargs: FakeSession()),
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-validation",
        "natural_language_goal": "登录并下载文件",
        "browser_profile_reference": "state-profile",
    })
    await coordinator.wait("s-validation")
    return coordinator, coordinator._states["s-validation"]


async def test_human_takeover_type_retains_login_credential_without_emitting_value() -> None:
    sent = []
    username = "human-takeover-account-secret"

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator, state = await _start_validation_coordinator(
        send_event=send,
        session_factory=lambda **_kwargs: HumanCredentialSession(),
    )

    try:
        await coordinator.handle_event({
            "event": "authoring_human_input",
            "session_id": "s-validation",
            "input": {"kind": "type", "text": username},
        })

        assert state.validation_params == {"login_username": username}
        assert username in state.redaction_values
        trace = next(item for item in sent if item.get("type") == "authoring_trace")
        assert username not in json.dumps(trace, ensure_ascii=False)
        assert "value" not in trace["trace"]["action_input"]
    finally:
        await coordinator.cancel_all()


async def test_replacing_human_credential_keeps_only_complete_value_for_redaction() -> None:
    coordinator, state = await _start_validation_coordinator(send_event=lambda _payload: asyncio.sleep(0))
    try:
        for value in ("a", "al", "ali", "alice"):
            await coordinator._retain_validation_credential(state, "login_username", value)

        assert state.validation_params == {"login_username": "alice"}
        assert state.redaction_values == {"alice"}
    finally:
        await coordinator.cancel_all()


async def test_replaced_credential_remains_redacted_from_later_events() -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    coordinator, state = await _start_validation_coordinator(send_event=send)
    old_value = "old-account-secret"
    new_value = "new-account-secret"
    try:
        await coordinator._retain_validation_credential(
            state, "login_username", old_value,
        )
        await coordinator._retain_validation_credential(
            state, "login_username", new_value,
        )
        await coordinator._emit({
            "type": "authoring_assistant_delta",
            "session_id": state.session_id,
            "text": f"old={old_value}; new={new_value}",
        })

        assert state.validation_params == {"login_username": new_value}
        assert {old_value, new_value}.issubset(state.redaction_values)
        serialized = json.dumps(sent[-1], ensure_ascii=False)
        assert old_value not in serialized
        assert new_value not in serialized
        assert serialized.count("[REDACTED]") == 2
    finally:
        await coordinator.cancel_all()


async def test_replay_uses_session_credentials_without_exposing_them(monkeypatch) -> None:
    sent = []
    jobs = []
    username = "fixture-user-secret"
    password = "fixture-password-secret"

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def run(job):
        jobs.append(job)
        return {
            "status": "success",
            "records": [{"id": "1"}],
            "capture_files": [],
            "quality_summary": {"passed": True},
        }

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright", run,
    )
    coordinator, state = await _start_validation_coordinator(send_event=send)
    assert state.tools is not None
    assert state.tools._on_credential is not None
    original_tools = state.tools
    original_frame_task = state.frame_task
    await state.tools._on_credential("login_username", username)
    await state.tools._on_credential("ignored_field", "ignored-secret")
    await state.tools._on_credential("login_password", password)

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "browser_profile_reference": "event-profile",
            "biz_date": "2026-07-17",
            "playbook_body": {"playbook_id": "draft-1", "steps": []},
        })

        assert jobs[0]["runtime_profile_ref"] == "event-profile"
        assert jobs[0]["params"] == {
            "biz_date": "2026-07-17",
            "login_username": username,
            "login_password": password,
        }
        result_event = next(
            item for item in sent if item["type"] == "authoring_validation_result"
        )
        assert result_event["status"] == "success"
        assert result_event["error_message"] == ""
        serialized_events = json.dumps(sent, ensure_ascii=False)
        assert username not in serialized_events
        assert password not in serialized_events
        assert username not in str(state)
        assert password not in str(state)
        assert "ignored-secret" not in str(state)
        assert state.validation_params == {
            "login_username": username,
            "login_password": password,
        }
        assert {username, password}.issubset(state.redaction_values)
        assert state.tools is not original_tools
        assert state.tools is not None
        assert state.tools.session is state.session
        assert original_frame_task is not None and original_frame_task.done()
        assert (await state.tools.observe_page())["url"] == "https://fixture.test"

        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "browser_profile_reference": "event-profile",
            "biz_date": "2026-07-18",
            "playbook_body": {"playbook_id": "draft-2", "steps": []},
        })
        assert jobs[1]["params"] == {
            "biz_date": "2026-07-18",
            "login_username": username,
            "login_password": password,
        }
        assert state.validation_params == {
            "login_username": username,
            "login_password": password,
        }
        assert {username, password}.issubset(state.redaction_values)

        restored_username = "restored-user-secret"
        await state.tools.fill(selector='input[name="email"]', value=restored_username)
        assert state.validation_params == {
            "login_username": restored_username,
            "login_password": password,
        }
        assert restored_username not in json.dumps(sent, ensure_ascii=False)
    finally:
        await coordinator.cancel_all()


async def test_correction_emitted_after_validation_result_restarts_after_session_restore(
    monkeypatch,
) -> None:
    sent = []
    holder = {}
    runtime = FakeAuthoringRuntime([{"type": "done"}])
    correction = "改为下载最新一封电子发票"

    async def send(payload):
        sent.append(payload)
        if payload.get("type") == "authoring_validation_result":
            state = holder["state"]
            assert state.ready.is_set() is False
            await holder["coordinator"].handle_event({
                "event": "authoring_user_message",
                "session_id": "s-validation",
                "message": correction,
            })
        return {"success": True}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {"status": "success", "records": [], "capture_files": []},
    )
    coordinator, state = await _start_validation_coordinator(
        send_event=send,
        runtime=runtime,
    )
    holder.update({"coordinator": coordinator, "state": state})

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "playbook_body": {"steps": []},
        })
        await asyncio.wait_for(coordinator.wait("s-validation"), timeout=1)

        assert len(runtime.requests) == 2
        assert correction in runtime.requests[-1].goal
        assert state.ready.is_set() is True
    finally:
        await coordinator.cancel_all()


async def test_correction_during_validation_suppresses_stale_result(monkeypatch) -> None:
    sent = []
    runner_started = threading.Event()
    release_runner = threading.Event()
    runtime = FakeAuthoringRuntime([{"type": "done"}])
    correction = "改为下载最新一封电子发票"

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def run(_job):
        runner_started.set()
        release_runner.wait(timeout=2)
        return {"status": "success", "records": [], "capture_files": []}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        run,
    )
    coordinator, state = await _start_validation_coordinator(
        send_event=send,
        runtime=runtime,
    )

    validation = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "draft_revision": 3,
        "playbook_body": {"steps": []},
    }))
    try:
        async with asyncio.timeout(1):
            while not runner_started.is_set():
                await asyncio.sleep(0.01)
        await coordinator.handle_event({
            "event": "authoring_user_message",
            "session_id": "s-validation",
            "message": correction,
        })
        release_runner.set()
        await validation
        await asyncio.wait_for(coordinator.wait("s-validation"), timeout=1)

        assert not any(
            item.get("type") == "authoring_validation_result" for item in sent
        )
        assert len(runtime.requests) == 2
        assert correction in runtime.requests[-1].goal
        assert state.ready.is_set() is True
    finally:
        release_runner.set()
        await asyncio.gather(validation, return_exceptions=True)
        await coordinator.cancel_all()


async def test_missing_login_credentials_returns_public_login_message(monkeypatch) -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {
            "status": "failed",
            "fail_reason": "OTHER",
            "error_info": {
                "message": "login action missing resolved username or password",
                "step_id": "login-step",
            },
        },
    )
    coordinator, _state = await _start_validation_coordinator(send_event=send)

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "draft_revision": 7,
            "playbook_body": {"steps": []},
        })
        result_event = next(
            item for item in sent if item["type"] == "authoring_validation_result"
        )
        assert result_event["failed_step_id"] == "login-step"
        assert result_event["error_message"] == (
            "登录状态已失效，请重新登录后让 Agent 继续制作模板"
        )
        assert "resolved username" not in json.dumps(sent, ensure_ascii=False)
    finally:
        await coordinator.cancel_all()


@pytest.mark.parametrize(
    ("runner_result", "expected_message"),
    [
        (
            {
                "status": "failed",
                "fail_reason": "PAGE_CHANGED",
                "error_info": {"message": "internal profile path /tmp/profile"},
            },
            "页面结构发生变化，模板需要继续修复",
        ),
        (
            {
                "status": "failed",
                "fail_reason": "OTHER",
                "error_info": {
                    "message": "browser stack with private params",
                    "action": "download",
                    "step_id": "download-step",
                },
            },
            "文件下载验证失败，请继续修复下载步骤",
        ),
        (
            {
                "status": "failed",
                "fail_reason": "OTHER",
                "error_info": {"message": "private stack details"},
            },
            "模板重放验证失败，请继续修复",
        ),
        (
            {
                "status": "failed",
                "fail_reason": "OTHER",
                "error_info": {"message": "selector lookup timed out"},
            },
            "页面结构发生变化，模板需要继续修复",
        ),
    ],
)
async def test_validation_errors_are_mapped_to_business_messages(
    monkeypatch, runner_result, expected_message,
) -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: runner_result,
    )
    coordinator, _state = await _start_validation_coordinator(send_event=send)

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "draft_revision": 7,
            "playbook_body": {"steps": []},
        })
        result_event = next(
            item for item in sent if item["type"] == "authoring_validation_result"
        )
        assert result_event["error_message"] == expected_message
        assert str((runner_result.get("error_info") or {}).get("message") or "") not in (
            result_event["error_message"]
        )
    finally:
        await coordinator.cancel_all()


async def test_download_step_context_wins_over_page_changed(monkeypatch) -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {
            "status": "failed",
            "fail_reason": "PAGE_CHANGED",
            "error_info": {
                "message": "Timeout 600000ms exceeded",
                "step_id": "download-invoice",
            },
        },
    )
    coordinator, _state = await _start_validation_coordinator(send_event=send)

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "playbook_body": {
                "steps": [
                    {"id": "open-inbox", "action": "click"},
                    {"id": "download-invoice", "action": "download"},
                ],
            },
        })
        result_event = next(
            item for item in sent if item["type"] == "authoring_validation_result"
        )
        assert result_event["failed_step_id"] == "download-invoice"
        assert result_event["error_message"] == "文件下载验证失败，请继续修复下载步骤"
    finally:
        await coordinator.cancel_all()


async def test_failed_replay_retains_credentials_without_logging_them(
    monkeypatch, caplog,
) -> None:
    sent = []
    username = "failed-user-secret"
    password = "failed-password-secret"

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {
            "status": "failed",
            "fail_reason": "OTHER",
            "error_info": {"message": "backend-only failure detail"},
        },
    )
    coordinator, state = await _start_validation_coordinator(send_event=send)
    assert state.tools is not None
    await state.tools.fill(selector='input[name="email"]', value=username)
    await state.tools.fill(selector='input[name="password"]', value=password)
    assert state.validation_params == {
        "login_username": username,
        "login_password": password,
    }

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "playbook_body": {"steps": []},
        })
        assert state.validation_params == {
            "login_username": username,
            "login_password": password,
        }
        serialized_events = json.dumps(sent, ensure_ascii=False)
        serialized_logs = "\n".join(record.getMessage() for record in caplog.records)
        assert username not in serialized_events
        assert password not in serialized_events
        assert username not in serialized_logs
        assert password not in serialized_logs
        traces = [item for item in sent if item.get("type") == "authoring_trace"]
        assert traces
        assert username not in json.dumps(traces, ensure_ascii=False)
        assert password not in json.dumps(traces, ensure_ascii=False)
    finally:
        await coordinator.cancel_all()


async def test_runner_exception_emits_failure_retains_credentials_and_restores_session(
    monkeypatch,
) -> None:
    sent = []
    sessions = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        session = FakeSession()
        sessions.append(session)
        return session

    def crash(_job):
        raise RuntimeError("stack includes login_password and /private/profile")

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright", crash,
    )
    coordinator, state = await _start_validation_coordinator(
        send_event=send, session_factory=session_factory,
    )
    original_tools = state.tools
    original_frame_task = state.frame_task
    state.validation_params.update({
        "login_username": "exception-user-secret",
        "login_password": "exception-password-secret",
    })

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "draft_revision": 7,
            "playbook_body": {"steps": []},
        })
        result_event = next(
            item for item in sent if item["type"] == "authoring_validation_result"
        )
        assert result_event["status"] == "failed"
        assert result_event["draft_revision"] == 7
        assert result_event["error_message"] == "模板重放验证失败，请继续修复"
        assert state.validation_params == {
            "login_username": "exception-user-secret",
            "login_password": "exception-password-secret",
        }
        assert state.session is sessions[-1]
        assert state.session.closed is False
        assert state.tools is not original_tools
        assert state.tools is not None
        assert state.tools.session is state.session
        assert original_frame_task is not None and original_frame_task.done()
        assert (await state.tools.observe_page())["url"] == "https://fixture.test"
        await state.tools.fill(selector="#query", value="restored query")
        assert not any(
            item.get("type") == "authoring_status" and item.get("status") == "draft_ready"
            for item in sent
        )
        serialized_events = json.dumps(sent, ensure_ascii=False)
        assert "exception-user-secret" not in serialized_events
        assert "exception-password-secret" not in serialized_events
        assert "/private/profile" not in serialized_events
    finally:
        await coordinator.cancel_all()


@pytest.mark.parametrize("close_method", ["cancel", "close"])
async def test_cancel_and_close_clear_in_memory_secrets(close_method) -> None:
    async def send(_payload):
        return {"success": True}

    coordinator, state = await _start_validation_coordinator(send_event=send)
    state.validation_params.update({
        "login_username": "cancel-user-secret",
        "login_password": "cancel-password-secret",
    })
    state.redaction_values.update({"cancel-user-secret", "cancel-password-secret"})
    state.model_token = "cancel-model-token-secret"

    if close_method == "cancel":
        await coordinator.cancel("s-validation")
    else:
        await coordinator._close_state(state)

    assert state.validation_params == {}
    assert state.redaction_values == set()
    assert state.model_token == ""
    await coordinator.cancel_all()


async def test_concurrent_validations_run_serially_with_one_live_session(monkeypatch) -> None:
    sent = []
    sessions = []
    first_started = threading.Event()
    release_first = threading.Event()
    runner_calls = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        session = FakeSession()
        sessions.append(session)
        return session

    def run(job):
        runner_calls.append(job["job_id"])
        if len(runner_calls) == 1:
            first_started.set()
            release_first.wait(timeout=2)
        return {"status": "success", "records": [], "capture_files": []}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright", run,
    )
    coordinator, state = await _start_validation_coordinator(
        send_event=send, session_factory=session_factory,
    )
    first = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    assert await asyncio.to_thread(first_started.wait, 1)
    second = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_sample_verify",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))

    try:
        await asyncio.sleep(0.05)
        assert len(runner_calls) == 1
        release_first.set()
        await asyncio.gather(first, second)
        assert len(runner_calls) == 2
        assert sum(
            item.get("type") == "authoring_validation_result" for item in sent
        ) == 2
        assert sum(not session.closed for session in sessions) == 1
        assert state.tools is not None
        assert state.tools.session is state.session
        assert state.frame_task is not None and not state.frame_task.done()
        assert not state.validation_tasks
    finally:
        release_first.set()
        await coordinator.cancel_all()


async def test_cancel_during_validation_suppresses_results_and_waiting_replay(monkeypatch) -> None:
    sent = []
    runner_started = threading.Event()
    release_runner = threading.Event()
    runner_calls = 0

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def run(_job):
        nonlocal runner_calls
        runner_calls += 1
        runner_started.set()
        release_runner.wait(timeout=2)
        return {"status": "success", "records": [], "capture_files": []}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright", run,
    )
    coordinator, state = await _start_validation_coordinator(send_event=send)
    first = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    assert await asyncio.to_thread(runner_started.wait, 1)
    second = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_sample_verify",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))

    try:
        cancel_task = asyncio.create_task(coordinator.cancel("s-validation"))
        await asyncio.sleep(0.05)
        assert cancel_task.done() is False
        release_runner.set()
        await asyncio.wait_for(cancel_task, timeout=1)
        await asyncio.gather(first, second, return_exceptions=True)
        assert state.closed is True
        assert state.validation_params == {}
        assert runner_calls == 1
        assert not any(
            item.get("type") == "authoring_validation_result" for item in sent
        )
        assert state.session is None
        assert state.tools is None
        assert state.frame_task is None
    finally:
        release_runner.set()
        await asyncio.gather(first, second, return_exceptions=True)
        await coordinator.cancel_all()


async def test_cancel_during_validation_signals_runner_before_cleanup_ack(monkeypatch) -> None:
    runner_started = threading.Event()
    runner_stopped = threading.Event()

    async def send(_payload):
        return {"success": True}

    def run(job):
        runner_started.set()
        cancel_event = job["cancel_event"]
        assert cancel_event.wait(timeout=1)
        runner_stopped.set()
        return {"status": "failed", "records": [], "capture_files": []}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright", run,
    )
    coordinator, state = await _start_validation_coordinator(send_event=send)
    validation = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    assert await asyncio.to_thread(runner_started.wait, 1)

    await asyncio.wait_for(coordinator.cancel("s-validation"), timeout=1)
    await asyncio.gather(validation, return_exceptions=True)

    assert runner_stopped.is_set()
    assert state.validation_runner_task is None
    assert state.validation_cancel_event is None
    assert "s-validation" not in coordinator._states


async def test_wait_includes_active_validation(monkeypatch) -> None:
    runner_started = threading.Event()
    release_runner = threading.Event()

    async def send(_payload):
        return {"success": True}

    def run(_job):
        runner_started.set()
        release_runner.wait(timeout=2)
        return {"status": "success", "records": [], "capture_files": []}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright", run,
    )
    coordinator, _state = await _start_validation_coordinator(send_event=send)
    validation = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    assert await asyncio.to_thread(runner_started.wait, 1)
    waiter = asyncio.create_task(coordinator.wait("s-validation"))

    try:
        await asyncio.sleep(0.05)
        assert waiter.done() is False
        release_runner.set()
        await asyncio.gather(validation, waiter)
    finally:
        release_runner.set()
        await asyncio.gather(validation, waiter, return_exceptions=True)
        await coordinator.cancel_all()


async def test_wait_includes_queued_validation_after_first_finishes(monkeypatch) -> None:
    first_started = threading.Event()
    release_first = threading.Event()
    second_started = threading.Event()
    release_second = threading.Event()
    runner_calls = 0

    async def send(_payload):
        return {"success": True}

    def run(_job):
        nonlocal runner_calls
        runner_calls += 1
        if runner_calls == 1:
            first_started.set()
            release_first.wait(timeout=2)
        else:
            second_started.set()
            release_second.wait(timeout=2)
        return {"status": "success", "records": [], "capture_files": []}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright", run,
    )
    coordinator, _state = await _start_validation_coordinator(send_event=send)
    first = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    assert await asyncio.to_thread(first_started.wait, 1)
    second = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_sample_verify",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    waiter = asyncio.create_task(coordinator.wait("s-validation"))

    try:
        release_first.set()
        assert await asyncio.to_thread(second_started.wait, 1)
        await asyncio.sleep(0.05)
        assert waiter.done() is False
        release_second.set()
        await asyncio.gather(first, second, waiter)
        assert runner_calls == 2
    finally:
        release_first.set()
        release_second.set()
        await asyncio.gather(first, second, waiter, return_exceptions=True)
        await coordinator.cancel_all()


async def test_validation_waits_for_inflight_open_and_restores_tools(monkeypatch) -> None:
    sent = []
    sessions = []
    open_started = threading.Event()
    release_open = threading.Event()

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        if not sessions:
            open_started.set()
            release_open.wait(timeout=2)
        session = FakeSession()
        sessions.append(session)
        return session

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {"status": "success", "records": [], "capture_files": []},
    )
    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([{"type": "done"}]),
        session_factory=session_factory,
        settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
        enabled=True,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s-open-validation",
        "natural_language_goal": "打开并验证",
    })
    assert await asyncio.to_thread(open_started.wait, 1)
    validation = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-open-validation",
        "playbook_body": {"steps": []},
    }))

    try:
        release_open.set()
        await asyncio.wait_for(validation, timeout=2)
        state = coordinator._states["s-open-validation"]
        assert len(sessions) == 2
        assert sessions[0].closed is True
        assert state.session is sessions[1]
        assert state.tools is not None
        assert state.tools.session is state.session
        assert state.frame_task is not None and not state.frame_task.done()
    finally:
        release_open.set()
        await coordinator.cancel_all()


async def test_validation_snapshot_does_not_clear_new_recovery_credentials(monkeypatch) -> None:
    sent = []
    jobs = []
    old_username = "old-validation-user"
    new_username = "new-recovery-user"

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def run(job):
        jobs.append(job)
        return {"status": "success", "records": [], "capture_files": []}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright", run,
    )
    coordinator, state = await _start_validation_coordinator(send_event=send)
    original_restore = coordinator._restore_validation_session

    async def restore_and_capture_new_credentials(current_state):
        await original_restore(current_state)
        assert current_state.tools is not None
        await current_state.tools.fill(selector='input[name="email"]', value=new_username)

    monkeypatch.setattr(coordinator, "_restore_validation_session", restore_and_capture_new_credentials)
    assert state.tools is not None
    await state.tools.fill(selector='input[name="email"]', value=old_username)

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "playbook_body": {"steps": []},
        })
        assert jobs[0]["params"]["login_username"] == old_username
        assert state.validation_params == {"login_username": new_username}
    finally:
        await coordinator.cancel_all()


async def test_validation_recovery_failure_cleans_partial_state(monkeypatch, caplog) -> None:
    sent = []
    sessions = []
    recovery_secret = "/private/profile/recovery-secret"

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        if sessions:
            raise RuntimeError(recovery_secret)
        session = FakeSession()
        sessions.append(session)
        return session

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {"status": "success", "records": [], "capture_files": []},
    )
    coordinator, state = await _start_validation_coordinator(
        send_event=send, session_factory=session_factory,
    )
    state.validation_params.update({
        "login_username": "recovery-user-secret",
        "login_password": "recovery-password-secret",
    })
    state.redaction_values.update(state.validation_params.values())
    state.model_token = "recovery-model-token-secret"
    runtime_config_path = Path(state.runtime_config_dir.name)
    assert runtime_config_path.exists()

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "playbook_body": {"steps": []},
        })
        assert state.session is None
        assert state.tools is None
        assert state.frame_task is None
        assert state.ready.is_set() is False
        assert state.validation_params == {}
        assert state.redaction_values == set()
        assert state.model_token == ""
        assert state.closed is True
        assert "s-validation" not in coordinator._states
        assert runtime_config_path.exists() is False
        error_event = next(item for item in sent if item.get("type") == "authoring_error")
        assert error_event["error"] == "浏览器会话恢复失败，请重新开始模板制作"
        assert not any(
            item.get("type") == "authoring_status" and item.get("status") == "draft_ready"
            for item in sent
        )
        serialized = json.dumps(sent, ensure_ascii=False)
        logs = "\n".join(record.getMessage() for record in caplog.records)
        assert recovery_secret not in serialized
        assert recovery_secret not in logs
    finally:
        await coordinator.cancel_all()


async def test_download_word_in_raw_error_does_not_override_failed_action(monkeypatch) -> None:
    sent = []

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {
            "status": "failed",
            "fail_reason": "OTHER",
            "error_info": {
                "message": "/tmp/download-cache/profile failed",
                "step_id": "click-submit",
                "action": "click",
            },
        },
    )
    coordinator, _state = await _start_validation_coordinator(send_event=send)

    try:
        await coordinator.handle_event({
            "event": "authoring_replay",
            "session_id": "s-validation",
            "playbook_body": {"steps": [{"id": "click-submit", "action": "click"}]},
        })
        result = next(item for item in sent if item.get("type") == "authoring_validation_result")
        assert result["error_message"] == "模板重放验证失败，请继续修复"
    finally:
        await coordinator.cancel_all()


async def test_cancel_during_blocked_recovery_closes_late_session(monkeypatch) -> None:
    sent = []
    sessions = []
    recovery_started = threading.Event()
    release_recovery = threading.Event()

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        session = FakeSession()
        sessions.append(session)
        if len(sessions) == 2:
            recovery_started.set()
            release_recovery.wait(timeout=2)
        return session

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {"status": "success", "records": [], "capture_files": []},
    )
    coordinator, state = await _start_validation_coordinator(
        send_event=send, session_factory=session_factory,
    )
    validation = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    assert await asyncio.to_thread(recovery_started.wait, 1)

    try:
        await asyncio.wait_for(coordinator.cancel("s-validation"), timeout=0.3)
        events_after_cancel = len(sent)
        assert sessions[1].closed is False
        release_recovery.set()
        await asyncio.gather(validation, return_exceptions=True)
        async with asyncio.timeout(1):
            while not sessions[1].closed:
                await asyncio.sleep(0.01)

        assert sessions[1].closed is True
        assert sessions[1].closed_thread_id == sessions[1].created_thread_id
        assert "s-validation" not in coordinator._states
        assert state.closed is True
        assert state.session is None
        assert state.tools is None
        assert state.frame_task is None
        await asyncio.sleep(0.05)
        assert len(sent) == events_after_cancel
        assert not any(
            item.get("type") == "authoring_status" and item.get("status") == "draft_ready"
            for item in sent
        )
    finally:
        release_recovery.set()
        await asyncio.gather(validation, return_exceptions=True)
        await coordinator.cancel_all()


async def test_cancelled_validation_uses_worker_abandon_close(monkeypatch) -> None:
    sessions = []
    recovery_started = threading.Event()
    release_recovery = threading.Event()

    async def send(_payload):
        return {"success": True}

    def session_factory(**_kwargs):
        session = FakeSession()
        sessions.append(session)
        if len(sessions) == 2:
            recovery_started.set()
            release_recovery.wait(timeout=2)
        return session

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {"status": "success", "records": [], "capture_files": []},
    )
    coordinator, state = await _start_validation_coordinator(
        send_event=send, session_factory=session_factory,
    )
    validation = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    assert await asyncio.to_thread(recovery_started.wait, 1)

    try:
        validation.cancel()
        await asyncio.gather(validation, return_exceptions=True)
        release_recovery.set()
        async with asyncio.timeout(1):
            while not sessions[1].closed:
                await asyncio.sleep(0.01)
        assert state.closed is False
        assert state.session is None
        assert state.tools is None
        assert state.frame_task is None
        assert sessions[1].closed_thread_id == sessions[1].created_thread_id
    finally:
        release_recovery.set()
        await asyncio.gather(validation, return_exceptions=True)
        await coordinator.cancel_all()


async def test_cancel_consumes_completed_recovery_future_in_executor_thread(
    monkeypatch,
) -> None:
    sent = []
    sessions = []
    recovery_future_done = asyncio.Event()
    original_shield = asyncio.shield
    shield_calls = 0

    async def send(payload):
        sent.append(payload)
        return {"success": True}

    def session_factory(**_kwargs):
        session = FakeSession()
        sessions.append(session)
        return session

    def controlled_shield(future):
        nonlocal shield_calls
        shield_calls += 1
        if shield_calls == 1:
            async def hold_after_completion():
                while not future.done():
                    await asyncio.sleep(0)
                recovery_future_done.set()
                await asyncio.Event().wait()

            return hold_after_completion()
        return original_shield(future)

    monkeypatch.setattr(
        "finance_browser_agent.playwright_runner.run_playbook_with_playwright",
        lambda _job: {"status": "success", "records": [], "capture_files": []},
    )
    coordinator, state = await _start_validation_coordinator(
        send_event=send, session_factory=session_factory,
    )
    monkeypatch.setattr(
        "finance_browser_agent.authoring.coordinator.asyncio.shield",
        controlled_shield,
    )
    validation = asyncio.create_task(coordinator.handle_event({
        "event": "authoring_replay",
        "session_id": "s-validation",
        "playbook_body": {"steps": []},
    }))
    await asyncio.wait_for(recovery_future_done.wait(), timeout=1)
    assert len(sessions) == 2
    assert sessions[1].closed is False

    try:
        await asyncio.wait_for(coordinator.cancel("s-validation"), timeout=1)
        events_after_cancel = len(sent)
        await asyncio.gather(validation, return_exceptions=True)
        assert sessions[1].closed is True
        assert sessions[1].close_count == 1
        assert sessions[1].closed_thread_id == sessions[1].created_thread_id
        assert "s-validation" not in coordinator._states
        assert state.session is None
        assert state.tools is None
        assert state.frame_task is None
        await asyncio.sleep(0.05)
        assert len(sent) == events_after_cancel
        assert not any(
            item.get("type") == "authoring_status" and item.get("status") == "draft_ready"
            for item in sent
        )
    finally:
        await asyncio.gather(validation, return_exceptions=True)
        await coordinator.cancel_all()


async def test_cancel_waits_for_committed_recovery_result_before_closing() -> None:
    async def send(_payload):
        return {"success": True}

    coordinator, state = await _start_validation_coordinator(send_event=send)
    ownership = coordinator_module._RecoveryOpenOwnership()
    assert ownership.commit_result(state_closed=False) is True
    open_future = asyncio.get_running_loop().create_future()
    waiter = asyncio.create_task(
        coordinator._await_recovery_open(state, open_future, ownership),
    )
    await asyncio.sleep(0)

    try:
        waiter.cancel()
        await asyncio.sleep(0)
        assert ownership.cancelled is True
        assert waiter.done() is False

        late_session = await coordinator._call_in_session_thread(state, FakeSession)
        open_future.set_result(late_session)
        result = await asyncio.gather(waiter, return_exceptions=True)

        assert isinstance(result[0], asyncio.CancelledError)
        assert late_session.closed is True
        assert late_session.close_count == 1
        assert late_session.closed_thread_id == late_session.created_thread_id
    finally:
        if not open_future.done():
            open_future.set_result(None)
        await asyncio.gather(waiter, return_exceptions=True)
        await coordinator.cancel_all()
