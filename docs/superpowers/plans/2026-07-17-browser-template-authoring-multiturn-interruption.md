# Browser Template Authoring Multiturn Interruption Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make browser template authoring interruptible and semantically correct across multiple user messages, then prove the generated Playbook can replay with the authoring account and a different account/Profile.

**Architecture:** Keep browser ownership in `BrowserTemplateAuthoringCoordinator`, but separate browser lifetime from each Claude runtime generation. A new user message invalidates and cancels the active generation, preserves the `AuthoringBrowserSession`, and starts a resumed Claude generation with an explicit chronological correction prompt. Generation checks discard late events, while the existing single-thread Playwright executor prevents concurrent page actions.

**Tech Stack:** Python 3, asyncio, Claude Agent SDK adapter, Playwright browser-agent tools, pytest/pytest-asyncio, React, TypeScript, Vitest.

---

## File Structure

- Modify `finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py`: own message history, generation lifecycle, interruption, prompt construction, and stale-event filtering.
- Modify `finance-agents/browser-agent/tests/test_authoring_coordinator.py`: deterministic async runtime tests for interruption, corrections, stale events, and browser preservation.
- Modify `finance-web/tests/components/browser-template-authoring-workspace.spec.tsx`: prove correction input remains usable while the session is actively exploring.
- Create `finance-agents/browser-agent/tests/test_authoring_multiturn_playbook_validation.py`: fixture-backed two-account validation contract covering account-independent selectors and credential-free Playbook output.
- Verify `finance-agents/browser-agent/finance_browser_agent/authoring/runtime.py`: no production change unless cancellation tests expose an SDK disconnect leak.

### Task 1: Add Failing Coordinator Interruption Tests

**Files:**
- Modify: `finance-agents/browser-agent/tests/test_authoring_coordinator.py`
- Test: `finance-agents/browser-agent/tests/test_authoring_coordinator.py`

- [ ] **Step 1: Add a controllable runtime test double**

Add a runtime whose first generation waits until cancelled and whose later generations finish deterministically:

```python
import asyncio
from collections.abc import AsyncIterator

from finance_browser_agent.authoring.runtime import RuntimeRequest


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
```

- [ ] **Step 2: Test interruption and browser preservation**

Add `test_user_message_interrupts_active_runtime_and_preserves_browser_session`:

```python
runtime = InterruptibleRuntime()
session = FakeSession()
coordinator = BrowserTemplateAuthoringCoordinator(
    send_event=send,
    runtime=runtime,
    session_factory=lambda **_kwargs: session,
    settings=AuthoringRuntimeSettings(True, "claude", "deepseek-v4-pro", 80, 30),
    enabled=True,
)
await coordinator.handle_event(start_event)
await asyncio.wait_for(runtime.started.wait(), timeout=1)
await coordinator.handle_event({
    "event": "authoring_user_message",
    "session_id": "s-interrupt",
    "message": "不是阿里云发票，只要电子发票邮件即可",
})
await coordinator.wait("s-interrupt")

assert runtime.cancelled_generations == [0]
assert len(runtime.requests) == 2
assert runtime.requests[1].resume_session_id == "provider-1"
assert session.closed is False
assert not any(
    item.get("error") == "authoring session is already running" for item in sent
)
assert not any(item.get("text") == "旧运行迟到消息" for item in sent)
```

- [ ] **Step 3: Test chronological correction semantics**

Add a test that starts with “打开邮箱并下载第五封邮件的附件”, sends “找到最新的一封电子发票有关的邮件，下载附件吧”, then sends “不是阿里云发票，只要电子发票邮件即可”. Assert the final request goal contains all three messages in order, states that the latest message overrides conflicting inference, includes “不得继续使用阿里云”, and requires `observe_page` before continuing.

- [ ] **Step 4: Run tests to verify current behavior fails**

Run:

```bash
cd finance-agents/browser-agent
../../.venv/bin/python -m pytest tests/test_authoring_coordinator.py -q
```

Expected: the new interruption test fails because `_continue` emits `authoring session is already running`, and the chronological prompt test fails because `current_goal` only contains the latest message.

- [ ] **Step 5: Commit failing tests**

```bash
git add finance-agents/browser-agent/tests/test_authoring_coordinator.py
git commit -m "test: cover authoring runtime corrections"
```

### Task 2: Implement Generation-Based Runtime Interruption

**Files:**
- Modify: `finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py`
- Test: `finance-agents/browser-agent/tests/test_authoring_coordinator.py`

- [ ] **Step 1: Extend authoring state**

Add these fields to `_AuthoringState`:

```python
user_messages: list[str] = field(default_factory=list)
run_generation: int = 0
restart_task: asyncio.Task[None] | None = None
restart_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
```

The browser session and executor remain state-level resources and are not recreated when a runtime generation is interrupted.

- [ ] **Step 2: Add a continuation prompt builder**

Add a pure helper near `_SYSTEM_PROMPT`:

```python
def _build_multiturn_goal(state: _AuthoringState) -> str:
    lines = [f"原始目标：{state.original_goal}"]
    for index, message in enumerate(state.user_messages, start=1):
        lines.append(f"用户补充 {index}：{message}")
    latest_label = f"用户补充 {len(state.user_messages)}" if state.user_messages else "原始目标"
    lines.extend([
        "",
        f"{latest_label} 是当前最高优先级指令，覆盖所有与其冲突的旧理解和 Agent 推断。",
        "不得引入用户未明确提出、且当前页面证据不能唯一证明的品牌、平台、组织或实体。",
        "如果历史推断包含用户已经否定的实体，必须放弃该推断，不得继续据此操作。",
        "保留当前浏览器页面状态。继续前必须先调用 observe_page，再决定下一步。",
        "如果仍有多个合理解释且页面证据不足，停止操作并向用户询问，不得猜测。",
    ])
    return "\n".join(lines)
```

Update `_SYSTEM_PROMPT` with the same no-unjustified-narrowing rule so it also applies to the first generation.

- [ ] **Step 3: Pass generation into runtime execution**

Change signatures to:

```python
async def _run_runtime(self, state: _AuthoringState, generation: int) -> None:
async def _handle_runtime_event(
    self,
    state: _AuthoringState,
    runtime_event: dict[str, Any],
    generation: int,
) -> None:
```

At the start of `_handle_runtime_event`, return when `generation != state.run_generation`. Before emitting the final `paused` status, repeat the same generation check. The initial `_open_and_run` call uses the current `state.run_generation`.

- [ ] **Step 4: Replace the already-running rejection with restart scheduling**

For user messages:

```python
message = str(event.get("message") or event.get("natural_language_goal") or "").strip()
if not message:
    return
state.user_messages.append(message)
state.current_goal = _build_multiturn_goal(state)
state.run_generation += 1
if not state.ready.is_set():
    return
if state.active_task and not state.active_task.done():
    state.active_task.cancel()
if state.restart_task is None or state.restart_task.done():
    state.restart_task = asyncio.create_task(self._restart_latest_runtime(state))
```

Implement `_restart_latest_runtime` under `state.restart_lock`. It captures the latest generation, waits for the cancelled active task, yields once with `await asyncio.sleep(0)` so newer corrections can update the generation, loops if the generation changed, and otherwise creates `_run_runtime(state, generation)` without closing the browser.

- [ ] **Step 5: Make pause and cancel stop pending restarts**

Add `_cancel_restart_task(state)` and call it from `_pause`, `cancel`, and `_close_state`. Increment `run_generation` before cancelling an active task so all late events become stale. Do not emit `failed` for `asyncio.CancelledError`.

- [ ] **Step 6: Run coordinator tests**

Run:

```bash
cd finance-agents/browser-agent
../../.venv/bin/python -m pytest tests/test_authoring_coordinator.py -q
```

Expected: all tests pass; the interruption test observes two runtime requests, one provider session, one preserved browser session, and no stale assistant output.

- [ ] **Step 7: Commit implementation**

```bash
git add finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py finance-agents/browser-agent/tests/test_authoring_coordinator.py
git commit -m "feat: interrupt browser authoring with corrections"
```

### Task 3: Protect the Active Correction UX

**Files:**
- Modify: `finance-web/tests/components/browser-template-authoring-workspace.spec.tsx`
- Verify: `finance-web/src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace.tsx`
- Verify: `finance-web/src/components/browserAuthoring/useBrowserAuthoringSession.ts`

- [ ] **Step 1: Add an active-session correction test**

Extend the existing REST message test by sending an active status before typing:

```typescript
act(() => {
  FakeAuthoringWebSocket.latest?.message({ type: 'authoring_status', status: 'exploring' });
});

const input = screen.getByLabelText('给 Agent 发送消息');
expect(input).not.toBeDisabled();
fireEvent.change(input, {
  target: { value: '不是阿里云发票，只要电子发票邮件即可' },
});
fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
```

Assert the REST request is sent while status is `exploring` and the user message appears immediately in the conversation.

- [ ] **Step 2: Run the component test**

Run:

```bash
cd finance-web
npm run test:components -- browser-template-authoring-workspace.spec.tsx
```

Expected: PASS without production frontend changes. If it fails because active status disables input, remove that status-based restriction while preserving terminal-state disabling.

- [ ] **Step 3: Commit UX regression coverage**

```bash
git add finance-web/tests/components/browser-template-authoring-workspace.spec.tsx finance-web/src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace.tsx finance-web/src/components/browserAuthoring/useBrowserAuthoringSession.ts
git commit -m "test: keep authoring corrections available while running"
```

### Task 4: Add Two-Account Playbook Validation Coverage

**Files:**
- Create: `finance-agents/browser-agent/tests/test_authoring_multiturn_playbook_validation.py`
- Verify: `finance-agents/browser-agent/finance_browser_agent/playwright_runner.py`
- Verify: `finance-mcp/browser_playbook/compiler.py`

- [ ] **Step 1: Build a deterministic two-account inbox fixture**

Create a local fixture page with two login identities whose inboxes have different row counts and ordering. Each inbox contains one or more messages marked with semantic text “电子发票”, but no fixed “阿里云” requirement. The latest matching message has a downloadable attachment. Store credentials only in test parameters, never in the Playbook body.

- [ ] **Step 2: Define the account-independent Playbook assertion**

Assert the compiled body:

```python
serialized = json.dumps(playbook_body, ensure_ascii=False)
assert "电子发票" in serialized
assert "阿里云" not in serialized
assert "第五封" not in serialized
assert account_a_password not in serialized
assert account_b_password not in serialized
```

The selection step must use semantic matching plus latest-date ordering, not a fixed row index.

- [ ] **Step 3: Execute the same Playbook for both profiles**

Run `run_playbook_with_playwright` twice with different `runtime_profile_ref`/credential parameters. Assert both runs return `status == "success"`, each produces at least one capture file, and the selected attachment belongs to that account's latest matching electronic-invoice message.

- [ ] **Step 4: Run validation tests**

Run:

```bash
cd finance-agents/browser-agent
../../.venv/bin/python -m pytest tests/test_authoring_multiturn_playbook_validation.py -q
```

Expected: both account runs pass with the exact same Playbook body.

- [ ] **Step 5: Commit fixture validation**

```bash
git add finance-agents/browser-agent/tests/test_authoring_multiturn_playbook_validation.py
git commit -m "test: validate authoring playbook across accounts"
```

### Task 5: Run Full Regression and Live Authoring UAT

**Files:**
- Verify: `finance-agents/browser-agent/finance_browser_agent/authoring/coordinator.py`
- Verify: `finance-agents/data-agent/graphs/browser_authoring/api.py`
- Verify: `finance-web/src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace.tsx`

- [ ] **Step 1: Run browser-agent authoring tests**

```bash
cd finance-agents/browser-agent
../../.venv/bin/python -m pytest tests/test_authoring_coordinator.py tests/test_authoring_runtime.py tests/test_authoring_multiturn_playbook_validation.py -q
```

Expected: PASS.

- [ ] **Step 2: Run data-agent authoring tests**

```bash
cd finance-agents/data-agent
../../.venv/bin/python -m pytest tests/test_browser_authoring_api.py tests/test_browser_authoring_gateway.py tests/test_browser_authoring_vertical_slice.py -q
```

Expected: PASS.

- [ ] **Step 3: Run frontend authoring test**

```bash
cd finance-web
npm run test:components -- browser-template-authoring-workspace.spec.tsx
```

Expected: PASS.

- [ ] **Step 4: Execute the real multi-turn mailbox scenario**

Start local services and create an authoring session. Send, in separate turns:

1. `打开邮箱并下载第五封邮件的附件`;
2. after the Agent asks for clarification, `找到最新的一封电子发票有关的邮件，下载附件吧`;
3. while it is executing, `不是阿里云发票，只要是电子发票邮件即可`.

Evidence required: the second correction interrupts the active generation, no already-running error appears, the same browser page remains open, the Agent re-observes the page, and the downloaded attachment comes from the latest electronic-invoice email without an Alibaba-specific filter.

- [ ] **Step 5: Compile and validate the real Playbook**

Confirm the result candidate, compile the Playbook, run “本账号重放”, then run “抽样验证” with a different mailbox Profile. Both validations must show success in the workbench before publishing.

- [ ] **Step 6: Review secrets and worktree**

Run:

```bash
git diff --check
git status --short
rg -n "19861201|2006zhouhang@163.com" finance-agents finance-web finance-mcp docs
```

Expected: no whitespace errors; only intended files differ; no plaintext mailbox password is present. Existing unrelated edits in `enterprise_ai_assistant` remain untouched.

- [ ] **Step 7: Commit final verification adjustments**

```bash
git add <only files changed by this plan>
git commit -m "fix: complete multiturn browser template authoring"
```

## Self-Review

- Spec coverage: interruption, browser preservation, latest-message precedence, anti-hallucination rule, stale-generation filtering, active frontend correction, deterministic replay, and different-account validation each map to a task.
- Placeholder scan: every implementation and verification step contains concrete code, commands, and expected evidence.
- Type consistency: `run_generation`, `restart_task`, `restart_lock`, `_run_runtime(state, generation)`, and `_handle_runtime_event(..., generation)` use consistent names throughout.
