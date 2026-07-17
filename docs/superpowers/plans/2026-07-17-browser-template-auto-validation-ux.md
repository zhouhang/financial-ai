# Browser Template Automatic Validation UX Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make browser template authoring automatically compile and replay the discovered workflow, retain login credentials only in memory for that replay, hide Playbook/Profile internals, and let the administrator publish after a successful current-account validation.

**Architecture:** Keep natural-language exploration in `browser-agent`, but add an in-memory credential handoff from sensitive `fill` actions to the authoring coordinator. The existing Data Agent routes remain the orchestration boundary: the web client automatically confirms the result candidate, starts the current-session replay, and reacts to persisted validation status. Finance MCP continues to compile, store, and publish Playbooks, but serializes compact JSON and defaults the sampling requirement to zero.

**Tech Stack:** React 18, TypeScript, Vitest, Testing Library, FastAPI, Python 3.12, pytest, Pydantic v2, Playwright, PostgreSQL repository services.

---

## File Map

- `finance-mcp/browser_playbook/authoring_compiler.py`: emit compact Playbook dictionaries without optional `None` fields.
- `finance-mcp/tools/browser_authoring.py`: compact externally supplied drafts before repository persistence.
- `finance-mcp/tests/test_browser_authoring_compiler.py`: protect compiler output from recursive `null` values.
- `finance-mcp/tests/test_browser_authoring_tools.py`: protect the draft-save API from recursive `null` values.
- `finance-agents/browser-agent/finance_browser_agent/authoring/tools.py`: classify sensitive fills, redact traces, and report credentials only to an in-memory callback.
- `finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py`: retain ephemeral login parameters, inject them into replay, clear them at lifecycle boundaries, and emit a user-readable login failure.
- `finance-agents/browser-agent/tests/test_authoring_tools.py`: verify credential capture and non-disclosure.
- `finance-agents/browser-agent/tests/test_authoring_coordinator.py`: verify current-profile replay, credential fallback, cleanup, and validation events.
- `finance-agents/data-agent/services/browser_authoring_gateway.py`: persist validation results correctly and transition successful replay to `ready_to_publish`.
- `finance-agents/data-agent/graphs/browser_authoring/api.py`: keep replay profile selection server-side and accept an empty request body.
- `finance-agents/data-agent/tests/test_browser_authoring_gateway.py`: cover validation persistence and status transitions.
- `finance-agents/data-agent/tests/test_browser_authoring_api.py`: cover profile-free current-account replay dispatch.
- `finance-mcp/browser_playbook/authoring_publish_service.py`: require current-account replay by default while retaining an explicit environment override for sampling.
- `finance-mcp/tests/test_browser_authoring_publish_service.py`: cover default and configured sampling gates.
- `finance-web/src/components/browserAuthoring/api.ts`: expose current-account replay and validation-history calls with no user-managed Profile argument.
- `finance-web/src/components/browserAuthoring/types.ts`: describe the authoring workflow states and validation summaries used by the UI.
- `finance-web/src/components/browserAuthoring/useBrowserAuthoringSession.ts`: make validation events update session state immediately.
- `finance-web/src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace.tsx`: automatically confirm and replay once, remove JSON/Profile controls, and show validation/publish states.
- `finance-web/tests/components/browser-template-authoring-workspace.spec.tsx`: cover the automatic workflow, success, failure, deduplication, and hidden internals.

### Task 1: Serialize Compact Playbooks

**Files:**
- Modify: `finance-mcp/browser_playbook/authoring_compiler.py:275`
- Modify: `finance-mcp/tools/browser_authoring.py:324`
- Test: `finance-mcp/tests/test_browser_authoring_compiler.py`
- Test: `finance-mcp/tests/test_browser_authoring_tools.py`

- [ ] **Step 1: Add a recursive null assertion to compiler tests**

Add this helper and assertion to `finance-mcp/tests/test_browser_authoring_compiler.py`:

```python
def _assert_no_none(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            assert child is not None, f"{key} unexpectedly serialized as null"
            _assert_no_none(child)
    elif isinstance(value, list):
        for child in value:
            _assert_no_none(child)


def test_compile_omits_optional_none_fields() -> None:
    playbook, _summary = compile_playbook(
        session={"natural_language_goal": "下载邮件附件"},
        result_contract={
            "output_mode": "file",
            "title": "邮件附件",
            "replay_steps": [
                {"action": "navigate", "url": "https://mail.example"},
                {"action": "download", "selector": "a:has-text('下载')"},
            ],
        },
        traces=[],
    )

    _assert_no_none(playbook)
```

- [ ] **Step 2: Run the compiler test and verify the new assertion fails**

Run from the repository root:

```bash
.venv/bin/python -m pytest finance-mcp/tests/test_browser_authoring_compiler.py::test_compile_omits_optional_none_fields -v
```

Expected: FAIL because optional Pydantic fields are present with `None` values.

- [ ] **Step 3: Exclude unset optional values from compiler and draft-save output**

Change both serialization sites to:

```python
validated = PlaybookBody.model_validate(body).model_dump(
    mode="json",
    exclude_none=True,
)
```

and:

```python
body = PlaybookBody.model_validate(
    arguments.get("playbook_body") or {}
).model_dump(mode="json", exclude_none=True)
```

- [ ] **Step 4: Add a draft-save regression test**

In `finance-mcp/tests/test_browser_authoring_tools.py`, monkeypatch `repository.save_draft`, call `browser_template_authoring_draft_save` with a valid Playbook containing optional fields, and assert the captured `playbook_body` passes this local helper:

```python
def assert_no_none(value: object) -> None:
    if isinstance(value, dict):
        assert all(child is not None for child in value.values())
        for child in value.values():
            assert_no_none(child)
    elif isinstance(value, list):
        for child in value:
            assert_no_none(child)
```

Use the existing `_super_admin_token(monkeypatch)` and a minimal valid body with `schema_version`, `playbook_id`, `title`, `target`, `params_schema`, `steps`, `output`, `quality_gate`, `accounting_policy`, and `failure_mapping`.

- [ ] **Step 5: Run focused Finance MCP tests**

```bash
.venv/bin/python -m pytest finance-mcp/tests/test_browser_authoring_compiler.py finance-mcp/tests/test_browser_authoring_tools.py -v
```

Expected: PASS.

- [ ] **Step 6: Commit compact serialization**

```bash
git add finance-mcp/browser_playbook/authoring_compiler.py finance-mcp/tools/browser_authoring.py finance-mcp/tests/test_browser_authoring_compiler.py finance-mcp/tests/test_browser_authoring_tools.py
git commit -m "fix: serialize compact browser playbooks"
```

### Task 2: Capture Login Credentials In Memory Without Leaking Them

**Files:**
- Modify: `finance-agents/browser-agent/finance_browser_agent/authoring/tools.py:12-16,76-98,230-265`
- Test: `finance-agents/browser-agent/tests/test_authoring_tools.py:138-176`

- [ ] **Step 1: Write tests for credential capture and trace redaction**

Extend `FakeSession.selector_evidence` so selectors containing `password` return `{"type": "password", "name": "password"}` and selectors containing `email` return `{"type": "text", "name": "email"}`. Add:

```python
async def test_sensitive_fill_reports_ephemeral_credential_but_redacts_trace() -> None:
    credentials = []
    traces = []

    async def record_credential(field: str, value: str) -> None:
        credentials.append((field, value))

    async def record_trace(trace: dict) -> None:
        traces.append(trace)

    server = BrowserActionToolServer(
        session=FakeSession(),
        on_trace=record_trace,
        on_credential=record_credential,
    )

    await server.fill(selector="input[name='email']", value="user@example.com")
    await server.fill(selector="input[name='password']", value="secret-value")

    assert credentials == [
        ("login_username", "user@example.com"),
        ("login_password", "secret-value"),
    ]
    serialized_traces = str(traces)
    assert "user@example.com" not in serialized_traces
    assert "secret-value" not in serialized_traces
```

- [ ] **Step 2: Run the new tool test and verify it fails**

Run from `finance-agents/browser-agent`:

```bash
../../.venv/bin/python -m pytest tests/test_authoring_tools.py::test_sensitive_fill_reports_ephemeral_credential_but_redacts_trace -v
```

Expected: FAIL because `BrowserActionToolServer` does not accept `on_credential`.

- [ ] **Step 3: Add the credential callback type and constructor argument**

In `tools.py`, add:

```python
CredentialCall = Callable[[str, str], Awaitable[None]]
```

Update the constructor:

```python
def __init__(
    self,
    *,
    session: AuthoringBrowserSession,
    run_sync: AsyncCall | None = None,
    on_trace: TraceCall | None = None,
    on_result: ResultCall | None = None,
    on_credential: CredentialCall | None = None,
) -> None:
    self.session = session
    self._run_sync = run_sync or self._default_run_sync
    self._on_trace = on_trace
    self._on_result = on_result
    self._on_credential = on_credential
    self.finished_summary = ""
```

- [ ] **Step 4: Capture only successfully submitted sensitive fills**

In `_execute`, derive `credential_field` before executing, preserve the existing `safe_input` redaction, and invoke the callback only after `execute_action` succeeds:

```python
credential_field = ""
credential_value = ""
if action == "fill":
    field_type = str(evidence.get("type") or "").lower()
    field_name = str(evidence.get("name") or "").lower()
    sensitive = field_type == "password" or any(
        marker in field_name
        for marker in (
            "password", "passwd", "pwd", "username", "account",
            "email", "phone", "mobile",
        )
    )
    if sensitive:
        credential_field = (
            "login_password"
            if field_type == "password" or "pass" in field_name or "pwd" in field_name
            else "login_username"
        )
        credential_value = str(input_data.get("value") or "")
        safe_input.pop("value", None)
        safe_input["sensitive"] = True
        safe_input["credential_field"] = credential_field.removeprefix("login_")

result = await self._run_sync(
    partial(self.session.execute_action, action, **input_data)
)
if credential_field and credential_value and self._on_credential is not None:
    await self._on_credential(credential_field, credential_value)
```

Do not add the callback payload to traces, runtime events, logs, or tool results.

- [ ] **Step 5: Run all authoring tool tests**

```bash
../../.venv/bin/python -m pytest tests/test_authoring_tools.py -v
```

Expected: PASS, including existing email/password redaction tests.

- [ ] **Step 6: Commit in-memory credential capture**

```bash
git add finance-agents/browser-agent/finance_browser_agent/authoring/tools.py finance-agents/browser-agent/tests/test_authoring_tools.py
git commit -m "feat: retain authoring login credentials in memory"
```

### Task 3: Reuse the Authoring Account During Automatic Replay

**Files:**
- Modify: `finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py:47-70,198-213,448-488,540-553`
- Test: `finance-agents/browser-agent/tests/test_authoring_coordinator.py`

- [ ] **Step 1: Add coordinator tests for credential fallback and cleanup**

Monkeypatch `finance_browser_agent.playwright_runner.run_playbook_with_playwright` with a synchronous recorder. Start an authoring session, call the tool server's sensitive fills, then dispatch `authoring_replay`. Assert:

```python
assert replay_jobs[0]["runtime_profile_ref"] == "profile-current"
assert replay_jobs[0]["params"] == {
    "biz_date": "2026-07-17",
    "login_username": "user@example.com",
    "login_password": "secret-value",
}
assert not any("secret-value" in str(event) for event in sent)
assert not any("user@example.com" in str(event) for event in sent)
assert coordinator._states["s-replay"].validation_params == {}
```

Add a second test where no sensitive fills occur. Return a failed runner result with `login action missing resolved username or password`, then assert the emitted validation event uses this public message:

```python
assert validation_event["error_message"] == "登录状态已失效，请重新登录后让 Agent 继续制作模板"
```

Add two more parameterized cases: a selector/page-change failure must emit `页面结构发生变化，模板需要继续修复`; a failed `download` step must emit `文件下载验证失败，请继续修复下载步骤`. None of these events may contain the raw runner stack or Profile path.

- [ ] **Step 2: Run the new coordinator tests and verify they fail**

Run from `finance-agents/browser-agent`:

```bash
../../.venv/bin/python -m pytest tests/test_authoring_coordinator.py -v
```

Expected: FAIL because the state has no credential map and replay only passes `biz_date`.

- [ ] **Step 3: Add ephemeral validation parameters to authoring state**

Add to `_AuthoringState`:

```python
validation_params: dict[str, str] = field(default_factory=dict, repr=False)
```

Add a coordinator helper:

```python
@staticmethod
async def _remember_credential(
    state: _AuthoringState,
    field_name: str,
    value: str,
) -> None:
    if field_name in {"login_username", "login_password"} and value:
        state.validation_params[field_name] = value
```

Wire it into `BrowserActionToolServer`:

```python
on_credential=lambda field_name, value: self._remember_credential(
    state, field_name, value
),
```

- [ ] **Step 4: Pass credentials only to replay and clear them in a `finally` block**

Build params immediately before calling the runner:

```python
params = {
    "biz_date": str(event.get("biz_date") or ""),
    **state.validation_params,
}
```

Wrap runner execution and validation-event construction so cleanup always runs:

```python
try:
    result = await self._call_in_session_thread(
        state,
        lambda: run_playbook_with_playwright({
            "job_id": f"authoring-{validation_type}-{session_id}",
            "shop_id": profile,
            "playbook_id": str(body.get("playbook_id") or "authoring-draft"),
            "playbook_version": "draft",
            "playbook_body": body,
            "params": params,
            "runtime_profile_ref": profile,
        }),
    )
finally:
    state.validation_params.clear()
```

Also call `state.validation_params.clear()` in `_close_state` before shutting down the executor.

- [ ] **Step 5: Normalize the missing-login error before emission**

Add a helper that looks up the failed Playbook step by `failed_step_id` and maps raw failures to business messages:

```python
def _public_validation_error(
    result: dict[str, Any],
    playbook_body: dict[str, Any],
) -> str:
    error_info = result.get("error_info") or {}
    raw_error = str(error_info.get("message") or result.get("fail_reason") or "")
    normalized = raw_error.lower()
    failed_step_id = str(error_info.get("step_id") or "")
    failed_step = next(
        (
            step
            for step in playbook_body.get("steps") or []
            if str(step.get("id") or "") == failed_step_id
        ),
        {},
    )
    if "login action missing resolved username or password" in normalized:
        return "登录状态已失效，请重新登录后让 Agent 继续制作模板"
    if str(failed_step.get("action") or "") == "download" or "download" in normalized:
        return "文件下载验证失败，请继续修复下载步骤"
    if any(marker in normalized for marker in ("selector", "page changed", "page_changed")):
        return "页面结构发生变化，模板需要继续修复"
    return "模板重放验证失败，请继续修复"
```

Emit `_public_validation_error(result, body)` instead of the raw runner failure. Keep `browser_profile_reference` for backend auditing but do not display it in the product UI.

- [ ] **Step 6: Run coordinator and multi-account replay tests**

```bash
../../.venv/bin/python -m pytest tests/test_authoring_coordinator.py tests/test_authoring_multiturn_playbook_validation.py -v
```

Expected: PASS.

- [ ] **Step 7: Commit current-account replay support**

```bash
git add finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py finance-agents/browser-agent/tests/test_authoring_coordinator.py
git commit -m "fix: replay authored templates with session credentials"
```

### Task 4: Persist Validation State and Remove the Default Sampling Gate

**Files:**
- Modify: `finance-agents/data-agent/services/browser_authoring_gateway.py:365-405`
- Modify: `finance-agents/data-agent/graphs/browser_authoring/api.py:53-55,280-304`
- Modify: `finance-mcp/browser_playbook/authoring_publish_service.py:20-42`
- Create: `finance-mcp/tests/test_browser_authoring_publish_service.py`
- Test: `finance-agents/data-agent/tests/test_browser_authoring_gateway.py`
- Test: `finance-agents/data-agent/tests/test_browser_authoring_api.py`

- [ ] **Step 1: Write gateway tests for validation persistence and terminal status**

In `test_browser_authoring_gateway.py`, monkeypatch `browser_authoring_validation_record`, `browser_authoring_session_update`, and `browser_authoring_event_append`. Call `_persist_agent_message` with a successful replay event and assert:

```python
assert recorded_validation["validation_type"] == "replay"
assert recorded_validation["status"] == "success"
assert session_patch == {"status": "ready_to_publish"}
```

Repeat with `status="failed"` and assert `{"status": "draft_ready"}`. This test must also catch the current `summary`-before-assignment defect.

- [ ] **Step 2: Write an API test for replay without a Profile field**

In `test_browser_authoring_api.py`, configure the existing authenticated client and mocked gateway, then call:

```python
response = client.post(
    "/api/browser-template-authoring/sessions/s1/start-replay",
    headers={"Authorization": "Bearer token"},
    json={},
)
```

Assert the gateway payload uses the session's persisted `browser_profile_reference`; when that field is empty, assert it falls back to `session_id`.

- [ ] **Step 3: Run the Data Agent tests and verify they fail**

```bash
.venv/bin/python -m pytest finance-agents/data-agent/tests/test_browser_authoring_gateway.py finance-agents/data-agent/tests/test_browser_authoring_api.py -v
```

Expected: FAIL because successful validation stays `validating`, and the validation branch references `summary` before assignment.

- [ ] **Step 4: Fix validation summary construction and status transitions**

Move summary construction before special branches:

```python
summary = _pick_summary(msg_type, msg)
if msg_type == "authoring_trace":
    trace = msg.get("trace")
    if isinstance(trace, dict):
        await browser_authoring_trace_append(token, session_id, trace)
    return
if msg_type == "authoring_validation_result":
    await browser_authoring_validation_record(token, session_id, summary)
    next_status = (
        "ready_to_publish"
        if summary.get("status") == "success"
        else "draft_ready"
    )
    await browser_authoring_session_update(
        token, session_id, {"status": next_status}
    )
    return
```

Keep `ValidationBody.browser_profile_reference` as an optional backward-compatible field, but the web client will stop sending it.

- [ ] **Step 5: Write publish-service tests before changing the default**

Create `finance-mcp/tests/test_browser_authoring_publish_service.py` with a fake connection/cursor that supplies one session, one draft, one successful replay, zero samples, the next version, and the inserted template. Add two tests:

```python
def test_publish_requires_only_replay_by_default(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", raising=False)
    template = publish_session(session_id="s1", created_by="admin-1")
    assert template["verification_result"]["replay"] is True


def test_publish_honors_explicit_sample_requirement(monkeypatch) -> None:
    monkeypatch.setenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", "2")
    with pytest.raises(ValueError, match="至少需要 2 个抽样 Profile"):
        publish_session(session_id="s1", created_by="admin-1")
```

Use `monkeypatch.setattr(authoring_publish_service.auth_db, "get_conn", fake_get_conn)` and follow the cursor test-double pattern already used in Finance MCP repository/service tests.

- [ ] **Step 6: Change the sampling default to zero**

Use:

```python
required_samples = max(
    0,
    int(os.getenv("BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT", "0") or "0"),
)
```

Keep the explicit positive environment-variable behavior unchanged.

- [ ] **Step 7: Run backend orchestration and publishing tests**

```bash
.venv/bin/python -m pytest finance-agents/data-agent/tests/test_browser_authoring_gateway.py finance-agents/data-agent/tests/test_browser_authoring_api.py finance-mcp/tests/test_browser_authoring_publish_service.py -v
```

Expected: PASS.

- [ ] **Step 8: Commit validation lifecycle changes**

```bash
git add finance-agents/data-agent/services/browser_authoring_gateway.py finance-agents/data-agent/graphs/browser_authoring/api.py finance-agents/data-agent/tests/test_browser_authoring_gateway.py finance-agents/data-agent/tests/test_browser_authoring_api.py finance-mcp/browser_playbook/authoring_publish_service.py finance-mcp/tests/test_browser_authoring_publish_service.py
git commit -m "feat: validate browser templates before publish"
```

### Task 5: Automatically Confirm and Replay in the Workbench

**Files:**
- Modify: `finance-web/src/components/browserAuthoring/api.ts:72-105`
- Modify: `finance-web/src/components/browserAuthoring/types.ts`
- Modify: `finance-web/src/components/browserAuthoring/useBrowserAuthoringSession.ts:45-220`
- Modify: `finance-web/src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace.tsx:65-165,425-470`
- Test: `finance-web/tests/components/browser-template-authoring-workspace.spec.tsx`

- [ ] **Step 1: Add an automatic-confirm-and-replay component test**

Use a URL-aware fetch mock that returns the existing session response for creation, `{draft: {id: "d1"}}` for `confirm-result`, and `{status: "validating"}` for `start-replay`. After sending a `result_candidate` WebSocket event, assert:

```typescript
await waitFor(() => {
  expect(fetch).toHaveBeenCalledWith(
    '/api/browser-template-authoring/sessions/s1/confirm-result',
    expect.objectContaining({ method: 'POST' }),
  );
  expect(fetch).toHaveBeenCalledWith(
    '/api/browser-template-authoring/sessions/s1/start-replay',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({}) }),
  );
});

expect(screen.queryByText('确认采集结果')).not.toBeInTheDocument();
expect(screen.queryByText('Playbook 草稿')).not.toBeInTheDocument();
expect(screen.queryByPlaceholderText('抽样任务 Profile')).not.toBeInTheDocument();
```

Return a draft response containing only test-facing metadata such as `playbook_body.title: "163 邮箱附件"` and `generation_summary.summary: "打开第五封邮件并下载附件"`; later success assertions must verify those two business strings are visible without rendering the full object.

- [ ] **Step 2: Add deduplication and success-state tests**

Send the same `result_candidate` twice and assert `confirm-result` and `start-replay` are each called once. Then send:

```typescript
socket?.message({
  type: 'authoring_validation_result',
  validation_type: 'replay',
  browser_profile_reference: 'private-profile-id',
  status: 'success',
  result_summary: { capture_file_count: 1 },
});
socket?.message({ type: 'authoring_status', status: 'ready_to_publish' });
```

Assert the UI shows `模板验证通过` and an enabled `发布模板` button, but never renders `private-profile-id`.

Unmount and remount with a session already in `ready_to_publish`, mock `GET /validations` with one successful replay, and assert the publish state is restored without another `confirm-result` or `start-replay` request.

- [ ] **Step 3: Add a failure-state test**

Send a failed replay event with `error_message: "登录状态已失效，请重新登录后让 Agent 继续制作模板"`. Assert the workbench shows that message, keeps the conversation input usable, shows `继续修复`, and does not show `发布模板`.

- [ ] **Step 4: Run the component test and verify it fails**

Run from `finance-web`:

```bash
npm run test:components -- browser-template-authoring-workspace.spec.tsx
```

Expected: FAIL because the existing UI waits for manual confirmation and exposes Playbook/Profile controls.

- [ ] **Step 5: Simplify the validation API**

Replace the public frontend replay function with:

```typescript
export async function startBrowserAuthoringReplay(
  authToken: string,
  sessionId: string,
): Promise<Record<string, unknown>> {
  const response = await fetch(
    `/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}/start-replay`,
    {
      method: 'POST',
      headers: headers(authToken),
      body: JSON.stringify({}),
    },
  );
  return readResponse<Record<string, unknown>>(
    response,
    '启动模板验证失败',
  );
}
```

Add validation-history hydration:

```typescript
export async function getBrowserAuthoringValidations(
  authToken: string,
  sessionId: string,
): Promise<BrowserAuthoringValidation[]> {
  const response = await fetch(
    `/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}/validations`,
    { headers: headers(authToken) },
  );
  const payload = await readResponse<{ validations?: BrowserAuthoringValidation[] }>(
    response,
    '读取模板验证结果失败',
  );
  return payload.validations || [];
}
```

Import `BrowserAuthoringValidation` as a type. Remove `validationType` and `browserProfileReference` from the workbench call path. Leave the backend sampling route available for internal tooling.

- [ ] **Step 6: Make validation events update local session status**

In `useBrowserAuthoringSession.ts`, when receiving a replay result, append the validation and update the current session:

```typescript
const succeeded = payload.status === 'success';
setSession((current) =>
  current
    ? {
        ...current,
        status: succeeded ? 'ready_to_publish' : 'draft_ready',
      }
    : current,
);
```

This gives immediate UI feedback while the persisted `authoring_status` event remains authoritative after reconnect.

Expose a `replaceValidations(items)` callback from the hook, or move validation hydration into the hook, so the workspace can load `GET /validations` when it opens and after a WebSocket reconnect. Deduplicate validation records by `validation_type`, `browser_profile_reference`, `status`, and `failed_step_id` before storing them.

- [ ] **Step 7: Replace manual modal state with idempotent automatic orchestration**

Remove `confirmingResult`, `draft`, `sampleProfile`, and `validationBusy`. Add:

```typescript
type WorkflowStage =
  | 'generating'
  | 'validating'
  | 'validation_failed'
  | 'ready_to_publish'
  | 'publishing'
  | 'published';

const [workflowStage, setWorkflowStage] = useState<WorkflowStage>('generating');
const [templateSummary, setTemplateSummary] = useState({
  title: '',
  action: '',
});
const processedCandidateRef = useRef('');
```

Add an effect:

```typescript
useEffect(() => {
  const sessionId = created?.session.id;
  const candidate = authoring.resultCandidate;
  if (!sessionId || !candidate) return;
  const candidateKey = `${sessionId}:${JSON.stringify(candidate)}`;
  if (processedCandidateRef.current === candidateKey) return;

  processedCandidateRef.current = candidateKey;
  setWorkflowStage('validating');
  setActionError('');

  void (async () => {
    try {
      const response = await confirmBrowserAuthoringResult(
        authToken,
        sessionId,
        candidate,
      );
      const draft = response.draft as Record<string, unknown> | undefined;
      const body = draft?.playbook_body as Record<string, unknown> | undefined;
      const generation = draft?.generation_summary as Record<string, unknown> | undefined;
      setTemplateSummary({
        title: String(body?.title || '浏览器采集模板'),
        action: String(generation?.summary || candidate.summary || ''),
      });
      await startBrowserAuthoringReplay(authToken, sessionId);
    } catch (error) {
      setWorkflowStage('validation_failed');
      setActionError(
        error instanceof Error ? error.message : '模板验证启动失败'
      );
    }
  })();
}, [authToken, authoring.resultCandidate, created?.session.id]);
```

Add a second effect that derives `workflowStage` from the latest replay validation and `sessionStatus`. Add a hydration effect that calls `getBrowserAuthoringValidations` for existing sessions and after reconnection, then restores `validation_failed` or `ready_to_publish` without restarting completed actions. Do not automatically retry a failed candidate; a genuinely different Agent result candidate starts a new cycle.

- [ ] **Step 8: Replace JSON/Profile modals with a compact business status panel**

Render an unframed status area in the workbench:

```tsx
{workflowStage === 'validating' && (
  <div role="status" className="border-t border-border px-4 py-3 text-sm">
    正在自动重放并验证模板
  </div>
)}
{workflowStage === 'validation_failed' && (
  <div role="alert" className="border-t border-red-200 px-4 py-3">
    <p className="text-sm text-red-600">
      {latestReplayValidation?.error_message || actionError || '模板验证失败'}
    </p>
    <button type="button" onClick={() => messageInputRef.current?.focus()}>
      继续修复
    </button>
  </div>
)}
{workflowStage === 'ready_to_publish' && (
  <div className="border-t border-emerald-200 px-4 py-3">
    <p className="text-sm font-medium">{templateSummary.title}</p>
    {templateSummary.action && (
      <p className="mt-1 text-sm text-text-secondary">{templateSummary.action}</p>
    )}
    <p className="text-sm text-emerald-700">模板验证通过</p>
    <button type="button" onClick={() => void publishTemplate()}>
      发布模板
    </button>
  </div>
)}
```

Use existing button classes and add `messageInputRef` to the current textarea. Never render `resultCandidate`, `draft.playbook_body`, `browser_profile_reference`, or sampling controls.

- [ ] **Step 9: Run component tests and TypeScript build**

```bash
npm run test:components -- browser-template-authoring-workspace.spec.tsx
npm run build
```

Expected: both commands PASS.

- [ ] **Step 10: Commit the automatic workbench flow**

```bash
git add finance-web/src/components/browserAuthoring/api.ts finance-web/src/components/browserAuthoring/types.ts finance-web/src/components/browserAuthoring/useBrowserAuthoringSession.ts finance-web/src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace.tsx finance-web/tests/components/browser-template-authoring-workspace.spec.tsx
git commit -m "feat: automate browser template validation"
```

### Task 6: Run Cross-Service Regression Tests

**Files:**
- Test only; no planned production changes.

- [ ] **Step 1: Run Finance MCP authoring and schema suites**

```bash
.venv/bin/python -m pytest finance-mcp/tests/test_browser_authoring_compiler.py finance-mcp/tests/test_browser_authoring_tools.py finance-mcp/tests/test_browser_authoring_publish_service.py finance-mcp/tests/test_browser_playbook_schema.py -v
```

Expected: PASS.

- [ ] **Step 2: Run Browser Agent authoring suites**

Run from `finance-agents/browser-agent`:

```bash
../../.venv/bin/python -m pytest tests/test_authoring_tools.py tests/test_authoring_coordinator.py tests/test_authoring_multiturn_playbook_validation.py tests/test_authoring_runtime.py tests/test_authoring_browser_session.py -v
```

Expected: PASS.

- [ ] **Step 3: Run Data Agent authoring suites**

```bash
.venv/bin/python -m pytest finance-agents/data-agent/tests/test_browser_authoring_api.py finance-agents/data-agent/tests/test_browser_authoring_gateway.py finance-agents/data-agent/tests/test_browser_authoring_vertical_slice.py finance-agents/data-agent/tests/test_browser_authoring_ws_endpoint.py -v
```

Expected: PASS.

- [ ] **Step 4: Run the complete frontend component suite**

Run from `finance-web`:

```bash
npm run test:components
npm run build
```

Expected: PASS.

- [ ] **Step 5: Check the final diff for secret or Profile exposure**

```bash
git diff --check
rg -n "sampleProfile|抽样任务 Profile|JSON.stringify\(draft|JSON.stringify\(authoring\.resultCandidate" finance-web/src/components/browserAuthoring
rg -n "login_password|login_username" finance-agents/browser-agent/finance_browser_agent/authoring
```

Expected: `git diff --check` has no output; the frontend search has no matches; credential names appear only in Playbook parameter wiring and in-memory handling, with no credential values emitted or logged.

- [ ] **Step 6: Commit any test-only corrections made during regression**

If regression testing required a correction, stage only files belonging to this feature and commit:

```bash
git add finance-mcp finance-agents/browser-agent finance-agents/data-agent finance-web
git commit -m "test: cover automatic browser template validation"
```

If no correction was required, do not create an empty commit.

### Task 7: Manual End-to-End Acceptance

**Files:**
- No source changes expected.

- [ ] **Step 1: Restart the affected local services with the repository's existing startup scripts**

Run the established service launcher and verify the Browser Agent, Data Agent API, Finance MCP, and Finance Web processes are listening on their configured ports. Do not introduce a second startup mechanism.

- [ ] **Step 2: Create the mailbox template through the product UI**

Use a fresh authoring session with a natural-language instruction equivalent to:

```text
打开 mail.163.com，使用我提供的账号和密码登录，打开收件箱第五封邮件，下载附件
```

Expected: the Agent performs the operation, the UI automatically changes to “正在自动重放并验证模板”, and no result-contract or Playbook JSON modal appears.

- [ ] **Step 3: Verify login replay behavior**

Allow the automatic replay to run first with the retained browser profile. Repeat once after clearing the site's login state within the same authoring lifecycle.

Expected: replay succeeds through in-memory `login_username` and `login_password`; neither value appears in the UI, persisted event summaries, application logs, Playbook JSON, or API responses.

- [ ] **Step 4: Verify failure recovery**

Create a session where login state is unavailable and no credentials were entered through Agent-controlled sensitive fields.

Expected: the UI shows “登录状态已失效，请重新登录后让 Agent 继续制作模板”, offers “继续修复”, keeps the natural-language input enabled, and does not expose a stack trace, failed step ID, Profile identifier, or publish button.

- [ ] **Step 5: Publish and verify template availability**

After a successful replay, click `发布模板`.

Expected: publishing succeeds without any sampling Profile, the success view appears, and the new template is available in the template selector for creating a browser collection task.

- [ ] **Step 6: Record acceptance evidence in the implementation handoff**

Report the tested session ID, replay result, published template key/version, test commands, and any residual environment-specific risks. Do not include usernames, passwords, cookies, tokens, or browser Profile paths.
