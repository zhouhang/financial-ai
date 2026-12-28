from __future__ import annotations

import asyncio
import json
from typing import Any

from finance_browser_agent import data_agent_ws
from finance_browser_agent.data_agent_ws import DataAgentWsClient
from finance_browser_agent.tally_client import BrowserAgentConfig, BrowserAgentTallyClient


async def test_default_connector_disables_environment_proxy(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_connect(url: str, **kwargs: Any) -> object:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(data_agent_ws.websockets, "connect", fake_connect)

    await data_agent_ws._default_connector("ws://127.0.0.1:8100/browser-agent")

    assert captured["url"] == "ws://127.0.0.1:8100/browser-agent"
    assert captured["kwargs"]["max_size"] is None
    assert captured["kwargs"]["proxy"] is None


class _FakeWs:
    def __init__(self, *, disconnect_first_request: bool = False) -> None:
        self.disconnect_first_request = disconnect_first_request
        self.sent: list[dict[str, Any]] = []
        self._queue: asyncio.Queue[Any] = asyncio.Queue()

    async def send(self, raw: str) -> None:
        msg = json.loads(raw)
        self.sent.append(msg)
        msg_type = str(msg.get("type") or "")
        if msg_type == "hello":
            return
        if self.disconnect_first_request:
            await self._queue.put(ConnectionError("data-agent WS 已断开"))
            return
        await self._queue.put(
            json.dumps(
                {
                    "type": "result",
                    "id": msg.get("id"),
                    "ok": True,
                    "data": {"success": True, "sync_job_id": msg.get("sync_job_id")},
                }
            )
        )

    async def recv(self) -> str:
        return json.dumps({"type": "hello_ack", "ok": True})

    def __aiter__(self) -> "_FakeWs":
        return self

    async def __anext__(self) -> str:
        item = await self._queue.get()
        if isinstance(item, BaseException):
            raise item
        return str(item)

    async def close(self) -> None:
        return None


class _NoConcurrentSendWs(_FakeWs):
    def __init__(self) -> None:
        super().__init__()
        self.sending = False

    async def send(self, raw: str) -> None:
        if self.sending:
            raise RuntimeError("concurrent send")
        self.sending = True
        try:
            await asyncio.sleep(0.01)
            await super().send(raw)
        finally:
            self.sending = False


class _TimeoutWs(_FakeWs):
    async def send(self, raw: str) -> None:
        msg = json.loads(raw)
        self.sent.append(msg)


async def test_event_sends_are_serialized() -> None:
    socket = _NoConcurrentSendWs()

    async def connector(_url: str) -> _NoConcurrentSendWs:
        return socket

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
    )
    assert await client.connect()

    results = await asyncio.gather(
        client.send_event({"type": "authoring_frame", "frame_id": 1}),
        client.send_event({"type": "authoring_status", "status": "exploring"}),
    )

    assert all(result["success"] for result in results)


async def test_confirmed_event_ack_is_sent_after_handler_completes() -> None:
    socket = _FakeWs()
    handled: list[dict[str, Any]] = []

    async def connector(_url: str) -> _FakeWs:
        return socket

    async def handle_event(payload: dict[str, Any]) -> None:
        handled.append(payload)

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
        event_handler=handle_event,
    )
    assert await client.connect()
    await socket._queue.put(json.dumps({
        "type": "event",
        "event": "authoring_cancel",
        "session_id": "s1",
        "command_id": "command-1",
    }))

    async with asyncio.timeout(1):
        while not any(item.get("type") == "authoring_command_ack" for item in socket.sent):
            await asyncio.sleep(0.01)

    ack = next(item for item in socket.sent if item.get("type") == "authoring_command_ack")
    assert handled[0]["event"] == "authoring_cancel"
    assert ack == {
        "type": "authoring_command_ack",
        "command_id": "command-1",
        "session_id": "s1",
        "event": "authoring_cancel",
        "ok": True,
    }
    await client.close()


async def test_confirmed_event_handler_can_await_reliable_event_before_ack() -> None:
    socket = _FakeWs()
    client: DataAgentWsClient

    async def connector(_url: str) -> _FakeWs:
        return socket

    async def handle_event(payload: dict[str, Any]) -> None:
        result = await client.send_event({
            "type": "authoring_status",
            "session_id": str(payload.get("session_id") or ""),
            "status": "cancelled",
        })
        assert result["success"] is True

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
        event_handler=handle_event,
    )
    assert await client.connect()
    await socket._queue.put(json.dumps({
        "type": "event",
        "event": "authoring_cancel",
        "session_id": "s1",
        "command_id": "command-1",
    }))

    async with asyncio.timeout(1):
        while not any(item.get("type") == "authoring_command_ack" for item in socket.sent):
            await asyncio.sleep(0.01)

    status_index = next(
        index for index, item in enumerate(socket.sent)
        if item.get("type") == "authoring_status"
    )
    ack_index = next(
        index for index, item in enumerate(socket.sent)
        if item.get("type") == "authoring_command_ack"
    )
    assert status_index < ack_index
    assert socket.sent[ack_index]["ok"] is True
    await client.close()


async def test_request_retries_idempotent_completion_after_disconnect() -> None:
    sockets = [_FakeWs(disconnect_first_request=True), _FakeWs()]
    created_sockets: list[_FakeWs] = []

    async def connector(_url: str) -> _FakeWs:
        socket = sockets.pop(0)
        created_sockets.append(socket)
        return socket

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
    )

    result = await client.request(
        "job_complete",
        {"sync_job_id": "sync-001"},
        retry_on_disconnect=True,
    )

    assert result == {"success": True, "sync_job_id": "sync-001"}
    assert [msg["type"] for msg in created_sockets[0].sent] == ["hello", "job_complete"]
    assert [msg["type"] for msg in created_sockets[1].sent] == ["hello", "job_complete"]


async def test_reliable_authoring_event_waits_for_ack_and_reuses_delivery_id() -> None:
    sockets = [_FakeWs(disconnect_first_request=True), _FakeWs()]
    created_sockets: list[_FakeWs] = []

    async def connector(_url: str) -> _FakeWs:
        socket = sockets.pop(0)
        created_sockets.append(socket)
        return socket

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
    )

    result = await client.send_event({
        "type": "authoring_result_candidate",
        "session_id": "s1",
        "result_contract": {"output_mode": "file"},
    })

    assert result["success"] is True
    first = created_sockets[0].sent[1]
    second = created_sockets[1].sent[1]
    assert first["type"] == second["type"] == "authoring_result_candidate"
    assert first["id"] == second["id"]


async def test_authoring_status_is_reliable_and_waits_for_ack() -> None:
    socket = _FakeWs()

    async def connector(_url: str) -> _FakeWs:
        return socket

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
    )

    result = await client.send_event({
        "type": "authoring_status",
        "session_id": "s1",
        "instruction_revision": 2,
        "status": "exploring",
    })

    assert result["success"] is True
    status_message = socket.sent[1]
    assert status_message["type"] == "authoring_status"
    assert status_message["id"]


async def test_authoring_handoff_request_is_reliable_and_waits_for_ack() -> None:
    socket = _FakeWs()

    async def connector(_url: str) -> _FakeWs:
        return socket

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
    )

    result = await client.send_event({
        "type": "authoring_handoff_requested",
        "session_id": "s1",
        "instruction_revision": 2,
        "challenge_type": "SLIDER_CAPTCHA",
    })

    assert result["success"] is True
    request = socket.sent[1]
    assert request["type"] == "authoring_handoff_requested"
    assert request["id"]


async def test_reliable_authoring_event_retries_after_ack_timeout(monkeypatch) -> None:
    sockets = [_TimeoutWs(), _FakeWs()]
    created_sockets: list[_FakeWs] = []

    async def connector(_url: str) -> _FakeWs:
        socket = sockets.pop(0)
        created_sockets.append(socket)
        return socket

    monkeypatch.setattr(data_agent_ws, "_REQUEST_TIMEOUT", 0.01)
    monkeypatch.setattr(data_agent_ws, "_RETRY_BACKOFF_SECONDS", (0.0,))
    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
    )

    result = await client.send_event({
        "type": "authoring_result_candidate",
        "session_id": "s1",
        "result_contract": {"output_mode": "file"},
    })

    assert result["success"] is True
    assert len(created_sockets) == 2
    assert created_sockets[0].sent[1]["id"] == created_sockets[1].sent[1]["id"]


async def test_reliable_authoring_event_retries_initial_connect_failures(
    monkeypatch,
) -> None:
    socket = _FakeWs()
    attempts = 0

    async def connector(_url: str) -> _FakeWs:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("temporary connect failure")
        return socket

    monkeypatch.setattr(data_agent_ws, "_RETRY_BACKOFF_SECONDS", (0.0, 0.0))
    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
    )

    result = await client.send_event({
        "type": "authoring_result_candidate",
        "session_id": "s1",
        "instruction_revision": 3,
        "result_contract": {"output_mode": "file"},
    })

    assert result["success"] is True
    assert attempts == 3
    assert [item["type"] for item in socket.sent] == [
        "hello", "authoring_result_candidate",
    ]
    assert socket.sent[1]["id"]
    await client.close()


async def test_connect_hello_includes_current_authoring_inventory() -> None:
    socket = _FakeWs()

    async def connector(_url: str) -> _FakeWs:
        return socket

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
        state_provider=lambda: {
            "active_authoring_sessions": [
                {"session_id": "s1", "instruction_revision": 6},
            ],
        },
    )

    assert await client.connect() is True
    assert socket.sent[0]["active_authoring_sessions"] == [
        {"session_id": "s1", "instruction_revision": 6},
    ]
    await client.close()


async def test_tally_client_marks_terminal_updates_as_disconnect_retryable() -> None:
    class FakeWsClient:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any], bool]] = []

        async def request(
            self,
            msg_type: str,
            payload: dict[str, Any],
            *,
            retry_on_disconnect: bool = False,
        ) -> dict[str, Any]:
            self.calls.append((msg_type, payload, retry_on_disconnect))
            return {"success": True}

        async def send_event(self, payload: dict[str, Any]) -> dict[str, Any]:
            return {"success": True}

    fake_ws = FakeWsClient()
    client = BrowserAgentTallyClient(
        config=BrowserAgentConfig(
            agent_id="agent-1",
            company_id="company-1",
            data_agent_ws_url="ws://data-agent/browser-agent",
            poll_interval_seconds=1,
            max_concurrency=1,
            heartbeat_interval_seconds=30,
        ),
        ws_client=fake_ws,
    )

    await client.mark_browser_job_success({"sync_job_id": "sync-success"})
    await client.mark_browser_job_failed({"sync_job_id": "sync-fail"})

    assert fake_ws.calls == [
        ("job_complete", {"sync_job_id": "sync-success"}, True),
        ("job_fail", {"sync_job_id": "sync-fail"}, True),
    ]
