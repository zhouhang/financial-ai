from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class RuntimeRequest:
    session_id: str
    goal: str = field(repr=False)
    model: str
    model_base_url: str
    model_token: str = field(repr=False)
    runtime_config_dir: str = field(default="", repr=False)
    resume_session_id: str = ""
    system_prompt: str = ""
    allowed_tools: tuple[str, ...] = ()
    mcp_servers: dict[str, Any] = field(default_factory=dict)
    max_turns: int = 80


class AuthoringRuntime(Protocol):
    async def run(self, request: RuntimeRequest) -> AsyncIterator[dict[str, Any]]:
        raise NotImplementedError


class FakeAuthoringRuntime:
    """Deterministic runtime used by coordinator tests."""

    def __init__(self, events: Iterable[dict[str, Any]]) -> None:
        self._events = [dict(event) for event in events]
        self.requests: list[RuntimeRequest] = []

    async def run(self, request: RuntimeRequest) -> AsyncIterator[dict[str, Any]]:
        self.requests.append(request)
        for event in self._events:
            yield dict(event)


class ClaudeAuthoringRuntime:
    """Claude Agent SDK adapter with a deliberately restricted tool surface.

    The SDK import stays inside ``run`` so normal deterministic Playbook execution can
    start even when authoring dependencies are not installed or the feature is disabled.
    """

    async def run(self, request: RuntimeRequest) -> AsyncIterator[dict[str, Any]]:
        try:
            from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient
        except ImportError as exc:
            yield {
                "type": "error",
                "error": "claude-agent-sdk is required for browser template authoring",
                "detail": str(exc),
            }
            return

        runtime_env = {
            "ANTHROPIC_BASE_URL": request.model_base_url,
            "ANTHROPIC_API_KEY": request.model_token,
            "ANTHROPIC_AUTH_TOKEN": request.model_token,
            "ANTHROPIC_MODEL": request.model,
        }
        if request.runtime_config_dir:
            runtime_env["CLAUDE_CONFIG_DIR"] = request.runtime_config_dir
        options_kwargs: dict[str, Any] = {
            "tools": [],
            "system_prompt": request.system_prompt,
            "mcp_servers": request.mcp_servers,
            "strict_mcp_config": True,
            "allowed_tools": list(request.allowed_tools),
            "permission_mode": "dontAsk",
            "setting_sources": [],
            "skills": [],
            "plugins": [],
            "model": request.model,
            "max_turns": request.max_turns,
            "env": runtime_env,
        }
        if request.resume_session_id:
            options_kwargs["resume"] = request.resume_session_id

        options = ClaudeAgentOptions(**options_kwargs)
        try:
            client = ClaudeSDKClient(options=options)
        except TypeError:
            client = ClaudeSDKClient(options)
        try:
            connect = getattr(client, "connect", None)
            prompt_sent = False
            if callable(connect):
                try:
                    await connect()
                except TypeError:
                    await connect(request.goal)
                    prompt_sent = True
            query = getattr(client, "query", None)
            if callable(query) and not prompt_sent:
                await query(request.goal)
            elif not prompt_sent:
                raise RuntimeError("ClaudeSDKClient exposes neither query() nor connect()")
            async for message in client.receive_response():
                for event in _normalize_sdk_message(message):
                    yield event
        except Exception as exc:  # noqa: BLE001
            yield {"type": "error", "error": str(exc)}
        finally:
            disconnect = getattr(client, "disconnect", None)
            if callable(disconnect):
                await disconnect()


def _normalize_sdk_message(message: Any) -> list[dict[str, Any]]:
    """Convert SDK dataclasses (and compatible test doubles) to transport dictionaries."""
    class_name = type(message).__name__
    if class_name == "SystemMessage":
        data = _object_mapping(message)
        system_data = _object_mapping(data.get("data"))
        session_id = str(
            data.get("session_id")
            or data.get("sessionId")
            or system_data.get("session_id")
            or system_data.get("sessionId")
            or ""
        )
        return [{"type": "provider_session", "session_id": session_id}] if session_id else []
    if class_name in {"ResultMessage", "DoneMessage"}:
        data = _object_mapping(message)
        result: list[dict[str, Any]] = []
        session_id = str(data.get("session_id") or data.get("sessionId") or "")
        if session_id:
            result.append({"type": "provider_session", "session_id": session_id})
        if data.get("is_error") or data.get("error"):
            result.append({
                "type": "error",
                "error": str(
                    data.get("error")
                    or data.get("result")
                    or data.get("subtype")
                    or "SDK error"
                ),
            })
        else:
            result.append({"type": "done", "result": data.get("result")})
        return result

    data = _object_mapping(message)
    content = data.get("content")
    if content is None and "message" in data:
        content = _object_mapping(data["message"]).get("content")
    events: list[dict[str, Any]] = []
    for block in content if isinstance(content, list) else []:
        block_data = _object_mapping(block)
        block_type = str(block_data.get("type") or type(block).__name__).lower()
        if "text" in block_type or "text" in block_data:
            text = str(block_data.get("text") or "")
            if text:
                events.append({"type": "assistant_delta", "text": text})
        elif "tooluse" in block_type.replace("_", "") or block_type == "tool_use":
            events.append({
                "type": "tool_call",
                "id": str(block_data.get("id") or ""),
                "name": _normalize_tool_name(str(block_data.get("name") or "")),
                "input": block_data.get("input") if isinstance(block_data.get("input"), dict) else {},
            })
        elif "toolresult" in block_type.replace("_", "") or block_type == "tool_result":
            events.append({
                "type": "tool_result",
                "tool_use_id": str(block_data.get("tool_use_id") or ""),
                "content": block_data.get("content"),
                "is_error": bool(block_data.get("is_error", False)),
            })
    return events


def _normalize_tool_name(value: str) -> str:
    prefix = "mcp__browser_authoring__"
    return value[len(prefix) :] if value.startswith(prefix) else value


def _object_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if dataclasses.is_dataclass(value):
        return {
            field.name: getattr(value, field.name)
            for field in dataclasses.fields(value)
        }
    raw = getattr(value, "__dict__", None)
    return dict(raw) if isinstance(raw, dict) else {}
