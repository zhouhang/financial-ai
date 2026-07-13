# Browser Collection System Templates Design

## 1. Background

The current browser collection creation flow exposes a raw Playbook JSON editor. This makes every
new task an implementation project rather than a reusable product capability:

- operators must understand Playbook internals;
- similar tasks are copied and then drift independently;
- platform collection knowledge is scattered across company- and shop-specific JSON;
- recommended collection timing, retries, and human verification ownership are configured later
  or outside the creation flow;
- there is no stable template identity from which to measure reliability or offer upgrades.

The local environment currently contains 106 active Playbooks. After removing instance-only fields
such as task ids, titles, shop names, profile references, and fixed dates, the durable majority falls
into approximately ten business families:

1. QianNiu store orders
2. QianNiu income and expense details
3. QianNiu Taobao fee bills
4. Pinduoduo orders
5. Pinduoduo bills
6. JD orders
7. JD daily bills
8. JD settlement bill details
9. Douyin orders
10. Douyin bills

The remaining variants are historical or shop-specific compatibility cases. They must not become
choices in the normal new-task flow.

## 2. Goals

This change turns the verified common Playbooks into versioned system assets and makes browser task
creation template-driven.

The first release must:

- remove raw Playbook input from the normal creation UI;
- let users select only published system templates;
- retain username and password entry;
- collect a task-level human collaboration channel and one verification assistant;
- include the collection policy in the creation page;
- create and verify the task using a server-generated immutable Playbook snapshot;
- leave all existing browser tasks unchanged;
- reuse the existing captcha/risk-verification handoff flow;
- establish versioned template lineage without building a template administration product.

## 3. Non-Goals

- No company-authored templates in V1.
- No visual template editor, review workbench, validation workbench, or publishing console.
- No automatic migration or rebinding of the 106 existing tasks.
- No automatic upgrade of existing tasks when a template changes.
- No redesign of general browser collection alerts.
- No redesign of captcha detection, handoff messaging, remote control, or resume behavior.
- No site-specific selectors or popup logic added to the shared browser runner. Those remain in the
  Playbook according to the repository's Playbook-first rule.
- No template-upgrade button in V1. The data model preserves lineage so this can be added later.

## 4. Product Decisions

The approved decisions are:

- The creation experience is one complete page, not a wizard.
- Only system templates appear in the dropdown.
- The user enters a shop name; the task title is generated from shop name plus the template's
  business suffix, for example `万游拼多多订单`.
- The collaboration channel is required.
- Exactly one verification assistant is required and must be selected from the selected channel's
  organization directory. Free-text recipients are not allowed.
- Each template supplies a recommended collection policy. The page shows a concise summary and
  expands the existing policy fields only when the user chooses to adjust them.
- Tasks bind a template id and version and also store immutable Playbook and policy snapshots.
- Template upgrades never change a production task automatically.
- Existing tasks remain on their current Playbook snapshots and are treated as legacy tasks.
- New task-level handoff configuration takes precedence over the environment-level unified
  recipient. The existing environment recipient is only a fallback for legacy or unconfigured
  tasks.

## 5. System Template Asset Model

### 5.1 Source of truth

System templates are maintained as versioned repository data and installed into PostgreSQL by a
repeatable seed command or migration. Git review is the V1 authoring and approval mechanism. The
database is the runtime read model used by the API.

This avoids two weak alternatives:

- copying a template into a task with no retained lineage;
- resolving the latest template at runtime and unexpectedly changing production behavior.

### 5.2 Template version record

Each immutable system template version contains:

| Field | Purpose |
|---|---|
| `template_key` | Stable business identity, for example `pdd.order` |
| `version` | Immutable version number within the template key |
| `platform_code` | Platform grouping key |
| `business_type` | Order, bill, settlement detail, and so on |
| `display_name` | User-facing dropdown label |
| `task_name_suffix` | Suffix used to generate the task name |
| `description` | Business description and data grain |
| `playbook_body` | Canonical parameterized Playbook |
| `credential_schema` | Login fields required by the template |
| `recommended_policy` | Default collection policy for this business type |
| `status` | `draft`, `published`, or `deprecated` |
| `change_summary` | Reason and impact of the version |
| `verified_at` | Most recent successful release verification time |
| `verification_result` | Sanitized release verification evidence |

Published versions are immutable. A Playbook or default-policy change creates a new version.
Deprecated versions remain available to tasks already bound to them but cannot be selected for new
tasks.

### 5.3 Task lineage and snapshots

A template-created browser task stores:

- `template_key` and `template_version`;
- a sanitized template metadata snapshot;
- the instantiated Playbook snapshot used by the task;
- the chosen collection policy snapshot;
- shop name and generated task name;
- handoff channel id;
- verification assistant stable user id, display name, provider, and safe directory metadata;
- source type `system_template`.

Credentials remain in the existing encrypted credential store and must never appear in template or
task snapshots.

The runtime continues to execute the task Playbook snapshot. The template table is not consulted on
every collection run.

### 5.4 Legacy tasks

Existing tasks keep their current Playbook rows, bindings, policies, and credentials. They are not
rewritten or force-matched to a system template. Their source type is treated as `legacy_playbook`
when no template lineage exists.

Historical and shop-specific Playbook variants are retained for those tasks but are excluded from
the new-task template API.

## 6. One-Time Template Preparation

Template preparation is release engineering work, not four new user-facing product modules.

### 6.1 Inventory and normalization

A one-time analysis command reads active Playbooks and groups them after excluding instance fields:

- Playbook/task ids, titles, and descriptions;
- shop name and shop id;
- runtime profile and account-specific references;
- fixed business dates and job parameters;
- other task-only runtime configuration.

The report groups candidates by platform, target page, operation sequence, and output shape. It does
not mutate production data.

### 6.2 Human review

Engineering reviews each candidate family and promotes only stable platform-wide behavior. A
canonical template must parameterize shop/date/account differences and must not include special
handling that applies to only one shop.

Unstable or special variants are marked as legacy compatibility cases and are not seeded as system
templates.

### 6.3 Release verification

Before a template version is published, it is verified with an approved test account for:

- login and target account/shop selection;
- target page accessibility;
- correct date and shop parameter injection;
- a minimal verification run;
- declared output shape;
- entry into the existing handoff flow when risk verification appears.

The verification command records sanitized evidence in the template seed manifest. Failed or
unverified versions cannot be published.

### 6.4 Publishing

The approved initial versions are committed as repository seed data and installed idempotently.
There is no runtime template-management UI in V1.

## 7. New Task Creation Experience

The current create dialog becomes a single responsive form with four business sections.

### 7.1 Collection target

- **Shop name:** required text field.
- **System template:** required grouped dropdown, organized by platform and business type.
- **Task name:** read-only generated preview using shop name plus `task_name_suffix`.
- **Template summary:** business description, data grain, version, and last verified time.
- The raw Playbook JSON editor is removed.

The API returns only safe template configuration. It never returns the complete Playbook body to the
browser.

### 7.2 Login information

The form retains username and password entry. Labels and required fields come from the selected
template's credential schema. Passwords are not echoed in the UI, API response, logs, notification,
or snapshots.

### 7.3 Captcha collaboration

- **Human collaboration channel:** required; options come from the current company's enabled
  collaboration channels.
- **Verification assistant:** required; searched and selected from that channel's organization
  directory.
- The selection stores a stable platform user id and display metadata, not free text.
- Changing the channel clears the selected assistant.
- If the company has no enabled collaboration channel, creation is disabled and the UI links to the
  existing collaboration-channel configuration.

This section is only for human captcha/risk-verification handoff. General collection exception
notifications remain unchanged and are outside this feature.

### 7.4 Collection policy

Selecting a template loads its recommended policy into form state. The default presentation is a
business summary such as:

> 每日自动采集；回看 15 天；11:00 后执行；19:00 前允许空结果重试

`调整策略` expands the existing fields:

- enable daily collection;
- earliest collection time;
- scatter window in minutes;
- lookback days;
- empty-result retry cutoff;
- force recollection of previously successful historical dates;
- priority.

User changes become the task policy snapshot and do not alter the system template. Changing the
selected template asks for confirmation before replacing edited policy values with the new
template's recommendation.

### 7.5 Submission

The only primary action is `创建并验证`. During submission it is disabled to prevent repeated
clicks. The UI shows real registration and verification states without inventing percentage
progress.

## 8. API Design

### 8.1 Template listing

`GET /api/data-sources/browser-collection/templates`

Returns published system templates grouped by platform. The list includes identity, display
metadata, version, description, and verification time, but excludes Playbook bodies.

### 8.2 Template configuration

`GET /api/data-sources/browser-collection/templates/{template_key}/configuration?version=N`

Returns the credential schema and recommended policy for a published version. It excludes the
Playbook body.

### 8.3 Verification assistant search

`POST /api/data-sources/browser-collection/handoff-candidates/search`

Accepts `channel_config_id` plus a name or mobile query. It reuses the notification adapter and
candidate formatting pattern already used by reconciliation owner search. Results contain stable
ids and disambiguating safe metadata.

This is a browser-collection endpoint so the browser feature does not depend on reconciliation URL
semantics even though the shared resolver implementation is reused.

### 8.4 Template-driven registration

The normal frontend registration endpoint remains:

`POST /api/data-sources/browser-playbook/registrations`

Its public request changes from arbitrary `playbook_body` submission to:

```json
{
  "shop_name": "万游",
  "template_key": "pdd.order",
  "template_version": 1,
  "credentials": {
    "username": "...",
    "password": "..."
  },
  "policy": {
    "enabled": true,
    "lookback_days": 15,
    "force_recollect": true,
    "ready_after": "11:00",
    "window_minutes": 120,
    "retry_until": "19:00",
    "priority": 50
  },
  "handoff": {
    "channel_config_id": "...",
    "owner": {
      "identifier": "...",
      "display_name": "张三"
    }
  },
  "idempotency_key": "browser-create-..."
}
```

The server must reject unexpected fields, including `playbook_body`, on this public path. The
lower-level arbitrary Playbook registration tool remains temporarily available for trusted internal
and legacy operations, but the normal frontend cannot call it with user-authored JSON.

### 8.5 Server-side validation

The server, not the browser, must:

- load the exact published template version;
- reject deprecated, unknown, or forged versions;
- validate and normalize shop name and generated task name;
- reject duplicate active tasks for the same company, shop, and template business identity;
- validate policy bounds using the existing collection-policy builder;
- confirm that the collaboration channel belongs to the current company and is enabled;
- resolve the selected stable user id again through that channel's adapter;
- instantiate the Playbook from server-owned template data;
- exclude credentials from all snapshots and logs.

## 9. Persistence and Transaction Boundaries

V1 adds focused persistence rather than expanding the responsibilities of existing large modules.

### 9.1 System template table

A dedicated global system-template-version table stores the runtime copy of repository seed data.
Its natural key is `(template_key, version)`. Published rows are immutable at the service layer.

### 9.2 Task configuration table

A one-to-one browser task configuration table keyed by `data_source_id` stores template lineage,
safe snapshots, shop name, and task-level handoff configuration. This avoids hiding a growing
contract inside untyped `data_sources.meta` and keeps legacy tasks valid when no row exists.

The instantiated Playbook continues to be stored in the existing company-scoped `playbooks` table,
and the selected collection policy continues to be stored as the dataset sync strategy. The task
configuration row records immutable snapshots for lineage and audit.

### 9.3 Atomic create

The following writes are one database transaction:

1. idempotency reservation;
2. data source and dataset creation;
3. browser task configuration and snapshots;
4. encrypted credential creation;
5. draft Playbook and verifying runtime binding creation;
6. verification Job creation.

If a failure occurs before commit, no partial task remains. A retry with the same idempotency key
returns the original result. A different key attempting the same company/shop/template identity
returns a conflict rather than overwriting an existing task.

## 10. Verification Lifecycle

### 10.1 State model

Creation produces the existing draft Playbook plus verifying binding and queues a one-off
`is_verification=true` Job. The product state is presented as:

- `待验证` while queued or retryable;
- `需要人工验证` while the existing handoff session is active;
- `已启用` after verification success and atomic activation;
- `验证未通过` after terminal verification failure.

A failed verification retains the saved task, credentials, template lineage, and snapshots so the
operator can correct credentials or retry. It is not reported as a failed creation transaction.

### 10.2 Lightweight verification contract

Verification must not publish business records. The Job carries `verification_mode=true`, and the
completion path must skip writes to `browser_collection_records` and normal capture-file business
metadata when `is_verification=true`. It records only sanitized verification evidence and completion
summary needed to activate the task.

Each system template provides a minimal verification path or verification parameters that check:

- collection agent availability;
- login and target shop/account matching;
- target page accessibility;
- critical configured selectors;
- output contract when a minimal non-published sample is required.

This is an explicit change from the current completion behavior, which can ingest returned records
for verification Jobs. Without this guard, the promised lightweight validation would contaminate
the formal dataset.

If a template cannot verify without performing its normal export flow, it may execute the smallest
safe date window, but the server still discards the business rows and files from formal storage.

### 10.3 Activation and retry

Successful verification uses the existing atomic finalization behavior to activate the Playbook and
runtime binding and enable the selected schedule. Failure leaves the task in a retryable
verification state with a user-facing reason. Credentials can be updated and verification can be
restarted using the existing retry path.

## 11. Existing Captcha Handoff Integration

The existing implementation already provides the required closed loop:

1. browser-agent detects `RISK_VERIFICATION`;
2. data-agent creates a handoff session and sets the Job to `waiting_human_verification`;
3. a time-limited `/handoff?t=...` link is sent through a collaboration channel;
4. the recipient remotely controls the browser and completes verification;
5. `我已完成验证` requests a new block check;
6. cleared verification emits `handoff_completed` and resumes the original Job;
7. a still-blocked page remains available for further assistance.

This feature does not replace that flow. It changes routing precedence only:

1. If the Job contains a valid task-level `handoff_channel_config_id` and `handoff_owner`, send to
   that configured assistant.
2. Otherwise, use the existing environment-configured unified handoff recipient for legacy tasks.

The current `HANDOFF_FORCE_ALERT_RECIPIENT=true` default must therefore no longer override valid
task-level handoff configuration. It becomes fallback behavior. General browser alert routing is not
changed.

Every scheduled and verification Job created for the task carries:

```json
{
  "params": {
    "handoff_channel_config_id": "...",
    "handoff_owner": {
      "identifier": "...",
      "display_name": "...",
      "provider": "dingtalk_dws"
    }
  }
}
```

Task-level delivery failure is logged and surfaced using existing handoff observability. It must not
silently reroute to an unrelated employee. The environment fallback applies only when task-level
configuration is absent, not when a configured delivery attempt fails.

## 12. Failure Semantics

- Unknown, changed, deprecated, or unpublished template: reject before task creation.
- Invalid company channel or unresolved assistant: reject before task creation and preserve form
  state in the browser.
- Credential sealing failure: roll back the transaction.
- Snapshot instantiation failure: roll back and log template identity and stage without secrets.
- Registration committed but verification failed: retain a `验证未通过` task and permit retry.
- Captcha during verification: enter the existing handoff state, not generic creation failure.
- Repeated submit with the same idempotency key: return the original task and Job.
- Duplicate shop/template with a different key: return a clear conflict.
- No collaboration channel configured: disable submission and direct the operator to channel setup.

## 13. Frontend Structure

`BrowserPlaybookPanel.tsx` is already substantial. The implementation should not add the complete
form and remote-data logic directly to it.

The intended boundary is:

- a focused template/task API client and TypeScript contracts;
- a `BrowserCollectionCreateDialog` component owning the single-page form;
- a reusable policy-fields component extracted from the current policy dialog;
- a small hook or service for collaboration-channel and assistant search;
- the existing panel retaining list, detail, and dialog orchestration.

The current standalone policy dialog remains available for editing existing tasks after creation.

## 14. Test Strategy

### 14.1 Template repository and seed tests

- exactly the approved template keys and versions seed idempotently;
- duplicate or mutable published versions are rejected;
- deprecated and draft templates are absent from the creation list;
- safe list/configuration responses never expose Playbook bodies;
- candidate grouping/normalization report does not mutate Playbooks.

### 14.2 Registration service tests

- server instantiates a Playbook only from a published template;
- shop-specific values are injected into declared parameters only;
- credentials do not enter snapshots or logs;
- policy defaults load from the selected template and valid overrides persist;
- cross-company channels and invalid directory users are rejected;
- task-level handoff metadata is written to verification and scheduled Job params;
- idempotent retries return one task;
- duplicate shop/template creation conflicts instead of overwriting;
- any pre-commit failure leaves no partial source, dataset, binding, Playbook, or config row.

### 14.3 Verification tests

- verification success activates the Playbook and binding;
- verification failure retains a retryable task configuration;
- verification records and capture files are not published as formal business data;
- risk verification enters the existing handoff flow and can resume the same Job.

### 14.4 Handoff routing tests

- valid task-level assistant wins even when `HANDOFF_FORCE_ALERT_RECIPIENT` is enabled;
- legacy Job without handoff params uses the existing unified recipient fallback;
- configured delivery failure does not silently send to the fallback recipient;
- channel and recipient values are read from the Job snapshot, preserving reproducibility.

### 14.5 Frontend tests

- the Playbook JSON editor is absent from the normal creation dialog;
- only published system templates are shown and grouped correctly;
- task name preview is generated from shop and template;
- template selection loads policy defaults and summary;
- edited policy values require confirmation before template switching overwrites them;
- channel switching clears the assistant;
- no enabled channel blocks submission and shows the configuration route;
- assistant selection uses a stable candidate id rather than free text;
- submission payload excludes `playbook_body`;
- real verification statuses and retry actions render correctly.

### 14.6 Regression tests

- legacy tasks still list, run, retry, and enter handoff without a task configuration row;
- existing task policy editing still works;
- lower-level trusted Playbook registration remains available to internal callers;
- browser runner behavior and site-specific Playbook ownership are unchanged.

## 15. Acceptance Criteria

1. The normal new-browser-task page contains no Playbook JSON editor.
2. It lists only the approved published system templates; shop-specific variants are absent.
3. Shop name and template generate a deterministic read-only task name.
4. Template selection loads a readable recommended-policy summary and expandable existing fields.
5. Creation requires an enabled collaboration channel and one directory-selected verification
   assistant.
6. The public registration API rejects arbitrary Playbook bodies and cross-company configuration.
7. The created task stores template identity, immutable snapshots, encrypted credentials, policy,
   and task-level handoff configuration.
8. Verification does not publish formal browser collection rows or files.
9. Successful verification activates scheduling; failed verification remains visible and retryable.
10. Captcha messages for new tasks go to the task-level verification assistant and use the existing
    remote handoff and resume flow.
11. Legacy tasks continue to use the existing unified recipient fallback.
12. All 106 existing tasks remain unmodified and runnable.
13. Publishing a new template version does not alter any existing task snapshot.

## 16. Asset Compounding Beyond Browser Templates

The system-template work is the first layer of a broader defensible asset system. The next assets,
in priority order, are:

1. **Dataset contracts:** field semantics, primary keys, business dates, status meaning, quality
   rules, and provenance for orders, bills, settlements, and income/expense records.
2. **Metric semantic layer:** executable definitions for revenue, refunds, fees, settlements, and
   other financial metrics rather than prompt-only descriptions.
3. **Reconciliation plans:** verified source combinations, matching keys, tolerances, difference
   categories, and explanation rules.
4. **Traceable analysis records:** question, data snapshot, metric definitions, calculations,
   evidence, and conclusion.
5. **Industry knowledge:** platform rules, business events, fee types, known lag patterns, and their
   effect on metrics and reconciliation.
6. **Evaluation sets:** real questions, expected values, failure cases, and regression criteria for
   collection reliability, query accuracy, reconciliation, and analysis quality.

General-purpose agents may become better at driving browsers and writing analysis code. They do not
automatically acquire the continuously verified contracts, historical reliability evidence,
business definitions, reconciliation decisions, and evaluation corpus accumulated by this product.
Those assets, rather than the agent shell, are the compounding advantage.

