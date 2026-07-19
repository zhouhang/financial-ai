from __future__ import annotations

import sys
from dataclasses import dataclass
from types import SimpleNamespace

from finance_browser_agent.authoring.runtime import (
    ClaudeAuthoringRuntime,
    FakeAuthoringRuntime,
    RuntimeRequest,
    _normalize_sdk_message,
)


def _request(**overrides):
    values = {
        "session_id": "s1",
        "goal": "打开测试页",
        "model": "deepseek-v4-pro",
        "model_base_url": "http://proxy",
        "model_token": "token",
    }
    values.update(overrides)
    return RuntimeRequest(**values)


async def test_fake_runtime_emits_tool_call_and_done() -> None:
    runtime = FakeAuthoringRuntime([
        {"type": "assistant_delta", "text": "先打开测试页面"},
        {"type": "tool_call", "name": "navigate", "input": {"url": "http://fixture.test"}},
        {"type": "done"},
    ])

    events = [event async for event in runtime.run(_request())]

    assert [event["type"] for event in events] == ["assistant_delta", "tool_call", "done"]
    assert runtime.requests[0].model_token == "token"


def test_runtime_request_repr_hides_model_token() -> None:
    token = "runtime-model-token-secret"
    goal = "账号：runtime-user-secret，密码：runtime-password-secret"
    runtime_config_dir = "/tmp/runtime-config-secret-path"

    request_repr = repr(_request(
        model_token=token,
        goal=goal,
        runtime_config_dir=runtime_config_dir,
    ))

    assert token not in request_repr
    assert goal not in request_repr
    assert runtime_config_dir not in request_repr


def test_normalizer_preserves_nested_sdk_dataclass_block_types() -> None:
    @dataclass
    class ToolUseBlock:
        id: str
        name: str
        input: dict

    @dataclass
    class ToolResultBlock:
        tool_use_id: str
        content: str
        is_error: bool = False

    @dataclass
    class AssistantMessage:
        content: list
        model: str

    @dataclass
    class UserMessage:
        content: list

    assert _normalize_sdk_message(AssistantMessage(
        content=[ToolUseBlock(
            "call-1",
            "mcp__browser_authoring__navigate",
            {"url": "https://example.test"},
        )],
        model="deepseek-v4-pro",
    )) == [{
        "type": "tool_call",
        "id": "call-1",
        "name": "navigate",
        "input": {"url": "https://example.test"},
    }]
    assert _normalize_sdk_message(UserMessage(
        content=[ToolResultBlock("call-1", "ok")],
    )) == [{
        "type": "tool_result",
        "tool_use_id": "call-1",
        "content": "ok",
        "is_error": False,
    }]


def test_normalizer_preserves_sdk_error_subtype() -> None:
    @dataclass
    class ResultMessage:
        is_error: bool
        subtype: str
        result: str | None = None

    assert _normalize_sdk_message(ResultMessage(
        is_error=True,
        subtype="error_max_turns",
    )) == [{"type": "error", "error": "error_max_turns"}]


async def test_claude_runtime_is_optional_and_normalizes_sdk_messages(monkeypatch) -> None:
    captured = {}

    class ClaudeAgentOptions:
        def __init__(self, **kwargs):
            captured["options"] = kwargs

    class SystemMessage:
        def __init__(self):
            self.subtype = "init"
            self.data = {"session_id": "provider-1"}

    class TextBlock:
        def __init__(self):
            self.type = "text"
            self.text = "正在观察"

    class AssistantMessage:
        def __init__(self):
            self.content = [TextBlock()]

    class ResultMessage:
        def __init__(self):
            self.session_id = "provider-1"
            self.result = "ok"
            self.is_error = False

    class ClaudeSDKClient:
        def __init__(self, *, options):
            captured["client_options"] = options

        async def connect(self):
            captured["connected"] = True

        async def query(self, prompt):
            captured["prompt"] = prompt

        async def receive_response(self):
            for message in (SystemMessage(), AssistantMessage(), ResultMessage()):
                yield message

        async def disconnect(self):
            captured["disconnected"] = True

    monkeypatch.setitem(sys.modules, "claude_agent_sdk", SimpleNamespace(
        ClaudeAgentOptions=ClaudeAgentOptions,
        ClaudeSDKClient=ClaudeSDKClient,
    ))
    runtime = ClaudeAuthoringRuntime()

    events = [event async for event in runtime.run(_request(
        system_prompt="restricted",
        allowed_tools=("mcp__browser_authoring__observe_page",),
        mcp_servers={"browser_authoring": object()},
        resume_session_id="provider-old",
        runtime_config_dir="/tmp/authoring-runtime",
    ))]

    assert [event["type"] for event in events] == [
        "provider_session", "assistant_delta", "provider_session", "done"
    ]
    assert captured["options"]["env"]["ANTHROPIC_BASE_URL"] == "http://proxy"
    assert captured["options"]["env"]["CLAUDE_CONFIG_DIR"] == "/tmp/authoring-runtime"
    assert captured["options"]["resume"] == "provider-old"
    assert captured["options"]["tools"] == []
    assert captured["options"]["strict_mcp_config"] is True
    assert captured["options"]["permission_mode"] == "dontAsk"
    assert captured["options"]["setting_sources"] == []
    assert captured["options"]["skills"] == []
    assert captured["connected"] is True
    assert captured["prompt"] == "打开测试页"
    assert captured["disconnected"] is True
