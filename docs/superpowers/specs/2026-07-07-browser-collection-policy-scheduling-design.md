# Browser Collection Policy Scheduling Design

Date: 2026-07-07

## Context

Browser collection currently works as a task execution primitive: a playbook says how to collect,
and callers pass a single business date such as `biz_date` or `bill_date` when they need data.
This keeps reconciliation tightly coupled to collection, because reconciliation can become the
thing that decides when a browser job should run.

The target architecture is different: browser collection should be independent data
infrastructure. Reconciliation, Enterprise AI, question answering, and file processing should
consume already-collected data and freshness status. They should not decide browser collection
lookback windows or platform-ready times.

## Goals

- Store an explicit collection policy for each browser collection dataset.
- Let operations/admin users configure whether a collection looks back and how many days it looks
  back.
- Default safely: if a task is otherwise scheduled and no lookback is configured, collect only
  `T-1`.
- Keep historical browser tasks at `T-1` by default and do not suddenly expand them to multi-day
  collection.
- Let `finance-cron` trigger browser collection independently from reconciliation.
- Spread large customer collection loads across a configured time window.
- Respect platform data maturity by not triggering before the configured ready time.
- Keep browser-agent runner behavior unchanged: one job collects one date and writes records after
  successful completion.

## Non-Goals

- Do not design reconciliation business logic, reconciliation criteria, or reconciliation result
  presentation in this change.
- Do not design Enterprise AI conversation-triggered reconciliation.
- Do not change browser-agent to write one page at a time.
- Do not infer mandatory 15-day order lookback from `business_object`; the system may recommend
  values, but the persisted policy is the source of truth.
- Do not auto-enable unscheduled historical browser tasks during migration.

## Policy Model

Use `data_source_datasets.sync_strategy` as the policy home. This avoids a new table and follows
the existing scheduler path.

Default policy when fields are missing from a task that is otherwise eligible to schedule:

```json
{
  "mode": "browser_playbook",
  "date_param": "biz_date",
  "lookback_days": 1,
  "force_recollect": false,
  "schedule_policy": {
    "enabled": false,
    "schedule_type": "daily",
    "ready_after": "10:30",
    "window_minutes": 180,
    "retry_until": "18:30",
    "priority": 50
  }
}
```

Field meanings:

- `lookback_days`: number of single-day jobs to create each scheduled run. `1` means only `T-1`;
  `15` means `T-1` through `T-15`.
- `force_recollect`: when true, historical successful browser jobs for the same `biz_date` should
  not be reused. This is suitable for mutable data such as order current-state snapshots.
- `schedule_policy.enabled`: whether `finance-cron` should schedule this collection. Existing
  tasks without a schedule are not auto-enabled by default.
- `ready_after`: earliest local time to trigger the collection, in `HH:MM`.
- `window_minutes`: spread collections across this many minutes after `ready_after`.
- `retry_until`: local cutoff time for empty-result retry behavior.
- `priority`: queue ordering hint for future scheduling and observability. V1 records and returns
  it but does not require a new database priority column.

New browser collection registration may populate recommended values from playbook metadata, such as
`playbook.target.business_object`, but this recommendation must be editable in the admin/backoffice
surface before or after saving. If the user leaves the fields blank, the effective behavior remains
`T-1` with no forced recollection.

For compatibility, existing `sync_strategy.schedule_type` and `sync_strategy.schedule_expr` remain
valid. The resolver should treat them as legacy schedule inputs. The new `schedule_policy` fields
take precedence when present.

This means the default is two-part: lookback defaults to `T-1` for any scheduled collection, while
schedule enablement itself is not invented for old tasks that never had a schedule.

## Scheduler Plan Resolution

`data_source_scheduler_list_collection_plans` should return each published, enabled browser
dataset that has an effective schedule. Each returned plan should include:

- `company_id`
- `source_id`
- `dataset_id`
- `dataset_code`
- `resource_key`
- effective `schedule_type`
- effective `schedule_expr` or enough `schedule_policy` for cron to compute it
- `lookback_days`
- `force_recollect`
- `retry_until`
- `priority`

For historical datasets:

- If a dataset already has a legacy schedule, it continues to schedule with `lookback_days=1`.
- If it has no schedule, it is not returned as a scheduled plan until an admin enables scheduling.
- Missing `force_recollect` resolves to `false`.

This keeps old behavior stable while allowing operators to opt into independent daily collection.

## Trigger Time Calculation

Customers can have 100+ browser collections, so cron must avoid triggering them all at the same
minute.

For a daily schedule, compute a stable trigger minute inside the configured window:

```text
trigger_at = ready_after + hash(company_id + source_id + dataset_id) % window_minutes
```

Examples:

- `ready_after=10:30`, `window_minutes=180` spreads jobs from `10:30` through `13:29`.
- `window_minutes=0` or `1` means trigger exactly at `ready_after`.

The hash must be stable so a task runs at roughly the same time every day unless its policy changes.
`build_collection_signature` should include schedule policy fields so changing the policy replaces
the APScheduler job.

## Job Expansion

When a scheduled collection fires, cron calculates:

```text
anchor_date = local_today - 1 day
dates = [anchor_date - i for i in range(lookback_days)]
```

Then it creates one `sync_job` per date. Dates are enqueued newest first (`T-1`, `T-2`, ...), so
the freshest data gets collected first.

Every job must have an idempotency key scoped by date:

```text
collection:{source_id}:{dataset_id}:{schedule_slot}:{biz_date}
```

This is required because a single scheduled run can create multiple jobs for the same dataset.

When `force_recollect=true`, cron passes both:

```json
{
  "force_collection": true,
  "skip_recent_success_reuse": true
}
```

The existing browser inflight reuse remains allowed. This prevents duplicate Chrome work for the
same dataset/date while a job is already pending or running, but it avoids reusing an old successful
snapshot when the policy intentionally asks for a fresh recollection.

## Retry and Data Maturity

`ready_after` prevents predictable early collection before platform data is usually generated.
It does not guarantee data is ready, so the existing empty-result retry path remains important.

V1 extends retry configuration so `retry_until` can come from the collection policy. The effective
order is:

1. `sync_strategy.schedule_policy.retry_until`
2. existing environment default `BROWSER_EMPTY_RETRY_CUTOFF_HHMM`
3. fallback `18:30`

If a browser job returns zero rows while recent nearby days have data, the job keeps the current
EMPTY_RESULT hourly retry behavior until `retry_until`. After cutoff, it follows the existing
empty-success/warning behavior instead of blocking consumers indefinitely.

Other failures continue to use existing browser-agent failure policy:

- login expired
- risk verification
- page changed
- transient browser errors
- completion persistence errors

## Data Flow

```text
Admin saves browser collection task
  -> playbook + binding + dataset.sync_strategy are stored
  -> finance-cron refreshes collection plans
  -> cron schedules each enabled plan at its effective trigger time
  -> scheduled run expands into one or more single-day sync_jobs
  -> browser-agent claims a single job and collects one biz_date
  -> job completion writes browser_collection_records via item_key upsert
  -> downstream consumers read collected data and freshness status
```

The internal scheduler should pass `biz_date` to browser playbooks. UI labels may say bill date or
business date, but the runner contract stays `params.biz_date` unless a future playbook explicitly
defines another `date_param`.

## Freshness Contract for Consumers

This design makes collection independent, so downstream systems should treat collection as a data
availability dependency:

- Consumers read already collected records.
- Consumers may check latest successful collection date and job status.
- Consumers may report "data not ready" or "collection still running".
- Consumers should not silently create new browser collection jobs as part of normal analysis or
reconciliation execution.

Manual backfill remains a separate operational action and is not part of scheduled daily policy.

## Implementation Surface

Expected code areas:

- `finance-mcp/tools/data_sources.py`
  - Resolve collection policy defaults from `sync_strategy`.
  - Return policy fields in `data_source_scheduler_list_collection_plans`.
  - Pass per-dataset `retry_until` through collection job request payload.
- `finance-cron/scheduler_service.py`
  - Compute effective scheduled trigger time with stable hash spreading.
  - Include policy fields in collection job signature.
  - Expand scheduled collection runs into `lookback_days` single-day jobs.
  - Add `biz_date` to idempotency keys.
  - Pass force-recollect flags when configured.
- Browser collection registration/update surface
  - Allow admins/operators to configure schedule enablement, ready time, spread window, lookback
    days, force recollection, retry cutoff, and priority.
  - Keep omitted values at safe defaults.

No shared browser runner changes are required.

## Validation

Unit tests should cover:

- Missing policy resolves to `lookback_days=1` and `force_recollect=false`.
- Historical datasets without a schedule are not auto-enabled.
- A scheduled plan with `lookback_days=15` creates 15 date-scoped trigger calls.
- Idempotency keys include `biz_date`.
- `force_recollect=true` passes `force_collection` and `skip_recent_success_reuse`.
- Hash spreading is stable for the same dataset and changes when policy or dataset identity changes.
- `retry_until` from policy is propagated to the browser completion/retry path.
- Legacy `schedule_type/schedule_expr` still works with `lookback_days=1`.

Integration verification should run one browser collection dataset with:

- `lookback_days=1` and no forced recollection.
- `lookback_days=15` and forced recollection.
- an intentionally empty result before `retry_until` to confirm hourly retry still works.

## Risks

- Enabling many historical tasks at once can create a large browser queue. Mitigation: do not
  auto-enable unscheduled historical tasks; expose queue count and failures to operators.
- A too-early `ready_after` can still hit not-yet-generated platform data. Mitigation: per-dataset
  retry cutoff and EMPTY_RESULT retry.
- A large `lookback_days` can multiply collection load. Mitigation: validate admin input and set a
  scheduled lookback upper bound, recommended at 31 days for V1.
- Future playbooks may use a different date parameter than `biz_date`. Mitigation: keep
  `date_param` in policy, but V1 runner compatibility continues to use `biz_date`.

## Success Criteria

- Collection scheduling is controlled by dataset policy, not reconciliation callers.
- Default and historical behavior is safe: `T-1`, no forced recollection, no surprise schedule
  enablement.
- Operators can configure a 15-day rolling recollection for mutable browser collections.
- Cron spreads customer workloads across configured windows.
- Each recollection day is a separate sync job with independent status and idempotency.
- Browser-agent runner remains unchanged.
