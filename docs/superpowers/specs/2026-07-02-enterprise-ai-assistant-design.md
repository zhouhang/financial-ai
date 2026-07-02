# Enterprise AI Assistant Design

Date: 2026-07-02

## Summary

Build `enterprise_ai_assistant` as Tally's independent enterprise chat assistant
under `finance-agents/enterprise_ai_assistant`. The assistant is the primary
natural-language business analysis entry for enterprise users. It does not route
through `data-agent` in V1.

The first market-validation version uses Claude Agent SDK with DeepSeek's
official Anthropic-compatible endpoint. The assistant can inspect the current
company's read-only business data, write SQL/Python analysis scripts in an
isolated session workspace, run those scripts, and stream friendly execution
stages back to the web chat.

This design intentionally prioritizes speed and flexibility over the previous
controlled-query-first architecture. It keeps the engineering surface small
enough for a fast validation release while preserving hard company data
isolation at the database and session boundary.

## Goals

1. Provide a first-class enterprise AI chat entry in `finance-web` for business
   owners, managers, and finance users.
2. Let users ask flexible business questions such as revenue, refunds, platform
   fees, cost, gross profit, net profit, trend changes, top contributors, and
   follow-up drilldowns.
3. Place the assistant service under `finance-agents/enterprise_ai_assistant`
   as an independent service, not as a `data-agent` subgraph.
4. Use one runtime path in V1: Claude Agent SDK + DeepSeek Anthropic endpoint.
5. Stream the agent's execution process to the UI with product-friendly stages.
6. Support follow-up questions and next-day resume by persisting provider
   session id, conversation history, summaries, scripts, results, and artifacts.
7. Enforce that the assistant can only analyze the current company data.
8. Make missing metrics or dimensions explicit in the answer and explain what
   data finance/admin must supplement.

## Non-Goals

1. Do not build CLI fallback in V1.
2. Do not use `data-agent` as the main execution path for enterprise AI chat.
3. Do not implement the heavy controlled Query IR/compiler/sandbox architecture
   in this V1.
4. Do not start a nested Docker sandbox per question or per session.
5. Do not expose Anthropic server-side MCP, server-side code execution, or
   container upload features as product dependencies.
6. Do not make this feature specific to Fuyou or any e-commerce-only customer.
   Customer-specific data can be used for validation, but code and prompts must
   stay enterprise-generic.

## Final Direction

Selected approach:

```text
finance-web
  -> enterprise_ai_assistant service
      -> Claude Agent SDK
      -> DeepSeek Anthropic-compatible endpoint
      -> current-company read-only PostgreSQL views/functions
      -> session HOME/work_dir
      -> streamed process events
      -> persisted answers, scripts, results, and traces

finance-mcp / PostgreSQL
  -> authentication and company identity
  -> database migrations and read-only analysis views
  -> optional business metadata APIs

data-agent
  -> remains available for existing reconciliation/data-prep workflows
  -> not in the enterprise AI assistant main path
```

Alternatives considered and rejected for V1:

- **data-agent LangGraph subgraph**: keeps the old architecture, but does not
  match the goal of making the enterprise assistant the main chat entry.
- **Claude CLI fallback**: useful later, but adds runtime branching before the
  SDK path has been validated.
- **per-run Docker sandbox**: stronger isolation, but introduces startup cost,
  Docker-in-Docker risk in ECS deployments, and unnecessary complexity for the
  first market-validation release.

## Runtime Choice

V1 uses:

- Package: `@anthropic-ai/claude-agent-sdk`
- Provider: DeepSeek
- Protocol: Anthropic-compatible API
- Base URL: `https://api.deepseek.com/anthropic`
- Primary model: `deepseek-v4-pro[1m]`
- Subagent/lightweight model: `deepseek-v4-flash`

DeepSeek official documentation states that its Anthropic-compatible endpoint is
`https://api.deepseek.com/anthropic` and documents Claude Code integration with
Anthropic environment variables:

- https://api-docs.deepseek.com/guides/anthropic_api
- https://api-docs.deepseek.com/quick_start/agent_integrations/claude_code

DeepSeek's Anthropic compatibility is sufficient for a local agent that writes
files and runs local commands. V1 must not depend on Anthropic-hosted
`mcp_servers`, `code_execution_tool_result`, or `container_upload`, because
those features are not part of the required local execution path.

## Service Placement

Add a new top-level service directory:

```text
finance-agents/
  enterprise_ai_assistant/
    package.json
    src/
      server.ts
      config.ts
      auth.ts
      sessions/
      runtime/
      db/
      events/
      prompts/
      artifacts/
    tests/
```

The service is independent from `finance-agents/data-agent`. It may share
repository conventions, environment loading, logging style, and deployment
scripts, but it should not import `data-agent` internals.

The first implementation should be TypeScript/Node because the selected SDK is
an npm package. Python services can call this service over HTTP.

Suggested local port:

```text
enterprise_ai_assistant: http://localhost:8200
```

## Environment Configuration

Use feature-specific variables. Do not set global `ANTHROPIC_*` variables in the
root `.env` as the product configuration, because those can affect other Claude
or Anthropic calls on the same machine.

```dotenv
ENTERPRISE_AI_ENABLED=true
ENTERPRISE_AI_PROVIDER=deepseek
ENTERPRISE_AI_API_PROTOCOL=anthropic
ENTERPRISE_AI_BASE_URL=https://api.deepseek.com/anthropic
ENTERPRISE_AI_API_KEY=
ENTERPRISE_AI_MODEL=deepseek-v4-pro[1m]
ENTERPRISE_AI_DEFAULT_OPUS_MODEL=deepseek-v4-pro[1m]
ENTERPRISE_AI_DEFAULT_SONNET_MODEL=deepseek-v4-pro[1m]
ENTERPRISE_AI_DEFAULT_HAIKU_MODEL=deepseek-v4-flash
ENTERPRISE_AI_SUBAGENT_MODEL=deepseek-v4-flash
ENTERPRISE_AI_EFFORT_LEVEL=max
ENTERPRISE_AI_WORK_ROOT=/var/lib/tally/enterprise-ai
ENTERPRISE_AI_SESSION_TTL_MINUTES=30
ENTERPRISE_AI_MAX_SESSION_LIFETIME_HOURS=24
ENTERPRISE_AI_MAX_TURNS=20
ENTERPRISE_AI_TIMEOUT_SECONDS=600
ENTERPRISE_AI_DB_STATEMENT_TIMEOUT_MS=60000
ENTERPRISE_AI_MAX_RESULT_ROWS=5000
```

If `ENTERPRISE_AI_API_KEY` is empty, the service may reuse `DEEPSEEK_API_KEY`.
This keeps local configuration simple while keeping the enterprise assistant's
Anthropic-compatible endpoint separate from the existing OpenAI-compatible
DeepSeek configuration.

At runtime, the service maps `ENTERPRISE_AI_*` into the SDK process environment:

```text
ANTHROPIC_BASE_URL      <- ENTERPRISE_AI_BASE_URL
ANTHROPIC_API_KEY       <- ENTERPRISE_AI_API_KEY or DEEPSEEK_API_KEY
ANTHROPIC_AUTH_TOKEN    <- ENTERPRISE_AI_API_KEY or DEEPSEEK_API_KEY
ANTHROPIC_MODEL         <- ENTERPRISE_AI_MODEL
ANTHROPIC_DEFAULT_*     <- ENTERPRISE_AI_DEFAULT_* variables
CLAUDE_CODE_SUBAGENT_MODEL <- ENTERPRISE_AI_SUBAGENT_MODEL
CLAUDE_CODE_EFFORT_LEVEL   <- ENTERPRISE_AI_EFFORT_LEVEL
```

## Chat Entry

`finance-web` should treat the enterprise AI assistant as the main chat target
for business analysis. The UI should not present this as a "boss-only" feature.
Recommended product label:

```text
企业 AI 助手
```

The first visible use case is business-owner natural-language data analysis, but
the architecture should support finance and manager users later.

The chat page sends messages directly to `enterprise_ai_assistant`:

```text
POST /api/enterprise-ai/chat/stream
```

The endpoint streams NDJSON or SSE events. NDJSON is preferred for V1 because it
works with `fetch` streaming and standard Authorization headers.

## Session Model

V1 uses session-level isolation:

```text
one frontend chat_session
  -> one enterprise_ai_session
      -> one provider_session_id
      -> one HOME directory
      -> one work_dir
```

The assistant should not be destroyed after every question. Follow-up questions
reuse the same `enterprise_ai_session`.

Second-day resume works by persisting provider and local session state. It does
not require the agent process to remain alive.

Persist:

- `enterprise_ai_session.id`
- `company_id`
- `user_id`
- `chat_session_id`
- `provider`
- `model`
- `provider_session_id`
- `home_dir`
- `work_dir`
- `session_summary`
- conversation messages
- scripts written by the agent
- SQL statements executed by the agent
- result JSON
- final answers
- trace events

If the process is still warm, reuse it. If it is gone, start a new SDK process,
restore the same `provider_session_id` when supported, mount the same `HOME` and
`work_dir`, and inject the saved session summary plus recent artifacts.

## Storage

Local development can use a local work root. Production must use a persistent
path such as:

```text
/var/lib/tally/enterprise-ai
```

The ECS/container deployment must mount this path if cross-day resume is
enabled. The service must also persist the important artifacts in PostgreSQL or
the existing storage layer, so a lost work directory does not erase the audit
trail.

Large intermediate files should stay in the session workspace. Final answer
artifacts and compact result files should be persisted.

## Database Tables

Use PostgreSQL as the source of truth. Migrations can follow the existing
project migration path used by `finance-mcp`.

Required logical tables:

### `enterprise_ai_session`

- `id`
- `company_id`
- `user_id`
- `chat_session_id`
- `provider`
- `model`
- `provider_session_id`
- `home_dir`
- `work_dir`
- `title`
- `session_summary`
- `status`
- `created_at`
- `last_used_at`
- `expires_at`

### `enterprise_ai_message`

- `id`
- `session_id`
- `role` (`user`, `assistant`, `system`)
- `content`
- `metadata`
- `created_at`

### `enterprise_ai_run`

- `id`
- `session_id`
- `user_message_id`
- `status`
- `stage`
- `started_at`
- `ended_at`
- `error_code`
- `error_message`
- `token_usage`
- `cost_estimate`

### `enterprise_ai_artifact`

- `id`
- `session_id`
- `run_id`
- `artifact_type` (`script`, `sql`, `result_json`, `answer_md`, `trace`, `file`)
- `storage_ref`
- `content_preview`
- `metadata`
- `created_at`

## Data Access

The assistant must never receive unrestricted production database credentials.
It should receive a read-only, company-scoped access path.

Preferred V1 enforcement:

1. Create an analysis read-only database role.
2. Grant it only `SELECT` on `enterprise_ai` schema views/functions.
3. Do not grant base table privileges.
4. Enforce company isolation in the database layer, not only in prompts.

The analysis views/functions must derive `company_id` from server-side context.
The frontend must never be trusted to provide company scope.

Acceptable company isolation strategies:

- PostgreSQL RLS policies using a server-set `app.company_id`.
- Security-definer functions that require a server-signed session token and
  return only the current company rows.
- Company-scoped views that do not expose base tables and always filter by a
  server-controlled company context.

The service may expose a generated read-only connection string or a small query
helper script to the agent session. The agent should be instructed to aggregate
in SQL first and only load reduced result sets into Python.

## Large Data Strategy

The agent should not pull tens of millions of rows into Python by default.

Prompt and runtime policy:

1. Use SQL aggregation first.
2. Apply explicit time ranges.
3. Use `LIMIT` for inspection queries.
4. Use top-N drilldowns instead of full exports.
5. Use Python/Pandas only after SQL has reduced the result set or when the task
   needs flexible temporary analysis.
6. Save every executed SQL or script as an artifact.

Database runtime policy:

- Set `statement_timeout` for each analysis connection.
- Use read-only transactions.
- Cap result rows returned to the agent.
- Log slow queries.
- Reject write statements.
- Prefer existing rollups/materialized summaries when they are available, but
  do not require every customer to complete a heavy semantic configuration
  before the assistant can answer.

## Agent Workspace

Each session gets:

```text
<ENTERPRISE_AI_WORK_ROOT>/
  <company_id>/
    <session_id>/
      home/
      work/
        question.md
        context.md
        scripts/
        results/
        traces/
```

`HOME` points to the session `home/` directory. This prevents cross-company and
cross-user memory contamination from global Claude/agent state.

The SDK process runs with:

- current working directory = session `work/`
- only the environment variables required for this session
- no project source tree mounted as context unless explicitly needed
- no production admin secrets
- no Docker socket

## Event Stream

The service converts raw SDK events into product-friendly events.

Canonical event types:

```json
{"type":"stage","stage":"understanding","text":"正在理解问题和时间范围"}
{"type":"stage","stage":"planning","text":"正在确定需要的数据和分析步骤"}
{"type":"stage","stage":"querying","text":"正在读取当前公司的只读数据"}
{"type":"stage","stage":"coding","text":"正在生成统计脚本"}
{"type":"stage","stage":"running","text":"正在执行统计并校验关键数字"}
{"type":"stage","stage":"summarizing","text":"正在整理结论、口径和数据缺口"}
{"type":"assistant_delta","text":"..."}
{"type":"artifact","artifact_type":"result_json","artifact_id":"..."}
{"type":"done","answer_id":"...","run_id":"..."}
{"type":"error","code":"...","message":"..."}
```

The UI shows stage events prominently. Raw tool logs are not shown to business
users by default. Admin/debug views can show raw trace events.

## Answer Contract

Every final answer must include:

1. The direct answer.
2. Key numbers and their time range.
3. The data cutoff time.
4. The calculation口径.
5. Missing data or missing dimensions, if any.
6. A short explanation of how the number was calculated.
7. Suggested follow-up questions when useful.

The agent must not invent unavailable data. If a metric or dimension does not
exist, it should say that it is unavailable and explain which data finance/admin
must add.

Key numbers should come from saved SQL/script outputs, not mental arithmetic in
the final message. The final answer should reference the saved `result_json`
artifact internally.

## Prompt Requirements

The system prompt should make these rules explicit:

- You are Tally's enterprise AI assistant.
- Analyze only the current company data.
- Prefer SQL aggregation for large data.
- Write Python/SQL scripts for calculations that involve multiple steps.
- Do not answer key financial numbers without executing a query or script.
- Do not modify data.
- Do not access data outside the current company.
- If a requested metric, dimension, or time range is unavailable, say so and
  describe the required data supplement.
- Include口径, time range, and data cutoff in the final answer.
- Keep business-facing answers concise and decision-oriented.

## Security Boundaries

V1 relies on these hard boundaries:

1. Company identity is derived from authenticated server context.
2. The agent receives only current-company read-only data access.
3. The read-only database role has no write permissions and no base table
   privileges.
4. Each chat session has its own `HOME` and `work_dir`.
5. The SDK process is killed after timeout or session TTL.
6. No Docker socket is available inside the service container.
7. No production admin secrets are injected into the agent process.

Prompt instructions are not considered a security boundary. Database and process
permissions are the security boundary.

## Lifecycle

1. User opens enterprise AI chat.
2. The web app creates or resumes an `enterprise_ai_session`.
3. User sends a question.
4. The service records a user message and creates an `enterprise_ai_run`.
5. The service starts or resumes the SDK runtime for this session.
6. The SDK runtime plans, writes scripts/SQL, runs analysis, and streams events.
7. The service maps SDK events to product stages and streams them to the UI.
8. The service persists final answer, result JSON, scripts, and trace.
9. Follow-up questions reuse the same session.
10. After idle TTL, the process is stopped but the session and artifacts remain.

## Error Handling

Expected errors:

- DeepSeek/Anthropic endpoint unavailable.
- SDK runtime exits unexpectedly.
- Query timeout.
- SQL permission denied.
- Missing table/view/metric.
- Result set too large.
- Session resume unavailable.

Business-facing behavior:

- Show the last completed stage.
- Explain failure in plain language.
- For missing data, say what data is needed.
- For runtime failures, offer retry without losing conversation history.
- Never show raw stack traces to business users.

Admin trace:

- raw SDK event summary
- executed command names
- executed SQL previews
- error code and stderr preview
- timing and token usage

## Frontend Requirements

The first frontend version should provide:

1. A visible `企业 AI 助手` chat entry.
2. Streaming assistant answer text.
3. Friendly execution stages while the agent works.
4. Follow-up conversation in the same session.
5. Display of口径, data cutoff, and missing data notes.
6. Retry for failed runs.
7. Session list/history if practical; otherwise at least preserve current chat.

The UI should not expose internal terms such as Claude, DeepSeek, SDK, SQL, or
script execution to ordinary business users unless in an admin/debug view.

## Deployment

Local development:

```text
finance-web: http://localhost:5173
finance-mcp: http://localhost:3335
enterprise_ai_assistant: http://localhost:8200
```

Production:

- Run `enterprise_ai_assistant` as a separate service container in the ECS
  deployment.
- Mount a persistent work root if cross-day resume is enabled.
- Provide `ENTERPRISE_AI_*` environment variables.
- Restrict database credentials to the read-only analysis role.
- Collect logs through stdout/stderr, consistent with the repository logging
  strategy.

## Validation Scenarios

Use the same scenarios for local and production validation:

1. Ask "这个月利润多少？"
2. Ask "收入、退款、平台费分别是多少？"
3. Follow up "按店铺拆一下。"
4. Follow up "为什么比上个月下降？"
5. Ask for an unavailable metric such as labor allocation cost when it has not
   been connected.
6. Resume the session the next day and ask "继续看退款率最高的商品。"
7. Confirm that another company cannot access this company's rows.

Success criteria:

- The assistant writes and runs SQL/Python when needed.
- Key numbers are backed by saved result artifacts.
- The UI shows meaningful stages during execution.
- Follow-up questions reuse context.
- Missing data is stated clearly.
- Company isolation is enforced at the DB layer.

## Relationship To Previous Boss Analysis Spec

The previous `2026-06-30-boss-analysis-agent-design.md` describes a heavier
controlled-query and sandbox architecture. That document remains useful as a
future maturity path.

This design is the V1 market-validation path:

```text
enterprise AI assistant first
Claude Agent SDK first
DeepSeek Anthropic endpoint first
direct company-scoped read-only data access
no data-agent main path
no CLI fallback
no per-run Docker sandbox
```

Future versions can reintroduce controlled query compilation, deterministic
metric contracts, stronger sandboxing, or alternative runtimes after product
value is validated.
