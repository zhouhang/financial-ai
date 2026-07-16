from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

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
from services import browser_authoring_gateway as gateway


def test_authoring_stream_rejects_invalid_token() -> None:
    gateway.reset_for_tests()
    with TestClient(server.app).websocket_connect(
        "/browser-template-authoring/sessions/s1/stream?t=bad"
    ) as ws:
        assert ws.receive_json()["type"] == "error"


def test_authoring_stream_accepts_bound_token() -> None:
    gateway.reset_for_tests()
    token = gateway.create_stream_token(session_id="s1", user_id="u1")
    with TestClient(server.app).websocket_connect(
        f"/browser-template-authoring/sessions/s1/stream?t={token}"
    ) as ws:
        ready = ws.receive_json()
        assert ready["type"] == "controller_ready"
        assert ready["session_id"] == "s1"

