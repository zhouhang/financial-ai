# Browser Template Authoring Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the first working vertical slice in which a platform administrator starts a natural-language browser-template authoring session, a local browser-agent runs Claude Agent SDK + DeepSeek through a central proxy, and the web workbench shows the live browser plus streamed Agent/tool activity on a controlled test page.

**Architecture:** finance-mcp persists authoring sessions and events; data-agent authenticates administrators, routes WebSocket traffic, and proxies the Anthropic-compatible model API; browser-agent owns the local Claude Agent runtime, Chrome session, page observation, and constrained browser actions. This phase deliberately stops before human-operation learning, Playbook compilation, multi-account verification, publishing, upgrade, and rollback.

**Tech Stack:** Python 3.12, FastAPI, PostgreSQL/psycopg2, MCP, WebSockets, Playwright sync API, Claude Agent SDK Python `0.2.115`, DeepSeek Anthropic-compatible API, React 19, TypeScript, Vitest.

---

## Scope Boundary

This plan implements Phase 1 from the approved design:

- persisted authoring session and event summaries;
- platform-admin-only create/get/cancel APIs;
- short-lived model-proxy tokens and a streaming Anthropic-compatible proxy;
- data-agent ↔ browser-agent authoring event routing;
- local browser-agent authoring runtime with `observe_page`, `navigate`, `click`, `fill`, and `wait_for`;
- full DOM + screenshot observations;
- live browser frame streaming to a full-screen workbench;
- natural-language conversation and streamed Agent/tool status;
- a deterministic fake runtime for CI and one controlled HTML fixture flow.

The following are explicitly deferred to later plans:

- administrator takeover and manual-operation learning;
- login credential parameterization and captcha exclusion compiler rules;
- successful-path Playbook compilation;
- result-contract confirmation;
- replay, multi-profile sampling, publishing, health detection, regeneration, upgrade, and rollback.

## File Structure

### finance-mcp

- Create `finance-mcp/auth/migrations/057_browser_template_authoring_foundation.sql`: authoring session and event tables.
- Create `finance-mcp/browser_playbook/authoring_models.py`: statuses, normalization, and safe response shapes.
- Create `finance-mcp/browser_playbook/authoring_repository.py`: transaction-focused persistence.
- Create `finance-mcp/tools/browser_authoring.py`: MCP tool declarations and handlers.
- Modify `finance-mcp/unified_mcp_server.py`: register and route browser-authoring tools.
- Create focused tests under `finance-mcp/tests/`.

### data-agent

- Create `finance-agents/data-agent/services/browser_authoring_gateway.py`: agent/controller registry and authoring event routing.
- Create `finance-agents/data-agent/services/browser_model_proxy.py`: short-token mint/verify and streaming proxy.
- Create `finance-agents/data-agent/graphs/browser_authoring/__init__.py`.
- Create `finance-agents/data-agent/graphs/browser_authoring/api.py`: platform-admin REST and workbench WebSocket endpoints.
- Modify `finance-agents/data-agent/server.py`: register router and authoring WS routing.
- Modify `finance-agents/data-agent/tools/mcp_client.py`: finance-mcp wrappers.
- Create focused gateway, API, and proxy tests.

### browser-agent

- Create `finance-agents/browser-agent/finance_browser_agent/authoring/__init__.py`.
- Create `finance-agents/browser-agent/finance_browser_agent/authoring/models.py`: command/event models.
- Create `finance-agents/browser-agent/finance_browser_agent/authoring/browser_session.py`: long-lived Chrome/Playwright authoring session.
- Create `finance-agents/browser-agent/finance_browser_agent/authoring/tools.py`: observation and constrained action implementations.
- Create `finance-agents/browser-agent/finance_browser_agent/authoring/runtime.py`: Claude SDK adapter plus fake runtime.
- Create `finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py`: session lifecycle and event emission.
- Create `finance-agents/browser-agent/finance_browser_agent/event_router.py`: compose handoff and authoring event handlers.
- Modify `finance-agents/browser-agent/finance_browser_agent/tally_client.py`, `service.py`, `.env.example`, and `requirements.txt`.
- Create focused browser-agent tests; use `git add -f` because the repository ignore rule `*TEST*` may hide newly named test files on case-insensitive filesystems.

### finance-web

- Create `finance-web/src/components/browserAuthoring/types.ts`.
- Create `finance-web/src/components/browserAuthoring/api.ts`.
- Create `finance-web/src/components/browserAuthoring/useBrowserAuthoringSession.ts`.
- Create `finance-web/src/components/browserAuthoring/BrowserAuthoringViewport.tsx`.
- Create `finance-web/src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace.tsx`.
- Modify `finance-web/src/components/BrowserPlaybookPanel.tsx` and `DataConnectionsPanel.tsx` for the platform-admin entry point.
- Create focused component tests.

---

### Task 1: Persist Authoring Sessions and Event Summaries in finance-mcp

**Files:**
- Create: `finance-mcp/auth/migrations/057_browser_template_authoring_foundation.sql`
- Create: `finance-mcp/browser_playbook/authoring_models.py`
- Create: `finance-mcp/browser_playbook/authoring_repository.py`
- Test: `finance-mcp/tests/test_browser_authoring_migration_sql.py`
- Test: `finance-mcp/tests/test_browser_authoring_models.py`
- Test: `finance-mcp/tests/test_browser_authoring_repository.py`

- [ ] **Step 1: Write the migration contract test**

```python
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "auth" / "migrations" / "057_browser_template_authoring_foundation.sql"


def test_migration_defines_authoring_sessions_and_events() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS public.browser_template_authoring_sessions" in sql
    assert "mode IN ('create', 'regenerate')" in sql
    assert "status IN (" in sql
    assert "provider_session_id" in sql
    assert "browser_profile_reference" in sql
    assert "CREATE TABLE IF NOT EXISTS public.browser_template_authoring_events" in sql
    assert "UNIQUE (session_id, sequence_no)" in sql


def test_migration_does_not_store_plaintext_secrets() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    session_table = sql.split(
        "create table if not exists public.browser_template_authoring_sessions", 1
    )[1].split(");", 1)[0]
    assert "password" not in session_table
    assert "cookie" not in session_table
    assert "api_key" not in session_table
```

- [ ] **Step 2: Run the migration test and verify it fails**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest finance-mcp/tests/test_browser_authoring_migration_sql.py -v
```

Expected: FAIL because migration `057_browser_template_authoring_foundation.sql` does not exist.

- [ ] **Step 3: Create the migration**

```sql
CREATE TABLE IF NOT EXISTS public.browser_template_authoring_sessions (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    mode character varying(20) NOT NULL DEFAULT 'create'
        CHECK (mode IN ('create', 'regenerate')),
    template_key character varying(128),
    base_template_version integer CHECK (base_template_version IS NULL OR base_template_version > 0),
    status character varying(32) NOT NULL DEFAULT 'clarifying'
        CHECK (status IN (
            'clarifying', 'connecting_agent', 'exploring', 'waiting_agent',
            'paused', 'failed', 'cancelled'
        )),
    natural_language_goal text NOT NULL,
    extracted_business_spec jsonb NOT NULL DEFAULT '{}'::jsonb,
    browser_agent_id character varying(255),
    browser_profile_reference character varying(512),
    provider_session_id character varying(255),
    control_actor character varying(20) NOT NULL DEFAULT 'agent'
        CHECK (control_actor IN ('agent', 'none')),
    current_error text NOT NULL DEFAULT ''::text,
    created_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at timestamptz NOT NULL DEFAULT (CURRENT_TIMESTAMP + interval '24 hours')
);

CREATE INDEX IF NOT EXISTS idx_browser_authoring_sessions_status
    ON public.browser_template_authoring_sessions (status, updated_at DESC);

CREATE TABLE IF NOT EXISTS public.browser_template_authoring_events (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    session_id uuid NOT NULL
        REFERENCES public.browser_template_authoring_sessions(id) ON DELETE CASCADE,
    sequence_no integer NOT NULL CHECK (sequence_no > 0),
    event_type character varying(64) NOT NULL,
    actor character varying(20) NOT NULL DEFAULT 'system'
        CHECK (actor IN ('admin', 'agent', 'browser_agent', 'system')),
    event_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_id, sequence_no)
);

CREATE INDEX IF NOT EXISTS idx_browser_authoring_events_session
    ON public.browser_template_authoring_events (session_id, sequence_no);

DROP TRIGGER IF EXISTS update_browser_template_authoring_sessions_updated_at
    ON public.browser_template_authoring_sessions;
CREATE TRIGGER update_browser_template_authoring_sessions_updated_at
    BEFORE UPDATE ON public.browser_template_authoring_sessions
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();
```

- [ ] **Step 4: Write model and repository tests**

```python
from browser_playbook.authoring_models import normalize_create_command, safe_session


def test_create_command_requires_goal() -> None:
    try:
        normalize_create_command({"natural_language_goal": "  "})
    except ValueError as exc:
        assert str(exc) == "自然语言目标不能为空"
    else:
        raise AssertionError("expected ValueError")


def test_safe_session_never_returns_secret_fields() -> None:
    result = safe_session({
        "id": "s1",
        "natural_language_goal": "采集订单",
        "password": "secret",
        "cookie": "session=secret",
    })
    assert result["id"] == "s1"
    assert "password" not in result
    assert "cookie" not in result
```

```python
from browser_playbook import authoring_repository as repository


class FakeCursor:
    def __init__(self) -> None:
        self.sequence = 0
        self.last_result = None

    def execute(self, sql, _params=()) -> None:
        if "COALESCE(MAX(sequence_no)" in sql:
            self.sequence += 1
            self.last_result = {"sequence_no": self.sequence}

    def fetchone(self):
        return self.last_result

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeConnection:
    def __init__(self) -> None:
        self.cursor_value = FakeCursor()

    def cursor(self, **_kwargs):
        return self.cursor_value

    def commit(self) -> None:
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_append_event_allocates_next_sequence(monkeypatch) -> None:
    connection = FakeConnection()
    monkeypatch.setattr(repository.auth_db, "get_conn", lambda: connection)
    first = repository.append_event(
        session_id="11111111-1111-1111-1111-111111111111",
        event_type="assistant_delta",
        actor="agent",
        summary={"text": "正在观察页面"},
    )
    second = repository.append_event(
        session_id="11111111-1111-1111-1111-111111111111",
        event_type="tool_started",
        actor="browser_agent",
        summary={"tool": "observe_page"},
    )
    assert second["sequence_no"] == first["sequence_no"] + 1
```

- [ ] **Step 5: Implement models and repository**

```python
# finance-mcp/browser_playbook/authoring_models.py
from __future__ import annotations

from typing import Any


ALLOWED_STATUSES = {
    "clarifying", "connecting_agent", "exploring", "waiting_agent",
    "paused", "failed", "cancelled",
}


def normalize_create_command(value: dict[str, Any]) -> dict[str, Any]:
    goal = str(value.get("natural_language_goal") or "").strip()
    if not goal:
        raise ValueError("自然语言目标不能为空")
    mode = str(value.get("mode") or "create").strip().lower()
    if mode not in {"create", "regenerate"}:
        raise ValueError("mode 必须是 create 或 regenerate")
    return {
        "mode": mode,
        "template_key": str(value.get("template_key") or "").strip() or None,
        "base_template_version": value.get("base_template_version") or None,
        "natural_language_goal": goal,
        "browser_profile_reference": str(value.get("browser_profile_reference") or "").strip() or None,
        "created_by": str(value.get("created_by") or "").strip() or None,
    }


def safe_session(row: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "id", "mode", "template_key", "base_template_version", "status",
        "natural_language_goal", "extracted_business_spec", "browser_agent_id",
        "browser_profile_reference", "provider_session_id", "control_actor",
        "current_error", "created_by", "created_at", "updated_at", "expires_at",
    }
    return {key: row.get(key) for key in allowed if key in row}
```

Implement `create_session`, `get_session`, `update_session`, `append_event`, and `list_events` in `authoring_repository.py` using one `auth_db.get_conn()` transaction per mutation. `append_event` must lock the session row and compute `COALESCE(MAX(sequence_no), 0) + 1` inside the transaction.

- [ ] **Step 6: Run focused tests**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest \
  finance-mcp/tests/test_browser_authoring_migration_sql.py \
  finance-mcp/tests/test_browser_authoring_models.py \
  finance-mcp/tests/test_browser_authoring_repository.py -v
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add finance-mcp/auth/migrations/057_browser_template_authoring_foundation.sql \
  finance-mcp/browser_playbook/authoring_models.py \
  finance-mcp/browser_playbook/authoring_repository.py \
  finance-mcp/tests/test_browser_authoring_migration_sql.py \
  finance-mcp/tests/test_browser_authoring_models.py \
  finance-mcp/tests/test_browser_authoring_repository.py
git commit -m "feat(finance-mcp): persist browser authoring sessions"
```

### Task 2: Expose finance-mcp Authoring Tools

**Files:**
- Create: `finance-mcp/tools/browser_authoring.py`
- Modify: `finance-mcp/unified_mcp_server.py`
- Test: `finance-mcp/tests/test_browser_authoring_tools.py`

- [ ] **Step 1: Write failing tool tests**

```python
from __future__ import annotations

import pytest

from tools import browser_authoring


def _super_admin_token(monkeypatch) -> str:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "admin-1", "role": "super_admin", "company_id": None},
    )
    return "token"


@pytest.mark.asyncio
async def test_create_session_requires_super_admin(monkeypatch) -> None:
    monkeypatch.setattr(
        browser_authoring,
        "get_user_from_token",
        lambda _token: {"user_id": "u1", "role": "admin"},
    )
    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_create",
        {"auth_token": "token", "natural_language_goal": "采集订单"},
    )
    assert result == {"success": False, "error": "仅平台管理员可以制作系统模板"}


@pytest.mark.asyncio
async def test_create_session_returns_safe_session(monkeypatch) -> None:
    token = _super_admin_token(monkeypatch)
    monkeypatch.setattr(
        browser_authoring.repository,
        "create_session",
        lambda command: {"id": "s1", "status": "clarifying", **command},
    )
    result = await browser_authoring.handle_tool_call(
        "browser_template_authoring_session_create",
        {"auth_token": token, "natural_language_goal": "采集订单"},
    )
    assert result["success"] is True
    assert result["session"]["id"] == "s1"
```

- [ ] **Step 2: Run and verify missing-module failure**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest finance-mcp/tests/test_browser_authoring_tools.py -v
```

Expected: FAIL because `tools.browser_authoring` does not exist.

- [ ] **Step 3: Implement the tool module**

Create tools with these exact names:

```python
AUTHORING_TOOL_NAMES = {
    "browser_template_authoring_session_create",
    "browser_template_authoring_session_get",
    "browser_template_authoring_session_update",
    "browser_template_authoring_event_append",
    "browser_template_authoring_session_cancel",
}
```

Use a shared guard:

```python
def _require_super_admin(auth_token: str) -> dict[str, Any]:
    user = get_user_from_token(str(auth_token or ""))
    if not user or str(user.get("role") or "").lower() != "super_admin":
        raise PermissionError("仅平台管理员可以制作系统模板")
    return user
```

Add a second guard for browser-agent callbacks:

```python
def _require_authoring_actor(auth_token: str) -> dict[str, Any]:
    user = get_user_from_token(str(auth_token or ""))
    role = str((user or {}).get("role") or "").lower()
    if role not in {"super_admin", "system"}:
        raise PermissionError("无权更新模板制作会话")
    return user or {}
```

Create/get/cancel require `super_admin`. `session_update` and `event_append` accept `super_admin` or a verified `system` browser-agent token. `session_update` must accept only `status`, `browser_agent_id`, `provider_session_id`, `control_actor`, `current_error`, and `extracted_business_spec`. `event_append` must reject summaries containing keys matching `password`, `cookie`, `token`, `authorization`, or `api_key` recursively.

- [ ] **Step 4: Register tools in the unified MCP server**

Add imports, append `create_browser_authoring_tools()` to `list_tools()`, define `_BROWSER_AUTHORING_TOOL_NAMES`, and route those names to `handle_browser_authoring_tool_call()` before the final unknown-tool branch.

- [ ] **Step 5: Run tests and server tool listing smoke**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest finance-mcp/tests/test_browser_authoring_tools.py -v
PYTHONPATH=finance-mcp python -c "from tools.browser_authoring import create_tools; print([t.name for t in create_tools()])"
```

Expected: tests PASS and the five tool names print once each.

- [ ] **Step 6: Commit**

```bash
git add finance-mcp/tools/browser_authoring.py \
  finance-mcp/unified_mcp_server.py \
  finance-mcp/tests/test_browser_authoring_tools.py
git commit -m "feat(finance-mcp): expose browser authoring tools"
```

### Task 3: Add data-agent Authoring REST API and Session Creation

**Files:**
- Create: `finance-agents/data-agent/graphs/browser_authoring/__init__.py`
- Create: `finance-agents/data-agent/graphs/browser_authoring/api.py`
- Modify: `finance-agents/data-agent/tools/mcp_client.py`
- Modify: `finance-agents/data-agent/server.py`
- Test: `finance-agents/data-agent/tests/test_browser_authoring_api.py`

- [ ] **Step 1: Write failing API tests**

```python
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
from fastapi.testclient import TestClient

import server
from graphs.browser_authoring import api


def _token(role: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": "u1", "role": role, "iat": now, "exp": now + timedelta(hours=1)},
        api.JWT_SECRET,
        algorithm=api.JWT_ALGORITHM,
    )


def test_create_session_rejects_company_admin() -> None:
    client = TestClient(server.app)
    response = client.post(
        "/browser-template-authoring/sessions",
        headers={"Authorization": f"Bearer {_token('admin')}"},
        json={"natural_language_goal": "采集订单"},
    )
    assert response.status_code == 403


def test_create_session_returns_stream_token(monkeypatch) -> None:
    async def fake_create(*_args, **_kwargs):
        return {"success": True, "session": {"id": "s1", "status": "clarifying"}}

    async def fake_start_session(**_kwargs):
        return None

    monkeypatch.setattr(api, "browser_authoring_session_create", fake_create)
    monkeypatch.setattr(api.gateway, "select_authoring_agent", lambda: "browser-agent-1")
    monkeypatch.setattr(api.gateway, "start_session", fake_start_session)
    client = TestClient(server.app)
    response = client.post(
        "/browser-template-authoring/sessions",
        headers={"Authorization": f"Bearer {_token('super_admin')}"},
        json={"natural_language_goal": "采集订单"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["session"]["id"] == "s1"
    assert body["stream_token"]
```

- [ ] **Step 2: Run and verify route failure**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_authoring_api.py -v
```

Expected: FAIL because the router and MCP wrappers do not exist.

- [ ] **Step 3: Add MCP client wrappers**

Add exact async wrappers:

```python
async def browser_authoring_session_create(auth_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_session_create",
        {"auth_token": auth_token, **payload},
    )


async def browser_authoring_session_get(auth_token: str, session_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_session_get",
        {"auth_token": auth_token, "session_id": session_id},
    )


async def browser_authoring_session_update(auth_token: str, session_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_session_update",
        {"auth_token": auth_token, "session_id": session_id, "patch": patch},
    )


async def browser_authoring_event_append(
    auth_token: str,
    session_id: str,
    event_type: str,
    actor: str,
    summary: dict[str, Any],
) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_event_append",
        {
            "auth_token": auth_token,
            "session_id": session_id,
            "event_type": event_type,
            "actor": actor,
            "summary": summary,
        },
    )


async def browser_authoring_session_cancel(auth_token: str, session_id: str) -> dict[str, Any]:
    return await call_mcp_tool(
        "browser_template_authoring_session_cancel",
        {"auth_token": auth_token, "session_id": session_id},
    )
```

- [ ] **Step 4: Implement the platform-admin router**

Use Pydantic request models:

```python
class CreateAuthoringSessionBody(BaseModel):
    natural_language_goal: str = Field(min_length=1, max_length=12000)
    mode: Literal["create", "regenerate"] = "create"
    template_key: str = ""
    base_template_version: int | None = None
    browser_profile_reference: str = ""
```

Implement:

```text
POST /browser-template-authoring/sessions
GET  /browser-template-authoring/sessions/{session_id}
POST /browser-template-authoring/sessions/{session_id}/messages
POST /browser-template-authoring/sessions/{session_id}/cancel
```

All endpoints require `role == super_admin`. Session creation selects an online authoring-capable agent, persists the selected `browser_agent_id`, mints a workbench stream token, and sends `authoring_start` through the gateway. Return HTTP 409 when no compatible browser-agent is online. The message endpoint appends an `admin_message` event and forwards `authoring_user_message`; cancel appends `cancelled`, updates the session, and forwards `authoring_cancel`.

- [ ] **Step 5: Register the router in server.py**

```python
from graphs.browser_authoring.api import router as browser_authoring_router

app.include_router(browser_authoring_router)
```

- [ ] **Step 6: Run API tests**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_authoring_api.py -v
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add finance-agents/data-agent/graphs/browser_authoring \
  finance-agents/data-agent/tools/mcp_client.py \
  finance-agents/data-agent/server.py \
  finance-agents/data-agent/tests/test_browser_authoring_api.py
git commit -m "feat(data-agent): create browser authoring sessions"
```

### Task 4: Build the data-agent Authoring WebSocket Gateway

**Files:**
- Create: `finance-agents/data-agent/services/browser_authoring_gateway.py`
- Modify: `finance-agents/data-agent/server.py`
- Test: `finance-agents/data-agent/tests/test_browser_authoring_gateway.py`
- Test: `finance-agents/data-agent/tests/test_browser_authoring_ws_endpoint.py`

- [ ] **Step 1: Write gateway tests**

```python
from services import browser_authoring_gateway as gateway


async def test_start_session_sends_command_to_bound_agent() -> None:
    sent = []

    async def send(payload):
        sent.append(payload)

    await gateway.register_agent(
        agent_id="a1",
        capabilities={"browser_template_authoring": True},
        send_event=send,
    )
    await gateway.start_session(
        session_id="s1",
        agent_id="a1",
        command={"natural_language_goal": "采集订单"},
    )
    assert sent[0]["event"] == "authoring_start"
    assert sent[0]["session_id"] == "s1"


async def test_agent_frame_is_forwarded_only_to_bound_controller() -> None:
    received = []

    async def send(payload):
        received.append(payload)

    await gateway.open_controller(
        session_id="s1",
        controller_id="c1",
        send_json=send,
    )
    handled = await gateway.route_agent_message(
        agent_id="a1",
        token="system-token",
        msg={"type": "authoring_frame", "session_id": "s1", "frame_id": 2, "data": "abc"},
    )
    assert handled is True
    assert received == [{"type": "frame", "session_id": "s1", "frame_id": 2, "data": "abc"}]
```

- [ ] **Step 2: Run and verify missing-module failure**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_authoring_gateway.py -v
```

Expected: FAIL because the gateway does not exist.

- [ ] **Step 3: Implement registries and routing**

Define focused records:

```python
@dataclass
class AuthoringAgentPeer:
    agent_id: str
    capabilities: dict[str, Any]
    send_event: SendJson


@dataclass
class AuthoringController:
    session_id: str
    controller_id: str
    send_json: SendJson
```

Keep in-memory maps for agents, session-to-agent bindings, controllers, and latest frames. Implement:

```text
register_agent
unregister_agent
select_authoring_agent
start_session
cancel_session
open_controller
close_controller
route_controller_message
route_agent_message
```

Accepted controller messages in Phase 1 are `pause`, `resume`, and `cancel`; natural-language messages use the authenticated REST endpoint so they are persisted before forwarding. Accepted agent messages are `authoring_status`, `authoring_assistant_delta`, `authoring_tool_started`, `authoring_tool_completed`, `authoring_frame`, and `authoring_error`.

- [ ] **Step 4: Extend the existing browser-agent endpoint**

On browser-agent hello, pass the advertised capabilities to both handoff and authoring gateways. In the receive loop, route authoring messages with the connection token before domain messages:

```python
if await browser_authoring_gateway.route_agent_message(
    agent_id=conn.agent_id,
    token=conn.token,
    msg=msg,
):
    continue
if await browser_handoff_gateway.route_agent_message(agent_id=conn.agent_id, token=conn.token, msg=msg):
    continue
```

Add:

```text
WS /browser-template-authoring/sessions/{session_id}/stream?t={stream_token}
```

The endpoint verifies the short stream token, opens one controller, sends the latest frame when available, and forwards controller control messages. `route_agent_message` persists status, assistant, tool, provider-session, and error summaries through finance-mcp using the verified browser-agent system token; it never persists frame payloads or full DOM/screenshots.

- [ ] **Step 5: Add endpoint tests**

Test invalid tokens, duplicate controllers, user-message forwarding, last-frame replay after reconnect, and controller close cleanup.

- [ ] **Step 6: Run gateway and existing WebSocket tests**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_authoring_gateway.py \
  finance-agents/data-agent/tests/test_browser_authoring_ws_endpoint.py \
  finance-agents/data-agent/tests/test_browser_agent_ws_endpoint.py \
  finance-agents/data-agent/tests/test_handoff_ws_endpoint.py -v
```

Expected: PASS with no regression to `/browser-agent` or `/handoff/ws`.

- [ ] **Step 7: Commit**

```bash
git add finance-agents/data-agent/services/browser_authoring_gateway.py \
  finance-agents/data-agent/server.py \
  finance-agents/data-agent/tests/test_browser_authoring_gateway.py \
  finance-agents/data-agent/tests/test_browser_authoring_ws_endpoint.py
git commit -m "feat(data-agent): route browser authoring streams"
```

### Task 5: Add the Short-Lived DeepSeek Model Proxy

**Files:**
- Create: `finance-agents/data-agent/services/browser_model_proxy.py`
- Modify: `finance-agents/data-agent/graphs/browser_authoring/api.py`
- Modify: `finance-agents/data-agent/server.py`
- Test: `finance-agents/data-agent/tests/test_browser_model_proxy.py`

- [ ] **Step 1: Write token and proxy tests**

```python
from fastapi.testclient import TestClient

import server
from services import browser_model_proxy as proxy


def test_authoring_model_token_is_bound_to_session_and_agent() -> None:
    token = proxy.create_model_token(session_id="s1", agent_id="a1", ttl_seconds=300)
    claims = proxy.verify_model_token(token)
    assert claims["role"] == "browser_template_model"
    assert claims["authoring_session_id"] == "s1"
    assert claims["browser_agent_id"] == "a1"


def test_proxy_rejects_normal_system_token() -> None:
    client = TestClient(server.app)
    response = client.post(
        "/browser-template-model/v1/messages",
        headers={"Authorization": "Bearer not-an-authoring-token"},
        json={"model": "deepseek-v4-pro", "messages": []},
    )
    assert response.status_code == 401
```

- [ ] **Step 2: Run and verify missing-module failure**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_model_proxy.py -v
```

Expected: FAIL because `browser_model_proxy` does not exist.

- [ ] **Step 3: Implement token minting and verification**

```python
def create_model_token(*, session_id: str, agent_id: str, ttl_seconds: int = 1800) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": f"browser-authoring:{session_id}",
        "role": "browser_template_model",
        "authoring_session_id": session_id,
        "browser_agent_id": agent_id,
        "iat": now,
        "exp": now + timedelta(seconds=max(60, ttl_seconds)),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")
```

`verify_model_token` must require the exact role and non-empty session/agent claims.

- [ ] **Step 4: Implement the streaming proxy endpoint**

Expose `/browser-template-model/{path:path}` and allow only `POST v1/messages`. Read the authoring token from `Authorization: Bearer`, `x-api-key`, or `anthropic-api-key`. Define `BrowserModelProxySettings.from_env()` with `BROWSER_TEMPLATE_DEEPSEEK_API_KEY`, `BROWSER_TEMPLATE_DEEPSEEK_BASE_URL` defaulting to `https://api.deepseek.com/anthropic`, and `BROWSER_TEMPLATE_ALLOWED_MODELS` defaulting to `deepseek-v4-pro`. Forward these headers to DeepSeek:

```python
upstream_headers = {
    "content-type": "application/json",
    "x-api-key": proxy_settings.deepseek_api_key,
    "authorization": f"Bearer {proxy_settings.deepseek_api_key}",
    "anthropic-version": request.headers.get("anthropic-version", "2023-06-01"),
}
```

Use `httpx.AsyncClient.stream()` and return `StreamingResponse` without buffering SSE responses. Do not log request bodies. Reject models not in `BROWSER_TEMPLATE_ALLOWED_MODELS`, default `deepseek-v4-pro`.

- [ ] **Step 5: Include proxy details in authoring_start**

The session-create API must mint a model token and send browser-agent:

```json
{
  "model_base_url": "https://tally.example/api/browser-template-model",
  "model_token": "short-lived-jwt",
  "model": "deepseek-v4-pro"
}
```

The model token is sent only to the bound browser-agent and never returned to finance-web.

- [ ] **Step 6: Run proxy tests**

Use `httpx.MockTransport` to assert path, headers, request body pass-through, streaming bytes, upstream 429 propagation, and model allow-list rejection.

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_model_proxy.py \
  finance-agents/data-agent/tests/test_browser_authoring_api.py -v
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add finance-agents/data-agent/services/browser_model_proxy.py \
  finance-agents/data-agent/graphs/browser_authoring/api.py \
  finance-agents/data-agent/server.py \
  finance-agents/data-agent/tests/test_browser_model_proxy.py
git commit -m "feat(data-agent): proxy browser authoring model calls"
```

### Task 6: Add browser-agent Authoring Models, Configuration, and Runtime Adapter

**Files:**
- Create: `finance-agents/browser-agent/finance_browser_agent/authoring/__init__.py`
- Create: `finance-agents/browser-agent/finance_browser_agent/authoring/models.py`
- Create: `finance-agents/browser-agent/finance_browser_agent/authoring/runtime.py`
- Modify: `finance-agents/browser-agent/requirements.txt`
- Modify: `finance-agents/browser-agent/.env.example`
- Test: `finance-agents/browser-agent/tests/test_authoring_runtime.py`

- [ ] **Step 1: Add the pinned Claude Agent SDK dependency**

Append exactly:

```text
claude-agent-sdk==0.2.115
```

Add environment documentation:

```text
BROWSER_TEMPLATE_AUTHORING_ENABLED=0
BROWSER_TEMPLATE_AUTHORING_RUNTIME=claude
BROWSER_TEMPLATE_AUTHORING_MODEL=deepseek-v4-pro
BROWSER_TEMPLATE_AUTHORING_MAX_TURNS=80
BROWSER_TEMPLATE_AUTHORING_TIMEOUT_SECONDS=1800
```

- [ ] **Step 2: Write failing runtime tests**

```python
from finance_browser_agent.authoring.runtime import FakeAuthoringRuntime, RuntimeRequest


async def test_fake_runtime_emits_tool_call_and_done() -> None:
    runtime = FakeAuthoringRuntime([
        {"type": "assistant_delta", "text": "先打开测试页面"},
        {"type": "tool_call", "name": "navigate", "input": {"url": "http://fixture.test"}},
        {"type": "done"},
    ])
    events = [event async for event in runtime.run(RuntimeRequest(
        session_id="s1",
        goal="打开测试页",
        model="deepseek-v4-pro",
        model_base_url="http://proxy",
        model_token="token",
    ))]
    assert [event["type"] for event in events] == ["assistant_delta", "tool_call", "done"]
```

- [ ] **Step 3: Run and verify missing-module failure**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/browser-agent pytest \
  finance-agents/browser-agent/tests/test_authoring_runtime.py -v
```

Expected: FAIL because the authoring package does not exist.

- [ ] **Step 4: Implement request/event models and runtime interface**

```python
@dataclass(frozen=True)
class RuntimeRequest:
    session_id: str
    goal: str
    model: str
    model_base_url: str
    model_token: str
    resume_session_id: str = ""


class AuthoringRuntime(Protocol):
    async def run(self, request: RuntimeRequest) -> AsyncIterator[dict[str, Any]]:
        raise NotImplementedError
```

Implement `FakeAuthoringRuntime` for deterministic tests.

- [ ] **Step 5: Implement ClaudeAuthoringRuntime**

Use `ClaudeSDKClient` with `ClaudeAgentOptions`. Configure only the in-process MCP tools supplied by the coordinator, set `allowed_tools` to the authoring tool names, use the supplied model, and provide an environment containing:

```python
{
    "ANTHROPIC_BASE_URL": request.model_base_url,
    "ANTHROPIC_API_KEY": request.model_token,
    "ANTHROPIC_AUTH_TOKEN": request.model_token,
    "ANTHROPIC_MODEL": request.model,
}
```

Normalize SDK assistant text, tool-use, tool-result, provider session id, done, and error events into plain dictionaries. Do not expose Bash, filesystem, web search, or computer-use tools.

- [ ] **Step 6: Run tests and import smoke**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/browser-agent pytest \
  finance-agents/browser-agent/tests/test_authoring_runtime.py -v
PYTHONPATH=finance-agents/browser-agent python -c "from finance_browser_agent.authoring.runtime import ClaudeAuthoringRuntime; print(ClaudeAuthoringRuntime.__name__)"
```

Expected: PASS and `ClaudeAuthoringRuntime` prints.

- [ ] **Step 7: Commit**

```bash
git add finance-agents/browser-agent/requirements.txt \
  finance-agents/browser-agent/.env.example \
  finance-agents/browser-agent/finance_browser_agent/authoring
git add -f finance-agents/browser-agent/tests/test_authoring_runtime.py
git commit -m "feat(browser-agent): add authoring runtime adapter"
```

### Task 7: Build the Long-Lived Authoring Browser Session and Basic Tools

**Files:**
- Create: `finance-agents/browser-agent/finance_browser_agent/authoring/browser_session.py`
- Create: `finance-agents/browser-agent/finance_browser_agent/authoring/tools.py`
- Test: `finance-agents/browser-agent/tests/test_authoring_browser_session.py`
- Test: `finance-agents/browser-agent/tests/test_authoring_tools.py`
- Test fixture: `finance-agents/browser-agent/tests/fixtures/browser_authoring/index.html`

- [ ] **Step 1: Create the controlled fixture**

The fixture must contain:

```html
<!doctype html>
<html lang="zh-CN">
  <body>
    <nav><button id="orders-menu">订单管理</button></nav>
    <main id="home">首页</main>
    <section id="orders" hidden>
      <label>店铺名称 <input id="shop-name" /></label>
      <button id="search-orders">查询</button>
      <table id="order-table" hidden>
        <thead><tr><th>订单号</th><th>金额</th></tr></thead>
        <tbody><tr><td>O-1001</td><td>88.00</td></tr></tbody>
      </table>
    </section>
    <script>
      document.querySelector('#orders-menu').onclick = () => {
        document.querySelector('#home').hidden = true;
        document.querySelector('#orders').hidden = false;
      };
      document.querySelector('#search-orders').onclick = () => {
        document.querySelector('#order-table').hidden = false;
      };
    </script>
  </body>
</html>
```

- [ ] **Step 2: Write failing session and tool tests**

Test that a fake Playwright page observation returns URL, title, full HTML, visible text, interactive elements, and a base64 screenshot. Test that `navigate`, `click`, `fill`, and `wait_for` delegate to the page and return before/after URL plus success status.

```python
class FakeLocator:
    def evaluate_all(self, _script):
        return [{
            "tag": "button",
            "text": "订单管理",
            "selector": "#orders-menu",
            "role": "button",
        }]


class FakePage:
    url = "https://fixture.test/"

    def title(self):
        return "Browser authoring fixture"

    def content(self):
        return "<html><body><button id='orders-menu'>订单管理</button></body></html>"

    def inner_text(self, _selector):
        return "订单管理"

    def screenshot(self, **_kwargs):
        return b"jpeg-bytes"

    def locator(self, _selector):
        return FakeLocator()


def test_observe_page_returns_full_dom_and_interactive_elements() -> None:
    fake_page = FakePage()
    session = AuthoringBrowserSession.from_page(fake_page)
    result = session.observe_page()
    assert result["url"] == "https://fixture.test/"
    assert "<html" in result["dom"].lower()
    assert result["interactive_elements"][0]["selector"] == "#orders-menu"
    assert result["screenshot_base64"]
```

- [ ] **Step 3: Run and verify missing-module failure**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/browser-agent pytest \
  finance-agents/browser-agent/tests/test_authoring_browser_session.py \
  finance-agents/browser-agent/tests/test_authoring_tools.py -v
```

Expected: FAIL because session and tools do not exist.

- [ ] **Step 4: Implement AuthoringBrowserSession**

Reuse `PlaywrightRunConfig`, `build_user_data_dir`, `launch_chrome`, profile locks, `sync_playwright`, and `connect_over_cdp` from the current runner path. Unlike `run_playbook_with_playwright`, keep Chrome, browser, context, and page open until `close()`.

Required concrete methods are `open`, `from_page`, `observe_page`, `execute_action`, `capture_frame`, and `close`. `from_page` constructs a non-owning test session; `close` closes only resources owned by the session. `capture_frame` returns `{frame_id, mime, width, height, data}` with base64 JPEG data.

`execute_action` must whitelist `navigate`, `click`, `fill`, and `wait_for` in this phase and call the existing `_execute_action` helper with isolated `params`, `extracted`, capture files, and download directory.

- [ ] **Step 5: Implement observation and action tools**

Create an in-process MCP server with strict tools:

```text
observe_page
navigate
click
fill
wait_for
finish_exploration
```

`observe_page` returns full DOM and screenshot. Action tools accept only fields supported by the matching current Playbook action. `finish_exploration` accepts a concise result summary and does not generate a Playbook in this phase.

- [ ] **Step 6: Run focused and existing runner tests**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/browser-agent pytest \
  finance-agents/browser-agent/tests/test_authoring_browser_session.py \
  finance-agents/browser-agent/tests/test_authoring_tools.py \
  finance-agents/browser-agent/tests/test_action_template_rendering.py \
  finance-agents/browser-agent/tests/test_handoff_stability.py -v
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add finance-agents/browser-agent/finance_browser_agent/authoring/browser_session.py \
  finance-agents/browser-agent/finance_browser_agent/authoring/tools.py
git add -f finance-agents/browser-agent/tests/test_authoring_browser_session.py \
  finance-agents/browser-agent/tests/test_authoring_tools.py \
  finance-agents/browser-agent/tests/fixtures/browser_authoring/index.html
git commit -m "feat(browser-agent): add authoring browser tools"
```

### Task 8: Wire the browser-agent Coordinator into the Existing WebSocket Client

**Files:**
- Create: `finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py`
- Create: `finance-agents/browser-agent/finance_browser_agent/event_router.py`
- Modify: `finance-agents/browser-agent/finance_browser_agent/data_agent_ws.py`
- Modify: `finance-agents/browser-agent/finance_browser_agent/tally_client.py`
- Modify: `finance-agents/browser-agent/service.py`
- Test: `finance-agents/browser-agent/tests/test_authoring_coordinator.py`
- Test: `finance-agents/browser-agent/tests/test_event_router.py`

- [ ] **Step 1: Write coordinator tests**

```python
class FakeSession:
    def capture_frame(self):
        return {
            "frame_id": 1,
            "mime": "image/jpeg",
            "width": 1200,
            "height": 800,
            "data": "ZmFrZQ==",
        }

    def close(self):
        return None


def fake_session_factory(**_kwargs):
    return FakeSession()


async def test_authoring_start_opens_session_and_streams_events() -> None:
    sent = []

    async def send(payload):
        sent.append(payload)

    coordinator = BrowserTemplateAuthoringCoordinator(
        send_event=send,
        runtime=FakeAuthoringRuntime([
            {"type": "assistant_delta", "text": "正在打开页面"},
            {"type": "done"},
        ]),
        session_factory=fake_session_factory,
    )
    await coordinator.handle_event({
        "event": "authoring_start",
        "session_id": "s1",
        "natural_language_goal": "打开订单页面",
        "model": "deepseek-v4-pro",
        "model_base_url": "http://proxy",
        "model_token": "token",
        "browser_profile_reference": "authoring-s1",
    })
    await coordinator.wait("s1")
    assert any(item["type"] == "authoring_assistant_delta" for item in sent)
    assert sent[-1]["type"] == "authoring_status"
    assert sent[-1]["status"] == "paused"
```

- [ ] **Step 2: Run and verify missing-module failure**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/browser-agent pytest \
  finance-agents/browser-agent/tests/test_authoring_coordinator.py \
  finance-agents/browser-agent/tests/test_event_router.py -v
```

Expected: FAIL because the coordinator and router do not exist.

- [ ] **Step 3: Implement the coordinator**

The coordinator owns one asyncio task per session and handles:

```text
authoring_start
authoring_user_message
authoring_pause
authoring_resume
authoring_cancel
```

It creates the browser session in `asyncio.to_thread`, starts a frame loop at 1 FPS, runs the Claude runtime, emits normalized events, persists the provider session id through an `authoring_provider_session` event, and always closes the Chrome session on cancel or terminal failure.

Tool execution must occur against the session-specific `BrowserActionToolServer`. The system prompt must state that the Agent must observe before acting, may use only supplied tools, and must call `finish_exploration` only after the visible test result exists.

- [ ] **Step 4: Implement the composite event router**

```python
class BrowserAgentEventRouter:
    def __init__(self, handlers: list[Callable[[dict[str, Any]], Awaitable[bool]]]) -> None:
        self._handlers = handlers

    async def handle_event(self, event: dict[str, Any]) -> None:
        for handler in self._handlers:
            if await handler(event):
                return
```

Adapt the existing handoff coordinator with a small wrapper returning `True` only for `handoff_*` events. Route `authoring_*` events to the authoring coordinator.

- [ ] **Step 5: Advertise authoring capability and wire service lifecycle**

Browser-agent hello and heartbeat capabilities must include:

```json
{
  "browser_template_authoring": true,
  "browser_template_authoring_runtime": "claude"
}
```

The value is true only when `BROWSER_TEMPLATE_AUTHORING_ENABLED=1`. `BrowserAgentTallyClient` must expose the authoring coordinator and use the composite event router. `service.main()` must cancel all authoring sessions during shutdown before closing.

Add a `capabilities: dict[str, Any]` constructor argument to `DataAgentWsClient` and include it in the hello frame. Preserve `{}` as the default so existing tests and callers remain compatible.

- [ ] **Step 6: Run browser-agent tests**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/browser-agent pytest \
  finance-agents/browser-agent/tests/test_authoring_coordinator.py \
  finance-agents/browser-agent/tests/test_event_router.py \
  finance-agents/browser-agent/tests/test_data_agent_ws.py \
  finance-agents/browser-agent/tests/test_handoff_stability.py -v
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py \
  finance-agents/browser-agent/finance_browser_agent/event_router.py \
  finance-agents/browser-agent/finance_browser_agent/data_agent_ws.py \
  finance-agents/browser-agent/finance_browser_agent/tally_client.py \
  finance-agents/browser-agent/service.py
git add -f finance-agents/browser-agent/tests/test_authoring_coordinator.py \
  finance-agents/browser-agent/tests/test_event_router.py
git commit -m "feat(browser-agent): run local template authoring sessions"
```

### Task 9: Build the Full-Screen finance-web Authoring Workbench

**Files:**
- Create: `finance-web/src/components/browserAuthoring/types.ts`
- Create: `finance-web/src/components/browserAuthoring/api.ts`
- Create: `finance-web/src/components/browserAuthoring/useBrowserAuthoringSession.ts`
- Create: `finance-web/src/components/browserAuthoring/BrowserAuthoringViewport.tsx`
- Create: `finance-web/src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace.tsx`
- Modify: `finance-web/src/components/BrowserPlaybookPanel.tsx`
- Modify: `finance-web/src/components/DataConnectionsPanel.tsx`
- Test: `finance-web/tests/components/browser-template-authoring-workspace.spec.tsx`

- [ ] **Step 1: Write failing workspace tests**

```tsx
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { BrowserTemplateAuthoringWorkspace } from '../../src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace';

class FakeAuthoringWebSocket {
  static latest: FakeAuthoringWebSocket | undefined;
  onopen: (() => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(public readonly url: string) {
    FakeAuthoringWebSocket.latest = this;
    queueMicrotask(() => this.onopen?.());
  }

  send = vi.fn();
  close = vi.fn(() => this.onclose?.());

  message(payload: object) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent<string>);
  }
}

const sessionResponse = {
  session: {
    id: 's1',
    status: 'connecting_agent',
    natural_language_goal: '采集订单',
  },
  stream_token: 'stream-token',
};

beforeEach(() => {
  vi.stubGlobal('WebSocket', FakeAuthoringWebSocket);
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    json: async () => sessionResponse,
  }));
});

afterEach(() => vi.unstubAllGlobals());

it('starts a natural-language authoring session and opens the workspace', async () => {
  const user = userEvent.setup();
  render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={() => {}} />);
  await user.type(screen.getByLabelText('模板目标'), '采集订单');
  await user.click(screen.getByRole('button', { name: '开始制作' }));
  expect(await screen.findByText('实时浏览器')).toBeInTheDocument();
  expect(screen.getByText('采集订单')).toBeInTheDocument();
});


it('renders streamed assistant text, tool status, and browser frame', async () => {
  const user = userEvent.setup();
  render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={() => {}} />);
  await user.type(screen.getByLabelText('模板目标'), '采集订单');
  await user.click(screen.getByRole('button', { name: '开始制作' }));
  const socket = FakeAuthoringWebSocket.latest!;
  socket.message({ type: 'assistant_delta', text: '正在打开订单页面' });
  socket.message({ type: 'tool_started', tool: 'navigate' });
  socket.message({
    type: 'frame', frame_id: 1, mime: 'image/jpeg', width: 1200, height: 800, data: 'abc',
  });
  expect(await screen.findByText('正在打开订单页面')).toBeInTheDocument();
  expect(screen.getByText(/navigate/)).toBeInTheDocument();
  expect(screen.getByAltText('实时浏览器画面')).toHaveAttribute('src', 'data:image/jpeg;base64,abc');
});
```

- [ ] **Step 2: Run and verify missing-component failure**

Run:

```bash
cd finance-web
npx vitest run tests/components/browser-template-authoring-workspace.spec.tsx
```

Expected: FAIL because the workspace does not exist.

- [ ] **Step 3: Implement types, API, and WebSocket hook**

Define types for session, frame, assistant delta, tool events, status, and error. Implement:

```typescript
export async function createBrowserAuthoringSession(
  authToken: string,
  naturalLanguageGoal: string,
): Promise<CreateBrowserAuthoringSessionResponse>;

export async function cancelBrowserAuthoringSession(
  authToken: string,
  sessionId: string,
): Promise<void>;

export async function sendBrowserAuthoringMessage(
  authToken: string,
  sessionId: string,
  message: string,
): Promise<void>;
```

`useBrowserAuthoringSession` connects to:

```text
/api/browser-template-authoring/sessions/{id}/stream?t={stream_token}
```

It must reconnect with capped backoff, retain the latest frame, append text/tool events, expose `pause`, `resume`, and `cancel`, and close cleanly on unmount. `sendMessage` calls the authenticated REST API and lets the streamed Agent response arrive over WebSocket.

- [ ] **Step 4: Implement the full-screen workspace**

Use a fixed full-screen surface, not a nested card dialog. Layout:

```text
top status bar
left 36% conversation
right 64% live browser
bottom 96px execution trace
```

Before session creation, show one natural-language textarea and a primary “开始制作” button. After creation, show status, browser-agent id, assistant messages, current tool, frame connection state, message input, pause/resume, and cancel. The viewport is read-only in Phase 1.

- [ ] **Step 5: Add the super-admin-only entry point**

Pass `canAuthorBrowserTemplates={currentUserRole === 'super_admin'}` from `DataConnectionsPanel` to `BrowserPlaybookPanel`. Add a `WandSparkles` icon button labeled “生成模板” next to the existing new-task action only for super admins. Opening it renders the full-screen workspace.

- [ ] **Step 6: Run component tests and build**

Run:

```bash
cd finance-web
npx vitest run \
  tests/components/browser-template-authoring-workspace.spec.tsx \
  tests/components/browser-playbook-panel.spec.tsx
npm run build
```

Expected: tests PASS and production build succeeds.

- [ ] **Step 7: Commit**

```bash
git add finance-web/src/components/browserAuthoring \
  finance-web/src/components/BrowserPlaybookPanel.tsx \
  finance-web/src/components/DataConnectionsPanel.tsx \
  finance-web/tests/components/browser-template-authoring-workspace.spec.tsx \
  finance-web/tests/components/browser-playbook-panel.spec.tsx
git commit -m "feat(finance-web): add browser template authoring workspace"
```

### Task 10: Complete the Controlled Vertical-Slice Verification

**Files:**
- Create: `finance-agents/data-agent/tests/test_browser_authoring_vertical_slice.py`
- Create: `finance-agents/browser-agent/scripts/run_authoring_fixture.py`
- Modify: `finance-agents/browser-agent/scripts/check_environment.py`
- Modify: `finance-agents/browser-agent/scripts/win/health-browser-agent.ps1`
- Modify: `finance-agents/browser-agent/scripts/deploy-browser-agent-win.sh`
- Modify: `finance-agents/browser-agent/.env.example`
- Test: existing focused suites from all four modules.

- [ ] **Step 1: Write a fake-runtime vertical-slice test**

The test must wire an in-memory data-agent gateway to a fake browser-agent coordinator and assert this exact event sequence:

```text
authoring_start
→ authoring_status(connecting_agent)
→ authoring_assistant_delta
→ authoring_tool_started(observe_page)
→ authoring_tool_completed(observe_page)
→ authoring_tool_started(navigate)
→ authoring_frame
→ authoring_status(paused)
```

It must also assert that disconnecting and reopening the controller replays the latest frame and session status.

- [ ] **Step 2: Add a local fixture runner**

`run_authoring_fixture.py` must:

1. serve `tests/fixtures/browser_authoring/index.html` on `127.0.0.1` using `http.server.ThreadingHTTPServer`;
2. create an authoring browser session with a temporary Profile;
3. use `FakeAuthoringRuntime` to call `navigate`, `click`, `fill`, `click`, and `wait_for`;
4. assert that `#order-table` is visible and contains `O-1001`;
5. close Chrome and the fixture server in `finally`.

- [ ] **Step 3: Extend environment and Windows health checks**

When `BROWSER_TEMPLATE_AUTHORING_ENABLED=1`, environment checks must verify:

- `claude_agent_sdk` imports;
- the model proxy base URL is present in the `authoring_start` command, not local env;
- Chrome can run headed;
- the remote-control frame backend is available;
- the browser-agent advertises `browser_template_authoring=true`.

The deploy script must install the pinned requirements and preserve existing `.env` values.

- [ ] **Step 4: Run the complete focused test matrix**

Run:

```bash
source .venv/bin/activate

PYTHONPATH=finance-mcp pytest \
  finance-mcp/tests/test_browser_authoring_migration_sql.py \
  finance-mcp/tests/test_browser_authoring_models.py \
  finance-mcp/tests/test_browser_authoring_repository.py \
  finance-mcp/tests/test_browser_authoring_tools.py -v

PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_authoring_api.py \
  finance-agents/data-agent/tests/test_browser_authoring_gateway.py \
  finance-agents/data-agent/tests/test_browser_authoring_ws_endpoint.py \
  finance-agents/data-agent/tests/test_browser_model_proxy.py \
  finance-agents/data-agent/tests/test_browser_authoring_vertical_slice.py \
  finance-agents/data-agent/tests/test_browser_agent_ws_endpoint.py \
  finance-agents/data-agent/tests/test_handoff_ws_endpoint.py -v

PYTHONPATH=finance-agents/browser-agent pytest \
  finance-agents/browser-agent/tests/test_authoring_runtime.py \
  finance-agents/browser-agent/tests/test_authoring_browser_session.py \
  finance-agents/browser-agent/tests/test_authoring_tools.py \
  finance-agents/browser-agent/tests/test_authoring_coordinator.py \
  finance-agents/browser-agent/tests/test_event_router.py \
  finance-agents/browser-agent/tests/test_action_template_rendering.py \
  finance-agents/browser-agent/tests/test_handoff_stability.py -v

cd finance-web
npx vitest run \
  tests/components/browser-template-authoring-workspace.spec.tsx \
  tests/components/browser-playbook-panel.spec.tsx
npm run build
```

Expected: all focused tests PASS and finance-web builds.

- [ ] **Step 5: Run the local real-Chrome fixture smoke**

Run:

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/browser-agent \
  python finance-agents/browser-agent/scripts/run_authoring_fixture.py
```

Expected output:

```text
browser authoring fixture: PASS (order O-1001 visible)
```

- [ ] **Step 6: Perform one real DeepSeek smoke through the proxy**

Start finance-mcp, data-agent, finance-web, and one browser-agent with authoring enabled. Log in as a `super_admin`, open browser collection, click “生成模板”, and enter:

```text
打开测试订单页面，进入订单管理，填写店铺名称“万游”，点击查询，并确认订单 O-1001 已显示。
```

Verify:

- model calls go through `/browser-template-model/v1/messages`;
- browser-agent has no DeepSeek master key;
- the workbench shows live frames and Agent/tool events;
- the Agent completes the visible task using only allowed tools;
- cancelling the session closes the local Chrome Profile;
- no password, model token, Cookie, or full request body appears in server logs.

- [ ] **Step 7: Commit**

```bash
git add finance-agents/data-agent/tests/test_browser_authoring_vertical_slice.py \
  finance-agents/browser-agent/scripts/run_authoring_fixture.py \
  finance-agents/browser-agent/scripts/check_environment.py \
  finance-agents/browser-agent/scripts/win/health-browser-agent.ps1 \
  finance-agents/browser-agent/scripts/deploy-browser-agent-win.sh \
  finance-agents/browser-agent/.env.example
git commit -m "test: verify browser authoring foundation"
```

---

## Phase 1 Acceptance Criteria

- A `super_admin` can create and reopen an authoring session using only a natural-language goal.
- A compatible browser-agent is selected and receives an `authoring_start` command.
- Claude Agent SDK runs locally in browser-agent and calls DeepSeek only through the central proxy.
- browser-agent stores no DeepSeek master API key.
- The Agent can observe full DOM/screenshots and use only the five Phase 1 browser actions.
- The workbench shows a live browser frame, assistant text, current tool, connection status, and trace events.
- Refreshing the workbench restores the persisted session and latest frame.
- Cancelling releases the Profile and terminates the Agent task.
- Execution mode continues to run existing Playbooks without importing or invoking the model runtime.
- Existing handoff and browser collection tests remain green.

## Next Plans After Acceptance

After this plan passes, create separate implementation plans in this order:

1. `browser-template-authoring-human-learning`: bidirectional takeover, DOM element resolution from remote clicks, credential references, captcha exclusion, and manual-trace learning.
2. `browser-template-playbook-compilation-validation`: result confirmation, stable selector ranking, successful-path compiler, read-only Playbook diff, replay, and multi-Profile sampling.
3. `browser-template-lifecycle-operations`: publishing, health aggregation, regeneration, automatic task upgrades, version metrics, and administrator rollback.
