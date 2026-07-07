# Enterprise AI Reconciliation Capability Design

Date: 2026-07-07

## Summary

Enterprise AI should expose reconciliation as an independent capability branch
built beside the existing question-answering and file workbench paths.

The capability executes configured reconciliation schemes for the date range the
user asks for. It must not select, depend on, or require enabled scheduled run
plans. Run plans remain scheduler concepts: daily, weekly, monthly, cron, and
enabled/disabled status. Chat-driven Enterprise AI reconciliation is an
ad-hoc scheme execution path.

Data collection is separate. Enterprise AI reconciliation never triggers
browser collection. It checks whether the scheme's required data is complete for
the requested range and either runs the scheme or tells the user which side and
which dates are incomplete.

## Goals

1. Let users run an existing reconciliation scheme from chat for a day, week,
   month, or explicit custom date range.
2. Resolve user language such as shop, platform, channel, and reconciliation
   口径 to a configured `execution_scheme`.
3. Ignore scheduled run-plan enablement and schedule granularity. The user's
   requested date range controls the runtime window.
4. Reuse persisted scheme definitions, dataset bindings, preparation rules, and
   reconciliation rules as the source of truth.
5. Keep data collection independent: no automatic collection, no collection
   enqueueing, and no "waiting for automatic collection" wording from
   Enterprise AI.
6. Report data coverage before execution. If data is incomplete, explain the
   missing left/right side and missing dates in business language.
7. Keep the capability architecture extensible so profit analysis, tax planning,
   inventory checks, and other future abilities can plug in without adding more
   hard-coded branches to `server.ts`.

## Non-Goals

1. Do not let the model create, edit, enable, disable, or rewrite
   reconciliation schemes in this version.
2. Do not execute `execution_run_plans` from Enterprise AI chat.
3. Do not trigger browser collection or data-source collection from the
   reconciliation capability.
4. Do not perform one-off model-generated reconciliation logic when no scheme
   exists.
5. Do not replace the reconciliation center UI, scheme wizard, scheduled
   workers, or browser collection scheduling system.

## Existing Architecture Findings

Enterprise AI currently has a strong base for conversational analysis:

- `server.ts` owns chat streaming, auth, session persistence, final answer
  persistence, artifacts, and trust-gate application.
- The runtime agent already uses per-session files and internal tools:
  `tools/query.mjs` for read-only SQL and `tools/file_workbench.mjs` for file
  output.
- The internal server already exposes session-token-protected tools under
  `/internal/*`.
- File workbench is a good model: the agent receives a narrow tool, the server
  validates and executes, and generated outputs stay scoped to the session.

The current reconciliation implementation is the wrong shape:

- `answerChatReconciliation` runs before the agent and uses regular expressions
  and scoring to choose a run plan.
- The selected target is `execution_run_plan`, whose schedule and enabled state
  are irrelevant to ad-hoc chat execution.
- The branch bypasses the normal agent loop, so it cannot explore available
  schemes, compare candidates, or ask a natural clarification question.
- Data-not-ready cases leak backend execution wording instead of a clear
  coverage report.

## Relationship To Browser Collection Scheduling

The plan in
`docs/superpowers/plans/2026-07-07-browser-collection-policy-scheduling.md`
is compatible with this design.

That plan makes collection dataset-centric and independent:

- each browser dataset owns its collection policy in `sync_strategy`;
- finance-cron expands schedules into date-scoped collection jobs;
- lookback, retry cutoff, spread windows, and force recollection belong to
  collection scheduling;
- browser-agent still executes one date-scoped collection job at a time.

Enterprise AI should consume the output of that system, not invoke it. The
boundary is:

- collection system: keeps source data fresh by policy;
- reconciliation capability: checks whether required source data exists for a
  requested scheme and date range;
- if missing, Enterprise AI reports the gap and stops.

## Recommended Architecture

Add a capability layer to Enterprise AI:

```text
chat request
  -> generic stream/session setup
  -> capability router
  -> reconciliation capability agent
  -> internal reconciliation tools
  -> scheme execution adapter in data-agent
  -> final business answer
```

This replaces the current "deterministic reconciliation shortcut" with a
structured capability branch. The branch still uses the existing agent runtime,
but gives it reconciliation-specific tools and instructions.

Suggested file layout:

```text
finance-agents/enterprise_ai_assistant/src/capabilities/
  registry.ts
  types.ts
  reconciliation/
    intent.ts
    prompt.ts
    toolsClient.ts
    capabilityRuntime.ts
    presentation.ts
```

The registry decides whether a message should enter a capability. It should be
lightweight and conservative. Once inside the reconciliation capability, the
agent handles semantic resolution using tool results instead of regex scoring.

## Capability Router

The router answers only: "Is this an execution-style reconciliation request?"

It should not choose the scheme, date range, or execution target. It can use a
small classifier with deterministic guardrails:

- execution examples: "将博宽拼多多店铺6-10订单与账单进行对账",
  "核对万游 7-7 订单和账单", "跑一下 6 月资金对账";
- non-execution examples: "对账功能怎么收费", "八爪鱼电商的对账有什么优缺点",
  "对账方案怎么配置".

If the classifier is unsure, fall through to the normal agent rather than
executing anything.

## Reconciliation Tools

Expose session-token-protected internal tools, similar to file workbench:

```text
GET  /internal/capabilities/recon/schemes
POST /internal/capabilities/recon/check-readiness
POST /internal/capabilities/recon/run-scheme
GET  /internal/capabilities/recon/runs/:run_id
```

Also write `tools/recon.mjs` into the session workspace:

```js
recon.listSchemes()
recon.checkReadiness({ scheme_code, date_range })
recon.runScheme({ scheme_code, date_range })
recon.getRun({ run_id })
```

The agent never receives user JWTs and never calls data-agent directly. It calls
the internal tool with the session token; Enterprise AI validates company,
session, permissions, and input.

## Scheme Manifest

`listSchemes()` returns configured reconciliation schemes for the current
company. It must not filter by scheduled run-plan enablement. A reconciliation
scheme has no enabled/disabled state in this product model; it is either
configured or deleted. Deleted schemes must be treated as unavailable.

Each entry should include:

- `scheme_code`, `scheme_name`, aliases, and description;
- deletion/unavailable state if the backend exposes deleted schemes;
- source-side and target-side dataset bindings;
- source display names such as shop/platform/channel;
- preparation rule and reconciliation rule names;
- join keys, compare fields, tolerance, and aggregation summary when available;
- date fields and date semantics by side;
- recent run examples and last successful range if cheap to load.

The manifest is for intent resolution and user-facing clarification. The
execution engine still reads persisted scheme/rule records as the source of
truth.

## Agent Flow

1. User asks to reconcile a period.
2. Router sends the request to the reconciliation capability only if it is an
   execution-style reconciliation request.
3. The capability agent extracts a concrete date range. Missing or ambiguous
   range stops with a clarification question.
4. The agent calls `recon.listSchemes()`.
5. The agent chooses the matching scheme by business meaning: shop, platform,
   channel, and口径. If multiple schemes match, it asks the user to choose.
6. If no scheme matches, it says no configured scheme matches and shows a short
   list of likely configured schemes.
7. The agent calls `recon.checkReadiness({ scheme_code, date_range })`.
8. If any required side is incomplete, it returns a data-coverage answer and
   does not execute.
9. If data is complete, it calls `recon.runScheme({ scheme_code, date_range })`.
10. It streams progress while the server polls the run.
11. It returns a business summary: range, scheme, data cutoff, diff amount,
    anomaly count, missing dimensions if any, and links/artifacts when present.

## Data Readiness

Readiness must run before execution and use scheme dataset bindings.

Expected result shape:

```json
{
  "ready": false,
  "scheme_code": "scheme_x",
  "date_range": {
    "start": "2026-06-10",
    "end_exclusive": "2026-06-11"
  },
  "sides": [
    {
      "side": "left",
      "display_name": "博宽服务专营店-订单",
      "dataset_id": "...",
      "missing_dates": ["2026-06-10"],
      "available_dates": [],
      "latest_available_date": ""
    },
    {
      "side": "right",
      "display_name": "博宽服务专营店-账单",
      "dataset_id": "...",
      "missing_dates": [],
      "available_dates": ["2026-06-10"],
      "latest_available_date": "2026-06-10"
    }
  ]
}
```

If incomplete, the answer should be:

```text
暂时不能核对 2026-06-10 至 2026-06-10。
博宽服务专营店订单侧缺 2026-06-10 的数据；账单侧已有该日期数据。
本次只执行核对，不会发起采集。请等采集完成后再核对。
```

No answer should say "自动采集已触发", "等待自动采集", or expose internal queue
IDs unless the UI explicitly has a developer/debug mode.

## Scheme Execution Adapter

Data-agent needs a scheme-level execution entry point:

```text
POST /recon/schemes/{scheme_code}/run
```

Request:

```json
{
  "date_range": {
    "start": "2026-06-10",
    "end_exclusive": "2026-06-11"
  },
  "trigger_mode": "enterprise_ai",
  "run_context": {
    "source": "enterprise_ai_chat",
    "skip_collection": true,
    "collection_policy": "skip",
    "question": "...",
    "enterprise_ai_session_id": "...",
    "enterprise_ai_run_id": "..."
  }
}
```

Execution rules:

- create `execution_runs` with `scheme_code` set and `plan_code` empty;
- do not create or require `execution_run_plans`;
- do not enqueue browser collection;
- use the scheme's persisted dataset bindings and rules;
- use the requested date range as the execution window;
- record `as_of_ts`, data cutoffs, and coverage snapshot;
- support day, week, month, and custom ranges through the same API.

If the existing graph can only run one business date at a time, the adapter can
initially execute each date in the range and aggregate the response. That is an
implementation detail of data-agent; Enterprise AI still calls scheme + range.

## Persistence

Reuse `execution_runs` and `execution_run_exceptions`.

Required persistence behavior:

- allow `trigger_type='enterprise_ai'`;
- allow `plan_code` to be empty for ad-hoc scheme execution;
- store original question, normalized date range, `as_of_ts`, session id, run
  id, and user id in `run_context_json`;
- store coverage and data cutoff by side in `source_snapshot_json`;
- store summary in `recon_result_summary_json`;
- continue storing exceptions in `execution_run_exceptions`.

Existing scheduled rollups can stay plan-oriented. V1 Enterprise AI custom
ranges can rely on the execution run summary and exception detail. A
range-aware rollup table can be added later if ad-hoc ranges become a reporting
surface.

## Error Handling

| Scenario | Behavior |
| --- | --- |
| No execution-style reconciliation intent | Fall through to normal Enterprise AI agent |
| Missing date range | Ask for an exact time range; do not list schemes or execute |
| No configured scheme | Say no configured reconciliation scheme is available |
| Scheme deleted/unavailable | Treat as unavailable |
| Multiple scheme matches | Ask the user to choose, showing short business names |
| No matching scheme | Explain no configured scheme matches the requested shop/platform/口径; show likely schemes |
| Missing data | Show missing side and dates; do not execute and do not collect |
| Execution running longer than stream timeout | Say the run has started and is still executing; provide a way to ask for status |
| Execution failed | Persist failed run and return a business-safe failure reason |

## Presentation Rules

Do not mention internal terms like `run_plan_code`, queue job id, graph node,
`execution_run_plan`, or browser collection job id in normal user answers.

Acceptable user-facing terms:

- 对账方案;
- 订单侧 / 账单侧 / 资金侧;
- 数据未完整;
- 核对已开始 / 核对完成;
- 异常笔数 / 差异金额;
- 数据截止时间.

The final answer for successful execution must include:

- scheme display name;
- exact date range;
- data cutoff/as-of time;
- result summary;
- anomaly count and next action;
- any detail link or artifact if available.

## Extensibility

The capability model should be generic:

```ts
interface EnterpriseCapability {
  key: string;
  classify(input): Promise<CapabilityMatch>;
  prepareSessionTools(input): Promise<void>;
  run(input): AsyncIterable<RuntimeEvent>;
}
```

Reconciliation is the first non-query/file capability. Future capabilities can
reuse the same shape:

- profit analysis: tools for contribution margin and missing cost dimensions;
- tax planning: tools for tax data coverage and scenario assumptions;
- inventory checks: tools for inventory datasets and stock movement;
- approval/workflow actions: tools with explicit confirmation gates.

This keeps `server.ts` from becoming a pile of one-off branches.

## Testing

Unit tests:

- router does not hijack informational "对账" questions;
- router enters reconciliation capability for execution-style requests;
- missing date range produces clarification;
- scheme manifest includes schemes regardless of run-plan enablement;
- agent/tool resolver can match "博宽拼多多" to a configured scheme alias;
- data readiness formats left/right missing dates correctly;
- no collection trigger is called in any Enterprise AI reconciliation path.

Integration tests:

- chat request runs a configured scheme for one day with complete data;
- chat request runs a configured scheme for a month or custom range;
- run plans disabled but scheme configured still works;
- missing left-side data stops before execution;
- missing right-side data stops before execution;
- both sides missing stops before execution;
- no scheme match shows configured scheme choices without an empty "当前可执行任务" block.

End-to-end tests:

- "将博宽拼多多店铺6-10订单与账单进行对账" resolves by scheme and either runs or
  reports missing scheme/data.
- "将万游店铺7-7订单与账单进行对账" reports exact missing data coverage instead of
  "核对失败".
- "对账功能怎么收费" remains normal Q&A, not execution.

## First Implementation Slice

1. Add Enterprise AI capability registry and route reconciliation execution
   requests into a capability branch instead of `answerChatReconciliation`.
2. Add internal reconciliation tools and `tools/recon.mjs`.
3. Implement read-only scheme manifest and data-readiness check.
4. Add data-agent scheme-level execution endpoint by `scheme_code + date_range`.
5. Persist ad-hoc scheme runs with `trigger_type='enterprise_ai'`, no plan code,
   and `skip_collection=true`.
6. Stream progress and final summary through the existing Enterprise AI chat
   stream.
7. Remove or quarantine the current run-plan-based deterministic shortcut.

This slice preserves the existing question-answering and file workbench paths
while adding reconciliation as a clean, extensible capability.
