from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import httpx
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

for _mod in (
    "langgraph.checkpoint.postgres",
    "langgraph.checkpoint.postgres.aio",
    "psycopg",
    "psycopg.conninfo",
    "psycopg.sql",
):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()

import server
from services import browser_model_proxy as proxy


def test_authoring_model_token_is_bound_to_session_and_agent() -> None:
    token = proxy.create_model_token(session_id="s1", agent_id="a1", ttl_seconds=300)
    claims = proxy.verify_model_token(token)
    assert claims["role"] == "browser_template_model"
    assert claims["authoring_session_id"] == "s1"
    assert claims["browser_agent_id"] == "a1"


def test_proxy_rejects_normal_system_token() -> None:
    response = TestClient(server.app).post(
        "/browser-template-model/v1/messages",
        headers={"Authorization": "Bearer not-an-authoring-token"},
        json={"model": "deepseek-v4-pro", "messages": []},
    )
    assert response.status_code == 401


def test_proxy_forwards_anthropic_request_and_streams_response(monkeypatch) -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-request-id": "req-1"},
            content=b"event: message_start\ndata: {}\n\n",
        )

    transport = httpx.MockTransport(handler)
    monkeypatch.setenv("BROWSER_TEMPLATE_DEEPSEEK_API_KEY", "deepseek-secret")
    monkeypatch.setenv("BROWSER_TEMPLATE_DEEPSEEK_BASE_URL", "https://deepseek.test/anthropic")
    monkeypatch.setattr(
        proxy,
        "_new_upstream_client",
        lambda: httpx.AsyncClient(transport=transport),
    )
    token = proxy.create_model_token(session_id="s1", agent_id="a1")
    response = TestClient(server.app).post(
        "/browser-template-model/v1/messages",
        headers={"x-api-key": token, "anthropic-version": "2023-06-01"},
        json={"model": "deepseek-v4-pro", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 200
    assert response.content == b"event: message_start\ndata: {}\n\n"
    assert captured["url"] == "https://deepseek.test/anthropic/v1/messages"
    assert captured["headers"]["x-api-key"] == "deepseek-secret"
    assert captured["body"]["messages"][0]["content"] == "hi"


def test_proxy_supports_sdk_health_probe_and_count_tokens(monkeypatch) -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"input_tokens": 7})

    monkeypatch.setenv("BROWSER_TEMPLATE_DEEPSEEK_API_KEY", "deepseek-secret")
    monkeypatch.setattr(
        proxy,
        "_new_upstream_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    token = proxy.create_model_token(session_id="s1", agent_id="a1")
    client = TestClient(server.app)
    health = client.head("/browser-template-model")
    counted = client.post(
        "/browser-template-model/v1/messages/count_tokens",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "model": "deepseek-v4-pro",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert health.status_code == 200
    assert counted.status_code == 200
    assert counted.json() == {"input_tokens": 7}
    assert captured["url"] == "https://api.deepseek.com/anthropic/v1/messages/count_tokens"


def test_proxy_propagates_rate_limit_and_rejects_unlisted_model(monkeypatch) -> None:
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(429, headers={"retry-after": "3"}, json={"error": "slow"})
    )
    monkeypatch.setenv("BROWSER_TEMPLATE_DEEPSEEK_API_KEY", "deepseek-secret")
    monkeypatch.setenv("BROWSER_TEMPLATE_ALLOWED_MODELS", "deepseek-v4-pro")
    monkeypatch.setattr(
        proxy,
        "_new_upstream_client",
        lambda: httpx.AsyncClient(transport=transport),
    )
    token = proxy.create_model_token(session_id="s1", agent_id="a1")
    client = TestClient(server.app)
    limited = client.post(
        "/browser-template-model/v1/messages",
        headers={"Authorization": f"Bearer {token}"},
        json={"model": "deepseek-v4-pro", "messages": []},
    )
    rejected = client.post(
        "/browser-template-model/v1/messages",
        headers={"Authorization": f"Bearer {token}"},
        json={"model": "other-model", "messages": []},
    )
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "3"
    assert rejected.status_code == 400
