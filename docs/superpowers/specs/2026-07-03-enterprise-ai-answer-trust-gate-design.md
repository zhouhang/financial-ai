# Enterprise AI Answer Trust Gate Design

Date: 2026-07-03

## Summary

Add a lightweight answer trust layer to `enterprise_ai_assistant`.

The current enterprise AI path intentionally uses a generic agent for speed and
flexibility. That means some data inaccuracies are inevitable: wrong time
口径, incomplete data, partial cost coverage, stale collection, field ambiguity,
or model-selected SQL that is reasonable but not the best business口径.

This design does not try to guarantee 100% correctness. Instead, it makes
accuracy risk visible and controllable before the answer reaches the customer.
It adds a programmatic `Risk Classifier`, `Trust Gate`, and `Answer Policy`
around the existing Claude Agent SDK flow. The agent remains the flexible
analysis engine; the trust layer is a narrow, deterministic guardrail that runs
cheap aggregate anchors, classifies differences, and adjusts the final answer
when confidence is low.

Selected direction: **B-light**: trust-first for business-critical questions,
but only with lightweight programmatic aggregate checks by default. Deep
detail-level diff is triggered only when aggregate anchors find a material
difference.

## Goals

1. Preserve the current generic-agent experience and flexible natural-language
   analysis.
2. Reduce trust damage from confident-but-wrong answers.
3. Detect high-risk questions before the agent runs.
4. Run cheap, deterministic aggregate checks for revenue, refund, cost, fee,
   profit, and reconciliation-style questions.
5. Classify differences into green, yellow, red, blocked, or unavailable.
6. Make final answers explain口径, data coverage, missing inputs, and trust
   status without exposing low-level implementation details.
7. Keep normal latency acceptable. Medium/high-risk questions may spend an
   extra 1-3 seconds on verification, but should not double total agent time in
   ordinary cases.
8. Persist `risk_plan`, `trust_report`, and anchor results for debugging and
   customer-support traceability.

## Non-Goals

1. Do not replace Claude Agent SDK or the generic agent execution path.
2. Do not reintroduce a full controlled Query IR/compiler in this phase.
3. Do not make Trust Gate a universal verifier for every possible question.
4. Do not run detail-level diff for every answer.
5. Do not let the LLM generate Trust Gate SQL.
6. Do not hide uncertainty to make answers look cleaner.
7. Do not hard-code one customer's business logic.口径 templates may be
   domain-aware, but they must stay generic and reusable.

## Existing Flow

Current flow:

```text
user question
  -> enterprise_ai_assistant
  -> write context.md / question.md / company_data_context.json
  -> Claude Agent SDK + DeepSeek
  -> agent queries readonly current-company views through tools/query.mjs
  -> agent writes scripts/results
  -> final answer streamed, persisted, and shown in finance-web
```

The new trust layer enhances this flow. It does not replace it.

New flow:

```text
user question
  -> Risk Classifier
  -> write context.md / question.md / company_data_context.json / risk_plan.json
  -> Claude Agent SDK + DeepSeek
  -> agent analysis and candidate final answer
  -> Trust Gate runs programmatic aggregate anchors
  -> Answer Policy adjusts or annotates final answer
  -> persist final answer + risk/trust artifacts
```

## Core Concepts

### Risk Plan

`risk_plan.json` is written into the session workspace before the agent starts.
It tells the agent and service how risky this question is and what verification
is expected.

Example:

```json
{
  "risk_level": "high",
  "topic": "revenue_reconciliation",
  "default_date_basis": "settlement",
  "required_checks": [
    "order_revenue_anchor",
    "bill_revenue_anchor"
  ],
  "diff_policy": {
    "green_abs": 10,
    "green_rate": 0.0005,
    "red_abs": 500,
    "red_rate": 0.005
  }
}
```

### Trust Report

`trust_report.json` is produced after the agent generates the candidate answer
and before the final answer is released.

Example:

```json
{
  "status": "green",
  "verification_status": "completed",
  "checks": [
    {
      "name": "订单收入 vs 收支明细入账收入",
      "left_label": "店铺订单买家实付",
      "right_label": "收支明细入账交易货款",
      "left_amount": 277786.89,
      "right_amount": 277781.82,
      "diff_amount": -5.07,
      "diff_rate": -0.000018,
      "date_basis": "settlement",
      "likely_reason": "少量跨日入账或时间归属差异"
    }
  ],
  "answer_policy": "answer_with_brief_note"
}
```

### Answer Policy

The answer policy decides how the candidate answer is handled:

- `pass`: answer can be returned as-is.
- `append_note`: answer is returned with a trust/caveat note.
- `downgrade_to_connected_scope`: answer must be reframed as connected-scope,
  not complete profit or complete company-wide truth.
- `block_definitive_answer`: do not present one definitive number; explain the
  material conflict and next confirmation step.
- `verification_unavailable`: keep the candidate answer but clearly state that
  automatic cross-check did not complete.

## Risk Classifier

V1 uses deterministic rules. LLM may help later, but must not be the only source
of risk classification.

### Risk Levels

`low`

- Single-source lookup or drilldown.
- Non-critical detail ranking.
- No profit, reconciliation, cross-source, or decision language.
- Examples:
  - "退款最高的 10 个订单"
  - "有哪些数据集"
  - "某个店铺订单数"

Policy: run the agent analysis only. No extra Trust Gate check by default.

`medium`

- Amount aggregates, rankings, or trends that are not explicitly profit or
  reconciliation questions.
- Examples:
  - "本月收入多少"
  - "按店铺看收入排名"
  - "退款金额按店铺排名"

Policy: run the main analysis and 1 lightweight aggregate anchor when a usable
anchor exists.

`high`

- Explicit reconciliation language:
  - 核对, 对账, 差异, 是否一致, 为什么不一致, 校验, 验证.
- Profit-sensitive language:
  - 利润, 毛利, 净利润, 亏损, 成本, 费用率, 毛利率.
- Cross-source analysis:
  - 订单和账单, 收入和收支, 平台费, 成本, 退款和收入.
- Business decision language:
  - 哪个店要关, 哪个渠道不赚钱, 投不投, 异常, 下降原因.

Policy: Trust Gate must run aggregate anchors. Profit questions must first check
data completeness.

`blocked`

- The requested metric cannot be supported by available connected data.
- The main data source is unhealthy and there is no reliable fallback.
- Complete profit is requested but key inputs are missing.

Policy: do not present a definitive complete number. Answer what is available
under an explicit connected-scope label, or explain that the requested metric is
currently unavailable.

## Supported V1 Checks

V1 focuses on four high-value check families.

### Revenue Checks

Order revenue anchor:

- Count orders.
- Sum buyer-paid amount.
- Sum refund amount if present.
- Compute connected-scope net amount when appropriate.

Bill revenue anchor:

- Sum settlement/bill income amount.
- Default date basis is settlement:账期, 打款时间, 确认收货时间, or equivalent
  bill/settlement date fields.
- Use order date only if the user explicitly asks for 下单时间口径.

### Refund Checks

- Order-side refund amount.
- Bill-side refund amount when bill data contains refund fields.
- Difference classification by amount and rate.

### Cost/Fee Coverage Checks (Phase 2)

Deferred to Phase 2 (see Rollout). In V1, profit completeness is decided at
classification time from `company_data_context.dataGaps`; the
`cost_fee_coverage_anchor` check name is reserved as a marker and the anchor
planner intentionally skips it.

These are coverage checks, not complete profit calculators:

- Does a cost dataset or cost field exist?
- Which stores/date ranges are covered?
- Does fee/platform-fee/commission/marketing-fee data exist?
- Which stores/date ranges are covered?
- Does coverage match the revenue universe?

If cost/fee coverage is partial, the final answer must say connected-scope
毛利/经营结果, not complete净利润.

### Reconciliation Checks

For explicit reconciliation questions:

- Run source A aggregate.
- Run source B aggregate.
- Compute difference amount and difference rate.
- Only if red, optionally trigger or recommend detail-level diff.

V1 does not default to row-level matching because that is slower and can become
a new source of口径 drift. Row-level diff is a second phase after aggregate red.

## Difference Classification

Default thresholds:

- `green`: `abs(diff) < 10` or `abs(diff_rate) < 0.05%`
- `yellow`: `10 <= abs(diff) <= 500` or `abs(diff_rate) < 0.5%`
- `red`: `abs(diff) > 500` and `abs(diff_rate) > 0.5%`
- `blocked`: required data is missing or coverage is materially mismatched
- `single_source`: only one aggregate anchor completed, so no cross-check exists
- `unavailable`: Trust Gate failed or timed out

Green is an endorsement and requires all of the following; otherwise the status
is downgraded (绿灯宁缺毋滥):

1. A completed order-side and bill-side anchor pair over the same analysis
   scope (date window + optional shop filter, from `analysis_scope.json`).
   A single completed anchor yields `single_source`, never green.
2. At least one side matched rows. Both anchors matching zero rows yields
   `unavailable` — a wrong shop or date filter zeroes both sides symmetrically
   and a 0-vs-0 diff must not read as green.
3. A bounded analysis scope. When no explicit date range exists and dataset
   ranges have no usable intersection (`unbounded`), a green diff is capped at
   yellow with an explicit 全量累计口径 note.

`red` requires both absolute and relative difference to be material. This avoids
overreacting to tiny rates in high-volume businesses and avoids ignoring
meaningful differences in smaller stores.

Thresholds should be configurable by tenant or later by metric family. V1 can
start with the defaults above.

## Answer Behavior

### Green

Return the answer normally with a short trust note.

Example:

```text
交叉核对差异 5.07 元，差异率约 0.002%，属于极小差异，不影响本期间收入判断。本次采用入账口径。
```

### Yellow

Return the answer, but explain the difference and possible口径原因.

### Red

Do not present a single definitive answer as if it were settled.

Example:

```text
发现明显口径差异，暂不建议直接采用单一收入数。

按店铺订单口径，买家实付金额为 277,786.89 元；按收支明细入账口径，同期交易货款为 180,000.00 元，两者差异 97,786.89 元，差异率 35.2%。

当前可以确认的是订单侧收入；但用于财务结算或利润分析前，需要先确认收支明细是否完整，以及本题应采用订单口径还是入账口径。
```

### Blocked

For complete profit questions with incomplete inputs:

```text
不能计算完整净利润。当前已接入口径下，可以计算部分店铺毛利；但成本仅覆盖部分店铺，平台费只覆盖部分数据，推广费、人工、税费未接入。因此这个数字不能作为公司完整净利润。
```

### Single Source

Only one anchor completed (the other source has no usable dataset/field, or its
query failed). Keep the candidate answer, but do not imply a cross-check
happened:

```text
可信度说明：本次结果仅基于单一数据源统计（校验窗口 2026-06-01 至 2026-06-30），未能与第二数据源交叉核对。用于经营参考可以；用于结算或财务确认前，建议接入或核对对应的入账/账单数据。
```

### Verification Unavailable

Trust Gate failure must not erase a successful agent analysis. It returns the
candidate answer with a caveat:

```text
可信度说明：本次主结果来自当前公司订单数据，但自动交叉校验未完成，因此未能与收支明细入账金额做二次核对。用于经营趋势判断可以参考；用于结算或财务确认前，请再核对收支明细入账金额。
```

## Performance Strategy

The trust layer must avoid making every question twice as slow.

Measured local examples on current data:

- Single-store order revenue aggregate: about 10ms.
- Single-store bill income aggregate: about 11ms.
- Single-store order-vs-bill aggregate match, around 3,800 rows: about 33ms.
- All-store order revenue group aggregate: about 183ms.
- All-store bill income group aggregate: about 491ms.

The main latency risk is not SQL aggregation; it is adding extra LLM tool turns.
Therefore V1 Trust Gate must be service-side and template-driven, not
agent-driven.

Targets:

- `low`: no Trust Gate; no added latency.
- `medium`: 1 aggregate anchor; target extra latency under 1 second.
- `high`: 2-4 aggregate anchors; target extra latency 1-3 seconds.
- `red`: detail-level diff may be slower and is acceptable because it prevents
  a trust-damaging answer.

Each anchor should have a timeout, for example 2-3 seconds. Timeout yields
`verification_unavailable`, not a blocked app response.

## Date Basis Policy

This policy is part of Trust Gate and must be visible in final answers.

For order data:

- Use the user's requested date field when explicit.
- Otherwise use the most appropriate business date in the dataset context:
  usually order creation/payment date for order-side GMV.

For bill/settlement data:

- Default to settlement basis:账期, 打款时间, 确认收货时间, 入账时间, or
  equivalent settlement date.
- Use 下单时间 only when the user explicitly requests 下单时间口径.

Reason: bill/settlement systems often include records whose order time crosses
calendar-day boundaries while settlement belongs to the target账期. Using order
time for bill-side verification can create small false differences.

Example from local data:

- Settlement basis: `277,781.82`
- Order-time basis: `277,780.91`
- Difference: `0.91`, from one record that was ordered at `2026-05-31 23:59:35`
  but settled at `2026-06-01 00:00:18`.

## Artifacts And Persistence

For each run, write:

- `risk_plan.json`
- `analysis_scope.json` (extracted date window, date basis, shop filter, and
  scope confidence — the single source of truth all anchors must share)
- `trust_report.json`
- `anchor_*.json` for each aggregate anchor result

Persist summary metadata on the assistant message or run:

```json
{
  "risk_level": "high",
  "trust_status": "green",
  "verification_status": "completed",
  "answer_policy": "append_note"
}
```

Artifacts are for debugging and support. The UI final answer should show
business-facing trust notes, not internal SQL, file paths, or table names.

## Integration Points

Suggested modules under `finance-agents/enterprise_ai_assistant/src`:

```text
answerTrust/
  riskClassifier.ts
  riskPlanWriter.ts
  anchorPlanner.ts
  anchors/
    revenueAnchors.ts
    refundAnchors.ts
    coverageAnchors.ts
  trustGate.ts
  answerPolicy.ts
  types.ts
```

Session startup:

1. Resolve `company_data_context`.
2. Classify risk.
3. Write `risk_plan.json`.
4. Include a short risk summary in `context.md`.

After runtime:

1. Collect the candidate final answer and result artifacts.
2. Run Trust Gate if risk plan requires it.
3. Apply Answer Policy.
4. Persist final answer and trust metadata.

## Testing

Unit tests:

- Risk classifier keyword and context rules.
- Date-basis policy for settlement versus order time.
- Difference classification thresholds.
- Answer policy outputs for green, yellow, red, blocked, unavailable.
- Anchor SQL builders use only approved templates and parameters.

Integration tests:

- Medium revenue question produces a risk plan and runs a bill/order anchor.
- High reconciliation question produces green/yellow/red trust reports.
- Profit question with partial cost coverage downgrades to connected-scope.
- Trust Gate timeout returns `verification_unavailable` and keeps the candidate
  answer with a caveat.

Regression fixtures:

- Small settlement-vs-order-date crossing example with a `0.91` difference.
- Red revenue mismatch example.
- Partial cost coverage example.

## Rollout

Phase 1:

- Add risk classification and risk artifacts.
- Add revenue/refund aggregate anchors.
- Append green/yellow/unavailable notes.

Phase 2:

- Add cost/fee coverage anchors and profit blocked/downgrade policies.
- Persist trust metadata and expose minimal support diagnostics.

Phase 3:

- Add red-triggered detail diff suggestions or automated detail diff.
- Add tenant/metric-specific thresholds.
- Use accumulated trust reports to discover common口径 gaps and improve
  `company_data_context`.

## Open Decisions

1. Whether the final answer rewrite after Trust Gate should be deterministic
   template-only or may ask the agent to rewrite using `trust_report`. V1 should
   prefer deterministic append/downgrade templates for speed and stability.
2. Whether thresholds should be global in config or stored per company. V1 can
   use global defaults.
3. Whether UI should show a compact trust badge. V1 can start with text in the
   final answer.

## Spec Self-Review

- No placeholder requirements remain.
- The design preserves the existing Claude Agent SDK flow and does not replace
  it.
- Trust Gate is intentionally narrow: aggregate anchors first, detail diff only
  after red.
- The failure mode is explicit: keep the candidate answer with a verification
  unavailable caveat.
- Scope is one implementation unit inside `enterprise_ai_assistant`, with no
  dependency on `data-agent`.
