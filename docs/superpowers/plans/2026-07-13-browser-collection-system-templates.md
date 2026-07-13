# Browser Collection System Templates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace raw browser Playbook creation with a system-template-driven flow that stores immutable snapshots, configures policy and captcha assistance at creation time, verifies without publishing business data, and preserves every legacy task.

**Architecture:** Add global versioned system-template rows plus company-scoped browser task configuration rows. Data-agent validates the company collaboration channel and stable directory user, then finance-mcp resolves the exact published template and creates source, dataset, encrypted binding, task snapshots, draft Playbook, and verification Job in one PostgreSQL transaction. Runtime executes task snapshots; finance-mcp injects persisted handoff metadata into each Job, while legacy Jobs retain the environment-recipient fallback.

**Tech Stack:** PostgreSQL, Python 3.12, FastAPI/Pydantic, finance-mcp MCP tools, existing browser-agent Playwright runtime, React 19, TypeScript, Vite, Vitest.

---

## File Map

New focused backend files:

- `finance-mcp/auth/migrations/056_browser_collection_system_templates.sql`: template and task-lineage schema.
- `finance-mcp/browser_playbook/system_template_service.py`: pure naming, policy, safe-view, and instantiation rules.
- `finance-mcp/browser_playbook/system_template_repository.py`: template reads and atomic task creation.
- `finance-mcp/browser_playbook/system_templates.json`: ten approved template versions.
- `finance-mcp/scripts/inventory_browser_playbooks.py`: read-only normalized inventory.
- `finance-mcp/scripts/seed_browser_system_templates.py`: idempotent seed command.
- `finance-agents/data-agent/graphs/data_source/browser_handoff_candidates.py`: channel-bound directory search and stable-user revalidation.

New focused frontend files:

- `finance-web/src/components/browserCollection/types.ts`: browser-template contracts.
- `finance-web/src/components/browserCollection/api.ts`: template, channel, recipient, and registration requests.
- `finance-web/src/components/browserCollection/BrowserCollectionPolicyFields.tsx`: reusable policy controls.
- `finance-web/src/components/browserCollection/BrowserCollectionCreateDialog.tsx`: single-page creation form.

Existing large files remain orchestrators:

- `finance-mcp/tools/data_sources.py`: MCP dispatch and shared Job integration only.
- `finance-agents/data-agent/graphs/data_source/api.py`: typed HTTP routes only.
- `finance-web/src/components/BrowserPlaybookPanel.tsx`: list/detail and dialog orchestration only.

---

### Task 1: Add Versioned Template and Task-Lineage Schema

**Files:**
- Create: `finance-mcp/auth/migrations/056_browser_collection_system_templates.sql`
- Create: `finance-mcp/tests/test_browser_system_template_migration_sql.py`

- [ ] **Step 1: Write the failing migration contract tests**

```python
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "auth" / "migrations" / "056_browser_collection_system_templates.sql"


def test_migration_defines_templates_and_task_configs() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS public.browser_collection_system_templates" in sql
    assert "UNIQUE (template_key, version)" in sql
    assert "status IN ('draft', 'published', 'deprecated')" in sql
    assert "CREATE TABLE IF NOT EXISTS public.browser_collection_task_configs" in sql
    assert "UNIQUE (company_id, data_source_id)" in sql
    assert "UNIQUE (company_id, shop_key, template_key)" in sql
    for column in (
        "template_snapshot", "playbook_snapshot", "policy_snapshot",
        "handoff_channel_config_id", "handoff_owner", "idempotency_key",
    ):
        assert column in sql


def test_task_config_has_no_plaintext_credential_columns() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    table = sql.split("create table if not exists public.browser_collection_task_configs", 1)[1]
    table = table.split(");", 1)[0]
    assert "password" not in table
    assert "credential_username" not in table
```

- [ ] **Step 2: Run the test and confirm the missing-file failure**

```bash
source .venv/bin/activate
pytest finance-mcp/tests/test_browser_system_template_migration_sql.py -v
```

Expected: FAIL with `FileNotFoundError`.

- [ ] **Step 3: Add the migration**

```sql
CREATE TABLE IF NOT EXISTS public.browser_collection_system_templates (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    template_key varchar(128) NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    platform_code varchar(64) NOT NULL,
    business_type varchar(64) NOT NULL,
    display_name varchar(255) NOT NULL,
    task_name_suffix varchar(128) NOT NULL,
    description text NOT NULL DEFAULT '',
    playbook_body jsonb NOT NULL,
    credential_schema jsonb NOT NULL DEFAULT '{}'::jsonb,
    recommended_policy jsonb NOT NULL DEFAULT '{}'::jsonb,
    status varchar(20) NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'published', 'deprecated')),
    change_summary text NOT NULL DEFAULT '',
    verified_at timestamptz,
    verification_result jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (template_key, version)
);

CREATE TABLE IF NOT EXISTS public.browser_collection_task_configs (
    id uuid DEFAULT public.uuid_generate_v4() NOT NULL PRIMARY KEY,
    company_id uuid NOT NULL REFERENCES public.company(id) ON DELETE CASCADE,
    data_source_id uuid NOT NULL REFERENCES public.data_sources(id) ON DELETE CASCADE,
    source_type varchar(32) NOT NULL DEFAULT 'system_template'
        CHECK (source_type = 'system_template'),
    shop_name varchar(255) NOT NULL,
    shop_key varchar(255) NOT NULL,
    template_key varchar(128) NOT NULL,
    template_version integer NOT NULL CHECK (template_version > 0),
    template_snapshot jsonb NOT NULL,
    playbook_snapshot jsonb NOT NULL,
    policy_snapshot jsonb NOT NULL,
    handoff_channel_config_id uuid
        REFERENCES public.company_channel_configs(id) ON DELETE RESTRICT,
    handoff_owner jsonb NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key varchar(255) NOT NULL,
    created_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (company_id, data_source_id),
    UNIQUE (company_id, shop_key, template_key),
    UNIQUE (company_id, idempotency_key),
    FOREIGN KEY (template_key, template_version)
        REFERENCES public.browser_collection_system_templates(template_key, version)
        ON DELETE RESTRICT
);
```

Add published-template and task-template indexes plus the existing `update_updated_at_column()` trigger to both tables.

- [ ] **Step 4: Run the test and commit**

```bash
source .venv/bin/activate
pytest finance-mcp/tests/test_browser_system_template_migration_sql.py -v
git add finance-mcp/auth/migrations/056_browser_collection_system_templates.sql \
  finance-mcp/tests/test_browser_system_template_migration_sql.py
git commit -m "feat(finance-mcp): add browser system template schema"
```

Expected: PASS, then one schema commit.

---

### Task 2: Implement Pure Template Rules and Atomic Repository

**Files:**
- Create: `finance-mcp/browser_playbook/system_template_service.py`
- Create: `finance-mcp/browser_playbook/system_template_repository.py`
- Create: `finance-mcp/tests/test_browser_system_template_service.py`
- Create: `finance-mcp/tests/test_browser_system_template_repository.py`

- [ ] **Step 1: Write failing pure-service tests**

```python
def test_build_task_name() -> None:
    assert build_task_name(" 万游 ", TEMPLATE) == "万游拼多多订单"


def test_safe_configuration_hides_playbook() -> None:
    result = safe_template_configuration(TEMPLATE)
    assert result["template_key"] == "pdd.order"
    assert "playbook_body" not in result


def test_policy_override_is_normalized() -> None:
    result = normalize_policy_override(TEMPLATE, {
        "enabled": True,
        "lookback_days": 7,
        "force_recollect": False,
        "ready_after": "10:30",
        "window_minutes": 60,
        "retry_until": "18:30",
        "priority": 40,
    })
    assert result["lookback_days"] == 7
    assert result["schedule_policy"]["schedule_expr"] == "10:30"


def test_instantiation_keeps_credentials_out_of_snapshots() -> None:
    result = instantiate_template(
        template=TEMPLATE,
        shop_name="万游",
        policy_override={},
        handoff={"channel_config_id": "c1", "owner": {"identifier": "u1"}},
    )
    assert result["runtime_params"] == {"shop_name": "万游"}
    assert "credential_username" not in result
    assert "credential_password" not in result
    assert "secret-for-test" not in repr(result)
```

- [ ] **Step 2: Run and confirm missing-module failure**

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest finance-mcp/tests/test_browser_system_template_service.py -v
```

- [ ] **Step 3: Implement the pure service interfaces**

```python
def normalize_shop_name(value: Any) -> str: ...
def shop_key(value: Any) -> str: ...
def build_task_name(shop_name: Any, template: dict[str, Any]) -> str: ...
def normalize_policy_override(template: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]: ...
def safe_template_list_item(template: dict[str, Any]) -> dict[str, Any]: ...
def safe_template_configuration(template: dict[str, Any]) -> dict[str, Any]: ...
def instantiate_template(*, template: dict[str, Any], shop_name: Any,
                         policy_override: dict[str, Any] | None,
                         handoff: dict[str, Any]) -> dict[str, Any]: ...
```

`normalize_policy_override` must call the existing `build_browser_collection_sync_strategy` so frontend overrides and runtime policy use one validator. `instantiate_template` deep-copies the Playbook and puts `shop_name` in runtime params; it must not perform JSON string replacement because the runner already supports `{{params.*}}`.

- [ ] **Step 4: Write failing repository transaction tests**

```python
def test_list_published_templates_excludes_draft_and_deprecated(fake_db) -> None:
    assert [row["template_key"] for row in repo.list_published_templates()] == ["pdd.order"]


def test_get_task_handoff_returns_empty_for_legacy_source(fake_db) -> None:
    assert repo.get_task_handoff(company_id="c1", data_source_id="legacy") == {}


def test_atomic_create_rolls_back_on_verification_insert_failure(fake_db) -> None:
    fake_db.fail_on("verification_job")
    with pytest.raises(RuntimeError):
        repo.create_template_task_atomic(VALID_COMMAND)
    assert fake_db.rollback_called is True
    assert fake_db.commit_called is False


def test_atomic_create_reuses_same_idempotency_key(fake_db) -> None:
    first = repo.create_template_task_atomic(VALID_COMMAND)
    second = repo.create_template_task_atomic(VALID_COMMAND)
    assert second["source_id"] == first["source_id"]
    assert second["reused"] is True
```

- [ ] **Step 5: Implement the focused repository**

Expose:

```python
def list_published_templates() -> list[dict[str, Any]]: ...
def get_template_version(*, template_key: str, version: int,
                         published_only: bool = True) -> dict[str, Any]: ...
def get_task_config(*, company_id: str, data_source_id: str) -> dict[str, Any]: ...
def get_task_handoff(*, company_id: str, data_source_id: str) -> dict[str, Any]: ...
def create_template_task_atomic(command: dict[str, Any]) -> dict[str, Any]: ...
```

`create_template_task_atomic` must use one `get_conn()` context and one cursor. Inside that transaction it checks idempotency and duplicate `(company, shop_key, template_key)`, then inserts source, dataset, sealed credential binding, task config, draft Playbook, and verification Job before one commit. Set source metadata `browser_template_source_type=system_template`, `browser_template_key`, and `browser_template_version` so list views can distinguish new tasks without joining the new table. Do not call existing helpers that commit independently.

- [ ] **Step 6: Run tests and commit**

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest \
  finance-mcp/tests/test_browser_system_template_service.py \
  finance-mcp/tests/test_browser_system_template_repository.py -v
git add finance-mcp/browser_playbook/system_template_service.py \
  finance-mcp/browser_playbook/system_template_repository.py \
  finance-mcp/tests/test_browser_system_template_service.py \
  finance-mcp/tests/test_browser_system_template_repository.py
git commit -m "feat(finance-mcp): add browser template domain service"
```

---

### Task 3: Inventory Existing Playbooks and Publish the Initial Ten Templates

**Files:**
- Create: `finance-mcp/scripts/inventory_browser_playbooks.py`
- Create: `finance-mcp/scripts/seed_browser_system_templates.py`
- Create: `finance-mcp/browser_playbook/system_templates.json`
- Create: `finance-mcp/tests/test_browser_system_template_manifest.py`

- [ ] **Step 1: Write the failing manifest test**

```python
EXPECTED_KEYS = {
    "qianniu.store_order", "qianniu.income_expense", "qianniu.taobao_fee_bill",
    "pdd.order", "pdd.bill", "jd.order", "jd.daily_bill",
    "jd.settlement_detail", "douyin.order", "douyin.bill",
}


def test_manifest_contains_only_approved_template_families() -> None:
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert {row["template_key"] for row in rows} == EXPECTED_KEYS
    assert all(row["version"] == 1 for row in rows)
    assert all(row["status"] == "published" for row in rows)
    assert all(row["verification_result"]["status"] == "passed" for row in rows)


def test_manifest_playbooks_are_parameterized() -> None:
    for row in json.loads(MANIFEST.read_text(encoding="utf-8")):
        body = row["playbook_body"]
        assert "biz_date" in body["params_schema"]["properties"]
        assert "shop_name" in body["params_schema"]["properties"]
        assert "{{params.shop_name}}" in json.dumps(body, ensure_ascii=False)
```

- [ ] **Step 2: Implement and run the read-only inventory**

The script accepts `--company-id` and `--output`, selects active Playbooks, removes only known instance keys (`id`, `playbook_id`, title, description, shop/profile/account/date values), fingerprints normalized JSON, and reports count, titles, ids, platform, business object, and normalized body. It must contain no mutation SQL.

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp python finance-mcp/scripts/inventory_browser_playbooks.py \
  --company-id "$LOCAL_COMPANY_ID" --output /tmp/browser-playbook-inventory.json
```

Expected: a read-only report. If the active count is no longer 106, record the actual count; still promote only the ten approved families.

- [ ] **Step 3: Build each canonical manifest entry from its stable majority variant**

Required shape:

```json
{
  "template_key": "pdd.order",
  "version": 1,
  "platform_code": "pdd",
  "business_type": "order",
  "display_name": "拼多多订单",
  "task_name_suffix": "拼多多订单",
  "description": "按业务日期采集拼多多店铺订单",
  "credential_schema": {"fields": [
    {"key": "username", "label": "登录账号", "type": "text", "required": true},
    {"key": "password", "label": "密码", "type": "password", "required": true}
  ]},
  "recommended_policy": {
    "mode": "browser_playbook", "date_param": "biz_date",
    "lookback_days": 15, "force_recollect": true,
    "schedule_policy": {"enabled": true, "schedule_type": "daily",
      "schedule_expr": "11:00", "ready_after": "11:00",
      "window_minutes": 120, "retry_until": "19:00", "priority": 50}
  },
  "status": "published",
  "change_summary": "从现有稳定多数流程归纳",
  "verified_at": "actual timestamp",
  "verification_result": {"status": "passed", "environment": "local", "evidence": []},
  "playbook_body": {}
}
```

Orders default to 15-day lookback and forced recollection. Bills, settlement details, and income/expense default to one day without forced recollection. Preserve selectors, overlays, output fields, and key fields in Playbooks; never move site details into Python.

- [ ] **Step 4: Validate and verify every version before marking it published**

Use `BrowserPlaybook.model_validate(body)` and the existing browser verification path with an approved test account and smallest safe date window. Write the real timestamp and sanitized evidence. An unverified row remains `draft` and therefore fails the manifest test.

- [ ] **Step 5: Implement idempotent seeding**

The seed command accepts `--dry-run` or `--commit`. It compares a canonical hash before upsert and raises if an existing published `(template_key, version)` differs. It may update only non-published rows.

- [ ] **Step 6: Run and commit**

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest finance-mcp/tests/test_browser_system_template_manifest.py -v
PYTHONPATH=finance-mcp python finance-mcp/scripts/seed_browser_system_templates.py --dry-run
git add finance-mcp/scripts/inventory_browser_playbooks.py \
  finance-mcp/scripts/seed_browser_system_templates.py \
  finance-mcp/browser_playbook/system_templates.json \
  finance-mcp/tests/test_browser_system_template_manifest.py
git commit -m "feat(finance-mcp): seed browser collection system templates"
```

---

### Task 4: Expose Safe Template Tools and Template-Driven Registration

**Files:**
- Modify: `finance-mcp/unified_mcp_server.py`
- Modify: `finance-mcp/tools/data_sources.py`
- Create: `finance-mcp/tests/test_browser_system_template_tools.py`
- Modify: `finance-mcp/tests/test_browser_playbook_source_less_registration.py`

- [ ] **Step 1: Write failing tool tests**

```python
@pytest.mark.asyncio
async def test_template_list_hides_playbook_body(monkeypatch) -> None:
    monkeypatch.setattr(template_repo, "list_published_templates", lambda: [TEMPLATE])
    result = await data_sources._handle_data_source_list_browser_collection_templates(
        {"auth_token": "token"}
    )
    assert result["templates"][0]["template_key"] == "pdd.order"
    assert "playbook_body" not in result["templates"][0]


@pytest.mark.asyncio
async def test_configuration_hides_playbook_body(monkeypatch) -> None:
    monkeypatch.setattr(template_repo, "get_template_version", lambda **kwargs: TEMPLATE)
    result = await data_sources._handle_data_source_get_browser_collection_template_configuration(
        {"auth_token": "token", "template_key": "pdd.order", "version": 1}
    )
    assert result["configuration"]["recommended_policy"]["lookback_days"] == 15
    assert "playbook_body" not in result["configuration"]


@pytest.mark.asyncio
async def test_public_registration_rejects_playbook_body() -> None:
    result = await data_sources._handle_data_source_register_browser_collection({
        **VALID_REQUEST, "playbook_body": {"steps": []}
    })
    assert result == {"success": False, "error": "公开注册接口不接受 playbook_body"}
```

- [ ] **Step 2: Add two MCP query tools**

Add and dispatch:

```python
"data_source_list_browser_collection_templates"
"data_source_get_browser_collection_template_configuration"
```

Both require `auth_token`; configuration also requires `template_key` and integer `version`. Responses use the pure service safe views and never include Playbook JSON.

- [ ] **Step 3: Replace only the public source-less registration schema**

`data_source_register_browser_collection` now accepts `shop_name`, `template_key`, `template_version`, `credentials`, `policy`, `handoff`, and `idempotency_key`. Remove title, plaintext top-level credential fields, and `playbook_body`. Keep `data_source_register_browser_playbook` unchanged for trusted legacy/internal callers.

- [ ] **Step 4: Implement registration orchestration**

```python
async def _handle_data_source_register_browser_collection(arguments: dict[str, Any]) -> dict[str, Any]:
    user = _require_user(arguments.get("auth_token", ""))
    if "playbook_body" in arguments:
        return {"success": False, "error": "公开注册接口不接受 playbook_body"}
    template = template_repo.get_template_version(
        template_key=_safe_text(arguments.get("template_key")),
        version=int(arguments.get("template_version") or 0),
        published_only=True,
    )
    if not template:
        return {"success": False, "error": "系统模板不存在、未发布或版本不可用"}
    credentials = dict(arguments.get("credentials") or {})
    instance = instantiate_template(
        template=template,
        shop_name=arguments.get("shop_name"),
        policy_override=dict(arguments.get("policy") or {}),
        handoff=dict(arguments.get("handoff") or {}),
    )
    command = {
        **instance,
        "company_id": str(user["company_id"]),
        "created_by": str(user.get("id") or "") or None,
        "credential_username": _safe_text(credentials.get("username")),
        "credential_password": str(credentials.get("password") or ""),
        "idempotency_key": _safe_text(arguments.get("idempotency_key")),
        "verification_biz_date": _default_browser_verification_biz_date(),
    }
    return _template_registration_response(template_repo.create_template_task_atomic(command))
```

Require both credentials and idempotency key. Convert duplicate-shop/template conflicts to a clear 409-compatible business error.

- [ ] **Step 5: Update old source-less tests and run**

Replace raw-JSON expectations with template payloads. Add one regression proving the lower-level trusted registration still accepts `playbook_body`.

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest \
  finance-mcp/tests/test_browser_system_template_tools.py \
  finance-mcp/tests/test_browser_playbook_source_less_registration.py -v
git add finance-mcp/unified_mcp_server.py finance-mcp/tools/data_sources.py \
  finance-mcp/tests/test_browser_system_template_tools.py \
  finance-mcp/tests/test_browser_playbook_source_less_registration.py
git commit -m "feat(finance-mcp): register browser tasks from system templates"
```

---

### Task 5: Keep Verification Output Out of Formal Business Storage

**Files:**
- Modify: `finance-mcp/tools/data_sources.py`
- Create: `finance-mcp/tests/test_browser_verification_no_publish.py`

- [ ] **Step 1: Write failing completion tests**

```python
@pytest.mark.asyncio
async def test_verification_completion_skips_records_and_files(monkeypatch) -> None:
    calls = {"records": 0, "files": 0}
    install_completion_fakes(monkeypatch, job={**JOB, "is_verification": True}, calls=calls)
    result = await data_sources._handle_browser_sync_job_complete({
        "worker_token": "system", "sync_job_id": "j1",
        "records": [{"order_id": "O1"}],
        "capture_files": [{"name": "orders.xlsx"}],
        "summary": {"record_count": 1},
    })
    assert calls == {"records": 0, "files": 0}
    assert result["summary"]["verification_only"] is True


@pytest.mark.asyncio
async def test_normal_completion_still_publishes_records(monkeypatch) -> None:
    calls = {"records": 0, "files": 0}
    install_completion_fakes(monkeypatch, job={**JOB, "is_verification": False}, calls=calls)
    await complete_job()
    assert calls == {"records": 1, "files": 1}
```

- [ ] **Step 2: Run and confirm the current verification path writes data**

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest finance-mcp/tests/test_browser_verification_no_publish.py -v
```

- [ ] **Step 3: Add the verification-only branch**

After loading the guarded Job, derive `is_verification`. For verification Jobs, skip `upsert_browser_collection_records`, capture-file insertion, schema materialization, and empty-result retry. Preserve only sanitized observed counts in the Job summary, mark success, and run existing auto-finalization. Leave normal completion unchanged.

- [ ] **Step 4: Run regression tests and commit**

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest \
  finance-mcp/tests/test_browser_verification_no_publish.py \
  finance-mcp/tests/test_browser_dispatcher.py -v
git add finance-mcp/tools/data_sources.py \
  finance-mcp/tests/test_browser_verification_no_publish.py
git commit -m "fix(finance-mcp): keep browser verification data non-published"
```

---

### Task 6: Inject Persisted Captcha Assistance Into Every Browser Job

**Files:**
- Modify: `finance-mcp/tools/data_sources.py`
- Modify: `finance-mcp/tests/test_browser_dispatcher.py`
- Modify: `finance-mcp/tests/test_browser_playbook_source_less_registration.py`
- Modify: `finance-cron/tests/test_scheduler_service.py`

- [ ] **Step 1: Write failing propagation tests**

```python
def test_initial_verification_contains_task_handoff(captured_registration) -> None:
    params = captured_registration["verification_payload"]["params"]
    assert params["handoff_channel_config_id"] == "channel-1"
    assert params["handoff_owner"]["identifier"] == "user-1"


@pytest.mark.asyncio
async def test_dataset_trigger_uses_persisted_task_handoff(monkeypatch) -> None:
    monkeypatch.setattr(template_repo, "get_task_handoff", lambda **kwargs: HANDOFF_PARAMS)
    _, captured = await trigger_browser_dataset(monkeypatch)
    assert captured["params"]["handoff_owner"]["display_name"] == "张三"


@pytest.mark.asyncio
async def test_legacy_dataset_trigger_has_no_task_handoff(monkeypatch) -> None:
    monkeypatch.setattr(template_repo, "get_task_handoff", lambda **kwargs: {})
    _, captured = await trigger_browser_dataset(monkeypatch)
    assert "handoff_channel_config_id" not in captured["params"]
```

- [ ] **Step 2: Inject task configuration in the shared trigger path**

In `_trigger_dataset_collection_resolved`, after detecting the browser driver:

```python
task_handoff = template_repo.get_task_handoff(
    company_id=company_id, data_source_id=source_id
)
if task_handoff:
    params.update(task_handoff)
```

Persisted values must overwrite caller-provided handoff params. Include the same values in initial and retry verification payloads. Legacy tasks return `{}`.

- [ ] **Step 3: Prove finance-cron does not own recipient configuration**

Add a scheduler regression that plan signatures/kwargs remain policy-only. Handoff data is added by finance-mcp when finance-cron triggers the dataset; do not persist recipients in APScheduler state.

- [ ] **Step 4: Run and commit**

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest finance-mcp/tests/test_browser_dispatcher.py \
  finance-mcp/tests/test_browser_playbook_source_less_registration.py -v
PYTHONPATH=finance-cron pytest finance-cron/tests/test_scheduler_service.py -v
git add finance-mcp/tools/data_sources.py finance-mcp/tests/test_browser_dispatcher.py \
  finance-mcp/tests/test_browser_playbook_source_less_registration.py \
  finance-cron/tests/test_scheduler_service.py
git commit -m "feat: propagate browser task handoff configuration"
```

---

### Task 7: Add Data-Agent Template Routes and Stable Directory Validation

**Files:**
- Create: `finance-agents/data-agent/graphs/data_source/browser_handoff_candidates.py`
- Modify: `finance-agents/data-agent/tools/mcp_client.py`
- Modify: `finance-agents/data-agent/graphs/data_source/api.py`
- Create: `finance-agents/data-agent/tests/test_browser_collection_template_api.py`
- Modify: `finance-agents/data-agent/tests/test_browser_playbook_registration_api.py`

- [ ] **Step 1: Write failing route tests**

```python
def test_template_list_is_safe(monkeypatch, client) -> None:
    monkeypatch.setattr(api, "data_source_list_browser_collection_templates", fake_list)
    response = client.get("/data-sources/browser-collection/templates", headers=AUTH)
    assert response.status_code == 200
    assert "playbook_body" not in response.json()["templates"][0]


def test_candidate_search_rejects_cross_company_channel(monkeypatch, client) -> None:
    monkeypatch.setattr(candidate_service, "load_enabled_company_channel", lambda **kwargs: None)
    response = client.post(
        "/data-sources/browser-collection/handoff-candidates/search",
        headers=AUTH, json={"channel_config_id": "other", "query": "张三"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "所选协作通道不存在或不可用"


def test_registration_revalidates_stable_owner(monkeypatch, client) -> None:
    monkeypatch.setattr(candidate_service, "resolve_stable_owner", lambda **kwargs: RESOLVED_OWNER)
    monkeypatch.setattr(api, "data_source_register_browser_collection", fake_register)
    response = client.post("/data-sources/browser-playbook/registrations", headers=AUTH, json=REQUEST)
    assert response.status_code == 200
    assert register_calls[0]["handoff"]["owner"] == RESOLVED_OWNER


def test_registration_rejects_playbook_body(client) -> None:
    response = client.post(
        "/data-sources/browser-playbook/registrations",
        headers=AUTH, json={**REQUEST, "playbook_body": {"steps": []}},
    )
    assert response.status_code == 422
```

- [ ] **Step 2: Add MCP wrappers and typed request models**

MCP wrappers list templates, load configuration, and register a template task. The public Pydantic models use `ConfigDict(extra="forbid")` and nested shapes for credentials, policy, handoff channel, and owner. Policy bounds are 1-31 days, 0-1440 minutes, and priority 0-100.

- [ ] **Step 3: Implement channel-bound candidate search and stable-id resolution**

```python
def load_enabled_company_channel(*, company_id: str, channel_config_id: str): ...
def search_candidates(*, company_id: str, channel_config_id: str,
                      query: str, mobile: str) -> dict[str, Any]: ...
def resolve_stable_owner(*, company_id: str, channel_config_id: str,
                         owner: dict[str, Any]) -> dict[str, Any]: ...
```

Reuse `load_company_channel_config_by_id`, `get_notification_adapter`, and the existing reconciliation candidate formatting semantics. Re-resolve with `adapter.resolve_user(user_id=identifier)` immediately before registration and persist canonical `identifier`, `display_name`, `provider`, `organization`, and departments.

- [ ] **Step 4: Add routes**

```text
GET  /data-sources/browser-collection/templates
GET  /data-sources/browser-collection/templates/{template_key}/configuration?version=1
POST /data-sources/browser-collection/handoff-candidates/search
POST /data-sources/browser-playbook/registrations
```

The registration route derives company from JWT, revalidates channel/user, and only then calls finance-mcp.

- [ ] **Step 5: Run and commit**

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_collection_template_api.py \
  finance-agents/data-agent/tests/test_browser_playbook_registration_api.py -v
git add finance-agents/data-agent/graphs/data_source/browser_handoff_candidates.py \
  finance-agents/data-agent/tools/mcp_client.py \
  finance-agents/data-agent/graphs/data_source/api.py \
  finance-agents/data-agent/tests/test_browser_collection_template_api.py \
  finance-agents/data-agent/tests/test_browser_playbook_registration_api.py
git commit -m "feat(data-agent): expose browser template creation APIs"
```

---

### Task 8: Make Task-Level Captcha Recipient Win Over Environment Fallback

**Files:**
- Modify: `finance-agents/data-agent/services/browser_agent_gateway.py`
- Modify: `finance-agents/data-agent/tests/test_browser_agent_gateway.py`

- [ ] **Step 1: Write failing precedence tests**

```python
@pytest.mark.asyncio
async def test_task_recipient_wins_when_force_fallback_enabled(monkeypatch) -> None:
    monkeypatch.setenv("HANDOFF_FORCE_ALERT_RECIPIENT", "true")
    install_created_session(owner=TASK_OWNER, channel_id="channel-1")
    monkeypatch.setattr(gateway, "_notify_handoff_fallback", fail_if_called)
    result = await gateway._handle_risk_waiting(CONNECTION, MESSAGE)
    assert result["data"]["notified"] is True
    assert sent_messages[0]["to_user_id"] == "task-user-1"


@pytest.mark.asyncio
async def test_legacy_job_uses_fallback(monkeypatch) -> None:
    install_created_session(owner={}, channel_id="")
    monkeypatch.setattr(gateway, "_notify_handoff_fallback", record_fallback)
    await gateway._handle_risk_waiting(CONNECTION, MESSAGE)
    assert fallback_calls == 1


@pytest.mark.asyncio
async def test_configured_send_failure_does_not_reroute(monkeypatch) -> None:
    install_created_session(owner=TASK_OWNER, channel_id="channel-1")
    install_raising_adapter(monkeypatch)
    monkeypatch.setattr(gateway, "_notify_handoff_fallback", fail_if_called)
    result = await gateway._handle_risk_waiting(CONNECTION, MESSAGE)
    assert result["data"]["notified"] is False
```

- [ ] **Step 2: Extract task delivery and reorder routing**

```python
if recipient and channel_id:
    notified = _notify_task_handoff(channel_id=channel_id, owner=owner,
                                    reason=reason, link=link,
                                    sync_job_id=sync_job_id)
elif _force_handoff_to_alert_recipient() or not recipient:
    notified = _notify_handoff_fallback(...)
else:
    logger.info("handoff 有责任人但未配置通知通道,跳过通知 sync_job_id=%s", sync_job_id)
```

Do not change handoff session creation, token TTL, message content, remote-control WebSocket, deduplication, completion, or resume behavior.

- [ ] **Step 3: Run handoff tests, restart, and commit**

```bash
source .venv/bin/activate
PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_agent_gateway.py \
  finance-agents/data-agent/tests/test_browser_handoff_gateway.py \
  finance-agents/data-agent/tests/test_handoff_ws_endpoint.py -v
./START_ALL_SERVICES.sh
curl -fsS http://localhost:8100/health
curl -fsS http://localhost:3335/health
git add finance-agents/data-agent/services/browser_agent_gateway.py \
  finance-agents/data-agent/tests/test_browser_agent_gateway.py
git commit -m "fix(data-agent): prioritize task captcha assistant"
```

---

### Task 9: Extract Frontend Contracts, API Client, and Policy Controls

**Files:**
- Create: `finance-web/src/components/browserCollection/types.ts`
- Create: `finance-web/src/components/browserCollection/api.ts`
- Create: `finance-web/src/components/browserCollection/BrowserCollectionPolicyFields.tsx`
- Modify: `finance-web/src/components/browserCollectionPolicy.ts`
- Modify: `finance-web/src/components/BrowserCollectionPolicyDialog.tsx`
- Create: `finance-web/tests/components/browser-collection-policy-fields.spec.tsx`

- [ ] **Step 1: Write failing policy tests**

```tsx
it('summarizes policy in business language', () => {
  expect(browserCollectionPolicySummary(VALUE)).toBe(
    '每日自动采集；回看 15 天；11:00 后执行；19:00 前允许空结果重试；重新采集历史成功日期',
  );
});


it('renders every existing policy control including priority', () => {
  render(<BrowserCollectionPolicyFields value={VALUE} onChange={vi.fn()} />);
  expect(screen.getByLabelText('最早采集时间')).toBeInTheDocument();
  expect(screen.getByLabelText('空结果重试截止')).toBeInTheDocument();
  expect(screen.getByLabelText('回看天数')).toBeInTheDocument();
  expect(screen.getByLabelText('优先级')).toBeInTheDocument();
});
```

- [ ] **Step 2: Add TypeScript contracts and API functions**

Define `BrowserSystemTemplateListItem`, `BrowserTemplateConfiguration`, `BrowserHandoffCandidate`, `CollaborationChannel`, and `BrowserCollectionRegistrationPayload`. The registration payload must have no `playbook_body` property.

Expose:

```typescript
listBrowserCollectionTemplates(authToken)
getBrowserTemplateConfiguration(authToken, templateKey, version)
listEnabledCollaborationChannels(authToken)
searchBrowserHandoffCandidates(authToken, channelId, query)
registerBrowserCollection(authToken, payload)
```

Never log the registration request body.

- [ ] **Step 3: Export policy utilities and extract controls**

Export the default value, `browserCollectionPolicySummary`, equality comparison, and API conversion from `browserCollectionPolicy.ts`. Move fields into `BrowserCollectionPolicyFields`; keep modal shell/buttons in the existing dialog. Add the missing priority control.

- [ ] **Step 4: Run and commit**

```bash
cd finance-web
npm run test:components -- browser-collection-policy-fields.spec.tsx
npx tsc --noEmit
npm run lint
git add src/components/browserCollection src/components/browserCollectionPolicy.ts \
  src/components/BrowserCollectionPolicyDialog.tsx \
  tests/components/browser-collection-policy-fields.spec.tsx
git commit -m "refactor(finance-web): share browser collection policy controls"
```

---

### Task 10: Build the Single-Page Template-Driven Creation Dialog

**Files:**
- Create: `finance-web/src/components/browserCollection/BrowserCollectionCreateDialog.tsx`
- Create: `finance-web/tests/components/browser-collection-create-dialog.spec.tsx`

- [ ] **Step 1: Write failing user-flow tests**

```tsx
it('shows templates and no Playbook editor', async () => {
  renderDialog();
  expect(await screen.findByRole('option', { name: '拼多多订单' })).toBeInTheDocument();
  expect(screen.queryByText(/Playbook JSON/i)).not.toBeInTheDocument();
});


it('generates task name and loads recommended policy', async () => {
  renderDialog();
  await user.type(screen.getByLabelText('店铺名称'), '万游');
  await user.selectOptions(screen.getByLabelText('系统模板'), 'pdd.order@1');
  expect(await screen.findByDisplayValue('万游拼多多订单')).toBeInTheDocument();
  expect(screen.getByText(/回看 15 天/)).toBeInTheDocument();
});


it('clears assistant when channel changes', async () => {
  renderDialog();
  await chooseChannelAndAssistant('channel-1', 'user-1');
  await user.selectOptions(screen.getByLabelText('人工协作通道'), 'channel-2');
  expect(screen.queryByText('张三')).not.toBeInTheDocument();
});


it('blocks creation without an enabled channel', async () => {
  renderDialog({ channels: [] });
  expect(await screen.findByText('请先配置可用的协作通道')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '创建并验证' })).toBeDisabled();
});


it('submits template identity, policy, and stable owner without Playbook', async () => {
  const payload = await completeAndSubmitForm();
  expect(payload.template_key).toBe('pdd.order');
  expect(payload.handoff.owner.identifier).toBe('user-1');
  expect(payload).not.toHaveProperty('playbook_body');
});
```

- [ ] **Step 2: Implement stable form state and loading**

Load templates and enabled channels in parallel. Keep shop, template/version, generated name, credentials, current/recommended policy, expanded state, channel, and selected stable owner. Generate one UUID idempotency key when the dialog opens; reuse it for retries of that logical submission.

- [ ] **Step 3: Implement the four single-page sections**

1. Collection target: shop, grouped system-template dropdown, read-only generated task name, description/version/verified time.
2. Login: username and password based on credential schema.
3. Captcha collaboration: required enabled channel and directory-selected assistant; channel change clears owner.
4. Policy: summary by default, `调整策略` reveals reusable controls.

Use a responsive single dialog, no nested cards, Lucide icons, and 8px-or-less radii.

- [ ] **Step 4: Protect edited policy on template change**

If policy differs from its loaded recommendation, changing template opens a confirmation dialog. Confirm loads new defaults; cancel restores the prior selection.

- [ ] **Step 5: Submit the exact typed payload**

```typescript
await registerBrowserCollection(authToken, {
  shop_name: shopName.trim(),
  template_key: templateKey,
  template_version: templateVersion,
  credentials: { username: username.trim(), password },
  policy: browserCollectionPolicyToRegistrationPayload(policy),
  handoff: {
    channel_config_id: channelId,
    owner: { identifier: owner.identifier, display_name: owner.display_name },
  },
  idempotency_key: idempotencyKey,
});
```

Render real pending/running/handoff/success/failure statuses through callbacks; do not invent percentages.

- [ ] **Step 6: Run and commit**

```bash
cd finance-web
npm run test:components -- browser-collection-create-dialog.spec.tsx
git add src/components/browserCollection/BrowserCollectionCreateDialog.tsx \
  tests/components/browser-collection-create-dialog.spec.tsx
git commit -m "feat(finance-web): add template-driven browser task form"
```

---

### Task 11: Integrate the Dialog and Preserve Legacy Tasks

**Files:**
- Modify: `finance-web/src/components/BrowserPlaybookPanel.tsx`
- Modify: `finance-web/tests/components/browser-playbook-panel.spec.tsx`

- [ ] **Step 1: Write failing integration and regression tests**

```tsx
it('opens the new template dialog from the existing add action', async () => {
  render(<BrowserPlaybookPanel authToken="token-1" sources={[]} openCreateSignal={1} />);
  expect(await screen.findByLabelText('系统模板')).toBeInTheDocument();
});


it('labels a task without template lineage as legacy', () => {
  render(<BrowserPlaybookPanel authToken="token-1" sources={[LEGACY_SOURCE]} />);
  expect(screen.getByText('旧版配置')).toBeInTheDocument();
});


it('keeps policy editing available for legacy tasks', async () => {
  render(<BrowserPlaybookPanel authToken="token-1" sources={[LEGACY_SOURCE]} />);
  await user.click(screen.getByRole('button', { name: /策略/ }));
  expect(screen.getByRole('dialog', { name: /采集策略/ })).toBeInTheDocument();
});
```

- [ ] **Step 2: Remove raw creation responsibilities from the panel**

Delete `BrowserCollectionFormState`, `emptyForm`, `playbookBodyText`, raw JSON parsing/repair in registration, title input, and `PlaybookJsonEditor` from the creation path. Keep list/detail, credential update, policy editing, verification polling, and finalization.

- [ ] **Step 3: Mount the new dialog and preserve orchestration**

Pass auth, open/close, post-registration refresh, verification/finalization callbacks, and the existing application action that opens collaboration-channel configuration. Do not add a second settings page.

For source labeling, `metadata.browser_template_source_type === 'system_template'` means system template; absence means `旧版配置`. Do not backfill legacy rows.

- [ ] **Step 4: Run complete frontend verification, restart, and commit**

```bash
cd finance-web
npm run test:components
npm run build
npm run lint
cd /Users/kevin/workspace/financial-ai
./START_ALL_SERVICES.sh
git add finance-web/src/components/BrowserPlaybookPanel.tsx \
  finance-web/tests/components/browser-playbook-panel.spec.tsx
git commit -m "feat(finance-web): use system templates for browser task creation"
```

Expected: all frontend checks pass and services restart.

---

### Task 12: Local End-to-End Verification and Release Gate

**Files:**
- Modify only files from Tasks 1-11 if UAT reveals a defect.

- [ ] **Step 1: Apply migration and seed locally**

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp python -m auth.migrate
PYTHONPATH=finance-mcp python finance-mcp/scripts/seed_browser_system_templates.py --commit
```

Expected: migration 056 applied and ten published versions installed.

- [ ] **Step 2: Run focused backend suites**

```bash
source .venv/bin/activate
PYTHONPATH=finance-mcp pytest \
  finance-mcp/tests/test_browser_system_template_migration_sql.py \
  finance-mcp/tests/test_browser_system_template_manifest.py \
  finance-mcp/tests/test_browser_system_template_service.py \
  finance-mcp/tests/test_browser_system_template_repository.py \
  finance-mcp/tests/test_browser_system_template_tools.py \
  finance-mcp/tests/test_browser_verification_no_publish.py \
  finance-mcp/tests/test_browser_playbook_source_less_registration.py \
  finance-mcp/tests/test_browser_dispatcher.py \
  finance-mcp/tests/test_scheduler_collection_plans.py -v

PYTHONPATH=finance-agents/data-agent pytest \
  finance-agents/data-agent/tests/test_browser_collection_template_api.py \
  finance-agents/data-agent/tests/test_browser_playbook_registration_api.py \
  finance-agents/data-agent/tests/test_browser_agent_gateway.py \
  finance-agents/data-agent/tests/test_browser_handoff_gateway.py \
  finance-agents/data-agent/tests/test_handoff_ws_endpoint.py -v

PYTHONPATH=finance-cron pytest finance-cron/tests/test_scheduler_service.py -v
```

Expected: PASS.

- [ ] **Step 3: Run frontend suite and service health checks**

```bash
cd finance-web
npm run test:components
npm run build
npm run lint
cd /Users/kevin/workspace/financial-ai
./START_ALL_SERVICES.sh
curl -fsS http://localhost:8100/health
curl -fsS http://localhost:3335/health
curl -fsS http://localhost:5173
```

Expected: PASS and all endpoints healthy.

- [ ] **Step 4: Perform browser UAT at `http://localhost:5173`**

Verify all of the following:

1. `新增浏览器采集` has no Playbook JSON editor.
2. The dropdown contains only the ten published template families.
3. `万游` plus `拼多多订单` generates `万游拼多多订单`.
4. The order default shows 15-day lookback; a bill template shows one day.
5. Changing a modified policy prompts before replacing values.
6. A channel is required and its change clears the selected assistant.
7. The assistant is selected from real directory candidates and creation starts real verification.
8. If captcha appears, the selected assistant receives the existing handoff link and resumes the same Job.
9. The verification Job publishes no formal records or capture-file rows.
10. A legacy task still lists, edits policy, runs, and uses fallback handoff without a task-config row.

- [ ] **Step 5: Verify persistence and secret boundaries with read-only SQL**

```sql
SELECT template_key, version, status
FROM browser_collection_system_templates
ORDER BY platform_code, business_type;

SELECT shop_name, template_key, template_version,
       handoff_channel_config_id,
       handoff_owner->>'identifier' AS handoff_owner_id,
       policy_snapshot->>'lookback_days' AS lookback_days,
       playbook_snapshot::text ILIKE '%THE-UAT-PLAINTEXT-PASSWORD%' AS playbook_has_plaintext_secret,
       template_snapshot::text ILIKE '%THE-UAT-PLAINTEXT-PASSWORD%' AS template_has_plaintext_secret
FROM browser_collection_task_configs
WHERE shop_name = '万游';
```

Replace `THE-UAT-PLAINTEXT-PASSWORD` with the exact temporary password used for this UAT query.
Expected: ten templates, correct lineage/assistant/policy, and both secret checks `false`.

- [ ] **Step 6: Prove existing tasks were not rewritten**

Compare pre/post ids and counts for active `playbooks` and `shop_runtime_bindings`. Only the UAT task may add rows; no pre-existing Playbook body, version, profile, or credential reference may change.

- [ ] **Step 7: Inspect final diff and commit only UAT fixes**

```bash
git status --short
git diff --check
git log --oneline -12
```

Do not include the unrelated existing changes under `finance-agents/enterprise_ai_assistant`. If UAT required corrections, stage only browser-template feature files and commit:

```bash
git add <browser-template correction files only>
git commit -m "fix: harden browser template creation UAT"
```

---

## Production Rollout

1. Deploy schema and backend code before seeding published templates.
2. Run the seed command with `--dry-run` against production and review ten keys and hashes.
3. Run `--commit`; never derive a production template dynamically from one customer task.
4. Enable the new frontend after template query and registration health checks pass.
5. Create one controlled canary task per platform.
6. Confirm task-level captcha delivery while keeping legacy environment fallback.
7. Observe verification, handoff, and scheduled collection for one business day.
8. Roll back frontend/API exposure and deprecate template versions if necessary; never delete template rows or rewrite created task snapshots.
