from __future__ import annotations

import asyncio
import json

from finance_browser_agent.data_agent_ws import DataAgentWsClient
from finance_browser_agent.tally_client import BrowserAgentConfig, BrowserAgentTallyClient


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.queue = asyncio.Queue()

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
        return json.dumps({"type": "hello_ack", "ok": True})

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()

    async def close(self):
        return None


async def test_ws_hello_advertises_authoring_capabilities() -> None:
    socket = FakeSocket()

    async def connector(_url):
        return socket

    client = DataAgentWsClient(
        ws_url="ws://data-agent/browser-agent",
        agent_id="agent-1",
        max_concurrency=1,
        token_provider=lambda: "token",
        connector=connector,
        capabilities={
            "browser_template_authoring": True,
            "browser_template_authoring_runtime": "claude",
        },
    )

    assert await client.connect() is True
    assert socket.sent[0]["capabilities"] == {
        "browser_template_authoring": True,
        "browser_template_authoring_runtime": "claude",
    }
    await client.close()


async def test_tally_heartbeat_includes_authoring_capability(monkeypatch) -> None:
    calls = []

    class FakeWsClient:
        def set_event_handler(self, handler):
            self.handler = handler

        async def request(self, msg_type, payload, **_kwargs):
            calls.append((msg_type, payload))
            return {"success": True}

        async def send_event(self, _payload):
            return {"success": True}

    monkeypatch.setenv("BROWSER_TEMPLATE_AUTHORING_ENABLED", "1")
    monkeypatch.setenv("BROWSER_TEMPLATE_AUTHORING_RUNTIME", "claude")
    client = BrowserAgentTallyClient(
        config=BrowserAgentConfig(
            agent_id="agent-1",
            company_id="company-1",
            data_agent_ws_url="ws://data-agent/browser-agent",
            poll_interval_seconds=1,
            max_concurrency=1,
            heartbeat_interval_seconds=30,
        ),
        ws_client=FakeWsClient(),
    )

    await client.heartbeat()

    capabilities = calls[0][1]["capabilities"]
    assert capabilities["browser_template_authoring"] is True
    assert capabilities["browser_template_authoring_runtime"] == "claude"
