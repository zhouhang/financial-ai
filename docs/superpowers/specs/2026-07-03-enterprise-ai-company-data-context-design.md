# Enterprise AI Company Data Context Design

Date: 2026-07-03

## Summary

Add a reusable `company_data_context` pack for `enterprise_ai_assistant`.

The pack is a cached, current-company data map that helps the generic agent find
the right datasets, fields, date ranges, known gaps, and query examples before it
starts exploring. It improves speed and accuracy without replacing the existing
data source, semantic dataset, and dataset publish flow.

Selected approach: cache the pack in PostgreSQL, refresh it asynchronously after
data or semantic changes, and fall back to synchronous lightweight generation
when a company has no valid pack yet.

## Goals

1. Make enterprise AI question answering faster by avoiding repeated blind
   discovery over large JSONB fact tables.
2. Make answers more accurate by giving the agent a company-scoped catalog of
   published datasets, field meanings, date semantics, data health, row counts,
   data cutoff times, and known gaps.
3. Reuse existing semantic dataset assets instead of building a second semantic
   layer.
4. Keep the assistant flexible: pack contents guide the agent but do not become
   the only data it may inspect.
5. Reuse the existing dataset publish and semantic confirmation flow. Do not add
   a separate "AI field confirmation" UI in this version.

## Non-Goals

1. Do not build a full metric compiler or controlled Query IR.
2. Do not create a separate semantic-dictionary product surface.
3. Do not hard-code Fuyou, ecommerce, or any customer-specific logic.
4. Do not require humans to approve generated context before the first answer.
5. Do not expose base public tables to the agent.

## Existing Assets To Reuse

The current system already has most of the raw ingredients:

- `data_source_datasets.schema_summary`
  - Column names, data types, storage hints, and key fields.
- `data_source_datasets.meta.semantic_profile`
  - Business name, field label map, key fields, semantic fields, confidence, and
    low-confidence fields.
- `data_source_datasets.search_text`
  - Existing searchable text for dataset discovery.
- `data_source_datasets.business_domain`,
  `business_object_type`, `grain`, `publish_status`, and `health_status`
  - Existing catalog and publish metadata.
- `data_sources.health_status`
  - Source-level health.
- `dataset_bindings`
  - Which datasets have been used by reconciliation, processing, generic, and
    execution workflows.
- `get_dataset_collection_record_stats` and
  `get_browser_collection_record_stats`
  - Existing lightweight row/date/cutoff statistics.
- `recon_period_rollup` and `canonical_recon_line`
  - Existing reconciliation rollup and typed reconciliation facts.

Local database inspection showed:

- `data_source_datasets`: 1178 rows
- `dataset_collection_records`: 3,368,567 rows
- `browser_collection_records`: 396,958 rows
- `platform_alipay_bill_lines`: 37,765 rows
- `recon_period_rollup`: 7 rows
- `canonical_recon_line`: 3,381 rows
- 698 datasets already have `schema_summary.columns`
- 33 datasets already have `meta.semantic_profile`
- 1177 datasets have `search_text`

This confirms that the pack should be built from existing catalog metadata and
statistics, not by making the agent scan large fact tables first.

## Pack Identity

Use one pack type in V1:

```text
company_data_context
```

This name is intentionally neutral. It is not tied to "boss", ecommerce, profit,
or reconciliation.

## Storage

Add a persistence table in the normal application schema:

```text
public.enterprise_ai_context_packs
```

Suggested fields:

```text
id uuid primary key
company_id uuid not null
pack_type text not null default 'company_data_context'
status text not null               -- ready | failed
pack_json jsonb not null
pack_markdown text not null
source_hash text not null
generated_at timestamptz not null
expires_at timestamptz
error_message text not null default ''
metadata jsonb not null default '{}'
created_at timestamptz not null
updated_at timestamptz not null

unique(company_id, pack_type)
```

`pack_json` is for programmatic inspection and tests. `pack_markdown` is the
compact text injected into the agent session `context.md`.

The agent should not query this table directly. The service reads the pack using
normal application credentials, renders it into the isolated session workspace,
and the agent still queries only through the existing readonly gateway.

## Pack Contents

The V1 `pack_json` should include:

```json
{
  "pack_type": "company_data_context",
  "company_id": "...",
  "generated_at": "...",
  "source_hash": "...",
  "datasets": [
    {
      "dataset_id": "...",
      "dataset_code": "...",
      "dataset_name": "...",
      "business_name": "...",
      "business_description": "...",
      "business_domain": "...",
      "business_object_type": "...",
      "grain": "...",
      "publish_status": "published",
      "health_status": "healthy",
      "search_text": "...",
      "columns": [
        {
          "name": "订单编号",
          "data_type": "string",
          "display_name": "订单编号",
          "semantic_type": "identifier",
          "business_role": "identifier",
          "inferred_business_meanings": ["order_id"],
          "confidence": 0.95,
          "confirmed_by_user": true
        }
      ],
      "key_fields": ["订单编号"],
      "low_confidence_fields": [],
      "stats": {
        "row_count": 0,
        "active_count": 0,
        "biz_date_count": 0,
        "date_range": ["", ""],
        "data_cutoff": ""
      },
      "usage": {
        "used_by_recon_count": 0,
        "used_by_proc_count": 0,
        "used_by_generic_count": 0,
        "used_by_execution_count": 0
      }
    }
  ],
  "available_analysis": [
    "收入分析",
    "退款分析",
    "费用分析",
    "店铺维度分析"
  ],
  "data_gaps": [
    {
      "type": "missing_metric",
      "metric": "完整成本",
      "message": "未发现人工、分摊、采购或履约成本数据，不能回答完整净利润。"
    }
  ],
  "query_examples": [
    {
      "intent": "按店铺统计收入",
      "guidance": "优先查已发布订单/收支明细数据集，按店铺字段聚合收入字段。"
    }
  ]
}
```

The markdown version should be much shorter than the JSON. By default it should
render at most 20 datasets and 12 important fields per dataset, ordered by
usage, recency, publication state, business relevance, and question keyword
matches when a question is available. It should list:

- Available published datasets.
- Business meaning and grain.
- Important date, amount, order, shop, refund, fee, and cost fields.
- Row counts, date ranges, and data cutoff.
- Known gaps and low-confidence fields.
- Query guidance for common business questions.

The markdown must not expose secrets, internal token values, or unrelated system
implementation details.

## Published Dataset Policy

The system already has a semantic dataset publishing workflow. The new pack must
reuse that workflow.

Rules:

1. `company_data_context` defaults to published, active, enabled datasets.
2. Published datasets are treated as stable catalog context.
3. Unpublished datasets may be mentioned as exploration candidates only when a
   user asks for data that cannot be found in published datasets.
4. The agent may use unpublished or unconfirmed fields only as temporary
   exploratory evidence. Final answers must clearly label the basis as
   unconfirmed or temporary.
5. New fields found during pack-outside exploration should be written back to
   the existing `data_source_datasets.meta.semantic_profile` shape as candidate
   semantic fields when the dataset can be identified.
6. Do not create a separate "AI question field confirmation" UI. Confirmation
   remains in the existing data connection dataset semantic publish/edit flow.

If the current UI does not surface an observed candidate field in the existing
dataset publish/edit flow, the implementation may extend that existing flow. It
must not add a parallel semantic-confirmation module.

## Pack-Outside Exploration

The pack is a guide, not a hard data boundary.

If a user asks for something not represented in `company_data_context`, the
agent may perform bounded exploration through the readonly query gateway:

1. Search `enterprise_ai.data_source_datasets` by `search_text`,
   `schema_summary`, `meta.semantic_profile`, and dataset names.
2. Inspect only small samples or key lists from candidate datasets.
3. Avoid pulling large raw result sets into the agent.
4. Use SQL aggregation for key numbers.
5. Treat capped or truncated raw query results as invalid for totals.
6. If a field exists but is not in the published semantic catalog, say it was
   discovered from current data and should be confirmed in the dataset publish
   flow before becoming a stable口径.

The security boundary remains the `enterprise_ai` readonly schema, the readonly
role, the query gateway, and current-company context signature.

## Semantic Role And Business Meaning Policy

Existing semantic profiles use a generic `business_role` vocabulary such as
`identifier`, `amount`, `time`, `status`, `name`, `quantity`, `category`, `type`,
and `unknown`. V1 must preserve those values as-is.

The pack must not assume that `business_role=amount` means revenue, cost, refund,
or fee. Instead, it should add a separate inferred layer:

```text
inferred_business_meanings: revenue | refund | fee | cost | shop | order_id |
date | status | quantity | customer | supplier | product | other
```

These inferred meanings are guidance only. They should be derived from generic
signals:

- `business_object_type`, `business_domain`, `grain`, dataset name, and
  `search_text`.
- Field name and display name.
- `semantic_type` and the preserved generic `business_role`.
- Platform presets and existing semantic profile metadata.
- Small sampled categorical values when already available in existing metadata.

Tests must use the real generic role vocabulary. Fixtures may not invent
`business_role=revenue`, `business_role=cost`, `business_role=fee`, or
`business_role=shop`.

## Refresh Strategy

The pack should refresh in three ways:

1. **Event-driven refresh**
   - Dataset upsert or disable.
   - Dataset semantic profile update.
   - Dataset publish or unpublish.
   - Browser collection completion.
   - Dataset collection completion.
   - Rollup update.

   Metadata tables may use lightweight invalidation triggers. High-volume fact
   tables such as `dataset_collection_records` and `browser_collection_records`
   must not use row-level invalidation triggers. Collection completion should
   explicitly mark the company pack stale from the application code path after
   the collection write succeeds.

2. **On-demand fallback**
   - When a chat starts and no valid pack exists, generate a lightweight pack
     synchronously so the first answer still works. The lightweight pack should
     include published dataset metadata and semantic fields, but skip expensive
     full-table collection statistics.
   - Mark a background refresh request for the full pack.

3. **Scheduled compensation**
   - Periodically refresh stale packs so missed events do not leave context
     permanently outdated.

The implementation can start with in-process refresh logic and a simple queue.
It should keep the API boundary clean enough to move refresh work into
`finance-cron` later if needed.

## Source Hash And Expiration

Use `source_hash` to avoid unnecessary regeneration.

The hash should be derived from current-company metadata, not raw fact rows:

- Max `updated_at` from `data_source_datasets`.
- Max `updated_at` from `data_sources`.
- Latest successful collection completion marker, such as dataset `last_sync_at`,
  sync job completion metadata, or collection stats computed by the full refresh.
- Max `updated_at` from `recon_period_rollup`.
- Dataset ids, publish statuses, health statuses, and semantic profile hashes.

Default expiration can be short enough for product confidence and long enough to
avoid repeated work. A reasonable V1 default is 24 hours, with immediate
invalidation on known data or semantic events.

## Data Gaps

V1 gap detection should be rules-based and generic:

- No published cost-like dataset or cost-like field:
  "完整成本不可用".
- No labor/allocation/payroll-like data:
  "人工/分摊成本不可用".
- No promotion/ad/marketing-like data:
  "推广费不可用".
- No platform fee or bill dataset:
  "平台费覆盖不足".
- Dataset health is `error`, `auth_expired`, or `disabled`:
  "数据健康状态需检查".
- Dataset health is `unknown`:
  Record as a low-priority coverage note, not as a hard data gap.
- Low-confidence fields exist:
  "字段语义需确认".
- Published datasets have no date field:
  "时间维度不足".

These are product guidance signals, not hard-coded customer口径.

## Query Examples

V1 should generate generic query guidance instead of customer-specific SQL:

- Revenue by date/shop.
- Refund by date/shop.
- Fee by date/shop/category.
- Connected-scope gross result when revenue/refund/fee/cost-like data exists.
- Reconciliation rollup questions using `recon_period_rollup`.

The pack should describe which datasets, generic semantic roles, and inferred
business meanings are likely relevant. The agent still writes concrete SQL
through the readonly query gateway.

## Session Integration

Update the existing session context writer behavior conceptually:

1. Before invoking the agent, resolve the current company's `company_data_context`.
2. Render the pack into `context.md` after the fixed system instructions.
3. Save `company_data_context.json` in the session workspace for traceability.
4. Continue writing `question.md` and `tools/query.mjs`.
5. The final answer rules stay the same:
   - Direct answer.
   - Time range.
   - Data cutoff.
   - Calculation basis.
   - Missing data/dimensions.
   - Short calculation explanation.

## Error Handling

If pack generation fails:

- Do not block the entire assistant if the readonly data gateway is healthy.
- Use the fixed context instructions and allow bounded exploration.
- Add a system-side warning to run metadata.
- Mark the pack row `failed` with an error message.

If no published datasets exist:

- Tell the user no published company datasets are available for stable analysis.
- Allow only limited exploration over unpublished datasets if they exist.
- Ask the admin/finance user to publish datasets in the existing data connection
  flow.

If a pack is stale:

- Use it if it is the best available context and not dangerously outdated.
- Start a refresh in the background.
- Prefer fresh stats for final data cutoff when possible.

## Testing

Cover the feature with focused tests:

1. Pack builder includes only active, enabled, published datasets by default.
2. Pack builder extracts columns from `schema_summary.columns`.
3. Pack builder extracts business names, key fields, field labels, and
   low-confidence fields from `meta.semantic_profile`.
4. Pack builder includes health status and collection stats.
5. Pack builder emits cost/platform-fee/labor/promotion gap signals only from
   inferred business meanings and dataset-level signals, not from raw generic
   `business_role` values alone.
6. Unknown health statuses are rendered as coverage notes and do not create hard
   `data_gaps`.
7. Source hash changes when dataset semantic profile or publish status changes.
8. Session context writer includes `company_data_context` markdown and writes
   JSON trace files.
9. No base public table names or credentials appear in `pack_markdown`.
10. Missing pack falls back gracefully and does not break chat startup.

## Rollout

Implementation should proceed in small steps:

1. Add persistence schema and repository.
2. Add pack builder from existing metadata and stats.
3. Add markdown renderer.
4. Add session integration.
5. Add on-demand generation fallback.
6. Add refresh/invalidation hooks.
7. Add tests and update docs.

No user-facing UI is required in this change beyond the existing data connection
semantic publish/edit flow.

## Open Decisions Resolved

- Pack type is `company_data_context`, not `boss_analysis_context`.
- Use cached table plus async refresh, not purely per-chat generation.
- Reuse existing dataset publish/semantic confirmation flow.
- Do not create a new candidate-field confirmation UI.
- Published datasets are the stable context; unpublished data is exploration
  candidate only.

## Self-Review

- No placeholders or TBD items remain.
- Scope is one implementation unit: build and use a cached company data context
  pack.
- The design does not contradict the existing generic-agent V1 direction.
- The design avoids customer-specific hard-coding and avoids a duplicate
  semantic-confirmation UI.
