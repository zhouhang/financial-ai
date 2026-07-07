# Enterprise AI Ad Hoc Reconciliation Execution Design

Date: 2026-07-07

## Summary

Move user-triggered reconciliation execution into Enterprise AI while keeping
existing reconciliation schemes as the stable source of truth.

The product direction is not to let Enterprise AI invent reconciliation logic.
Enterprise AI should understand the user's intent, resolve the existing
reconciliation scheme, require an explicit time range, check collected data
coverage, then execute that scheme for the requested runtime window. Data
collection remains independent and continuous; reconciliation execution becomes
conversation-driven.

## Goals

1. Let users ask Enterprise AI to run an existing reconciliation scheme for a
   day, week, month, or explicit custom date range.
2. Reuse the existing scheme definition for what to reconcile, which datasets to
   use, the data preparation logic, and the reconciliation口径.
3. Remove the need to create separate T+1, weekly, and monthly run plans for the
   same reconciliation scheme.
4. Keep data collection separate from reconciliation execution. Daily collection
   should build reusable data inventory; ad hoc reconciliation should read the
   already collected database data first.
5. Prevent accidental full-history reconciliation. A reconciliation execution
   request without a date range must stop and ask for the desired range.
6. Handle mutable order status explicitly by separating business date,
   observation/as-of time, and status/refund policy.

## Non-Goals

1. Do not let the model generate or silently rewrite reconciliation rules in
   this version.
2. Do not replace the existing reconciliation center, scheme wizard, or data
   source management UI.
3. Do not auto-collect missing historical data unless the user explicitly
   confirms a collection action.
4. Do not support historical "as of an old date" reconstruction until order
   state versioning exists. Existing runs remain auditable through their saved
   outputs.

## Product Model

Current configuration binds together:

- reconciliation scheme;
- input data bindings;
- data preparation rule;
- reconciliation rule;
- run plan schedule.

Enterprise AI should split these responsibilities:

- **Data collection**: runs independently, usually daily, and stores reusable
  source records.
- **Reconciliation scheme**: defines stable business logic: name, aliases,
  source/target datasets, preparation logic, keys, compare fields, tolerance,
  date semantics, and status/refund policy.
- **Reconciliation execution**: created from conversation with a runtime date
  range and as-of timestamp.
- **Question answering and file workbench**: separate Enterprise AI capabilities
  that may read reconciliation outputs, but do not own reconciliation logic.

## Recommended Architecture

Add a new controlled capability:

```text
run_reconciliation_by_scheme({
  scheme_code,
  date_range,
  period_granularity,
  as_of_ts,
  data_reuse_policy,
  collect_missing_policy,
  requested_by
})
```

The function is implemented server-side, not by the Agent child process. The
Agent produces a structured intent; Enterprise AI validates it and then calls a
backend capability that reuses the existing data-agent reconciliation pipeline.

Default policies:

- `period_granularity`: `custom` unless the user says daily/weekly/monthly.
- `as_of_ts`: execution time.
- `data_reuse_policy`: `use_existing_first`.
- `collect_missing_policy`: `ask_before_collect`.
- missing `date_range`: hard stop with a clarification question.

## Scheme Manifest

Enterprise AI needs a compact, current-company manifest of runnable
reconciliation schemes. Build it from existing scheme, binding, and rule data.

Each manifest entry should include:

- `scheme_code`, `scheme_name`, and aliases;
- what business reconciliation the scheme represents;
- left/right data sources and dataset ids;
- preparation rule summary and output tables;
- reconciliation key fields;
- compare fields, tolerance, aggregation, and dedupe口径;
- date fields and their meanings;
- order status and refund policy;
- supported runtime ranges: day, week, month, custom;
- data coverage and cutoff by side;
- recent run examples.

The manifest is guidance for intent resolution and execution validation. The
reconciliation engine still uses the persisted scheme/rule records as the
source of truth.

## Conversation Flow

1. User asks, for example: "做一下 6 月资金对账".
2. Enterprise AI classifies the request as reconciliation execution.
3. It resolves the scheme by name/alias. If ambiguous, it asks the user to
   choose one scheme.
4. It extracts the date range. If missing, it asks: "要做哪个时间范围的对账？"
5. It checks data coverage for all scheme inputs over that range.
6. If coverage is sufficient, it asks for confirmation or executes directly
   according to product policy.
7. If coverage is insufficient, it reports the missing side/date/source and asks
   whether to continue with current data or trigger collection.
8. It creates an ad hoc `execution_runs` record with
   `trigger_type='enterprise_ai'`.
9. It executes the existing proc/recon pipeline using the requested runtime
   range.
10. It replies with summary, anomalies, data cutoff,口径, links to details, and
    any downloadable artifacts.

## Date Range Gate

Enterprise AI must never run an unbounded full-history reconciliation.

Rules:

- If the user request lacks an explicit or contextually inherited date range,
  stop and ask for the date range.
- A previous date range may be inherited only inside the same conversation when
  the user clearly refers to it, for example "按刚才那个范围再跑资金对账".
- "最近", "本月", "上周", and "6 月" must be normalized to concrete start and
  end-exclusive dates before execution.
- The final answer must display the exact executed date range.

## Dynamic Order Status

Daily order collection has a correctness trap: an order collected today may be
refunded or closed tomorrow. The system must not treat a daily snapshot as an
immutable final fact.

Use three separate concepts:

- **Business date**: the period the order belongs to, such as pay time, finish
  time, or settlement date.
- **Observation/as-of time**: when the system observed the latest state used for
  this reconciliation run.
- **Status/refund policy**: whether later refunds restate the original order
  period, appear in the refund period, or both depending on scheme口径.

V1 default:

- Reconciliation uses the latest known state as of execution time.
- The run records `as_of_ts` and source-side data cutoffs.
- The final answer clearly says the result is "截至执行时间的最新订单状态".
- If the user asks for "按某历史时间点当时状态", Enterprise AI must say that
  exact historical reconstruction requires order state version history unless a
  prior run already captured that result.

## Collection Policy For Mutable Orders

Daily collection should not only collect yesterday's orders. It should keep the
current order state fresh.

Recommended collection semantics:

- Prefer source APIs with `modified_since` / `updated_at` filters when
  available.
- Otherwise collect a rolling lookback window, for example the last 30/60/90
  days depending on platform refund windows.
- Upsert current state by stable order key, as current collection tables already
  do with `(company_id, dataset_id, biz_date, item_key)` style uniqueness.
- Persist `first_seen_at`, `latest_seen_at`, `captured_at`, and source modified
  time when available.
- Mark each order dataset with a mutation policy: `current_state`,
  `event_ledger`, or `append_only_snapshot`.

For reproducible historical as-of runs, add a future order state version table:

```text
order_state_versions(
  company_id,
  dataset_id,
  item_key,
  business_date,
  payload,
  item_hash,
  valid_from,
  valid_to,
  source_modified_at,
  observed_job_id
)
```

This is not required for V1 if the product accepts "latest known state as of
execution time" for ad hoc reconciliation.

## Execution Persistence

Ad hoc Enterprise AI runs should reuse `execution_runs` and
`execution_run_exceptions` where possible.

Required persistence changes:

- Add `enterprise_ai` to allowed `execution_runs.trigger_type`.
- Store Enterprise AI session id, run id, original question, normalized date
  range, and `as_of_ts` in `run_context_json`.
- Allow ad hoc runs without an `execution_run_plan`.
- Store data coverage and source cutoff by side in `source_snapshot_json`.
- Store whether the run used latest-state mutable order data.

Existing `recon_period_rollup` is day-oriented and keyed by `plan_code` +
`biz_date`. For V1, ad hoc custom/monthly runs should rely on
`execution_runs.recon_result_summary_json`, artifacts, and exceptions. A later
range-aware rollup table can be added if ad hoc period summaries become a
first-class reporting surface.

## Safety And Confirmation

The Agent child process should not receive user JWTs or directly call data-agent.

Pattern:

1. Agent writes a structured reconciliation intent.
2. Enterprise AI server validates scheme, date range, and coverage.
3. Server asks the user to confirm when execution is expensive, ambiguous, or
   coverage is incomplete.
4. Server calls the internal reconciliation capability.
5. Server streams progress and final summary back to the conversation.

## Error Handling

| Scenario | Behavior |
| --- | --- |
| No date range | Ask for explicit range; do not execute |
| Multiple scheme matches | Ask user to choose scheme |
| No scheme match | Explain available schemes and ask which one |
| Missing data for requested range | Report missing coverage and ask whether to continue or collect |
| Mutable order data stale | Warn with cutoff and offer refresh if collection exists |
| User asks old as-of reconstruction | Explain current limitation unless a prior run exists |
| Execution fails | Persist failed run and return actionable failure stage |

## Testing

Unit tests:

- date range hard gate;
- scheme-name resolution and ambiguity;
- scheme manifest rendering;
- dynamic order status wording;
- action payload validation.

Integration tests:

- run existing scheme for monthly range without a run plan;
- missing coverage returns clarification, not execution;
- dynamic order current-state run records `as_of_ts` and data cutoff;
- `trigger_type='enterprise_ai'` run appears in run history.

End-to-end tests:

- user asks "做一下 6 月资金对账";
- user asks "做资金对账" and receives date-range clarification;
- user asks for a monthly run where one side is missing several dates and gets a
  coverage warning before execution.

## First Implementation Slice

Build the smallest complete path:

1. Read-only scheme manifest for Enterprise AI.
2. Intent extraction with required date-range gate.
3. Server-side ad hoc execution endpoint by `scheme_code + date_range`.
4. Reuse current data only; no auto collection.
5. Persist run as `trigger_type='enterprise_ai'`.
6. Return final summary and link to existing run detail.

This slice proves the product architecture without changing collection behavior
or rule generation.
