# Enterprise AI Answer Trust Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a lightweight deterministic trust layer around the existing enterprise AI assistant so high-risk financial answers are risk-classified, cross-checked with cheap aggregate anchors, and returned with the right confidence policy.

**Architecture:** Keep Claude Agent SDK + DeepSeek as the flexible analysis runtime. Add a focused `answerTrust/` package that creates `risk_plan.json` and `analysis_scope.json` before the runtime, runs service-side anchor queries after the runtime candidate answer, and applies a deterministic answer policy before streaming and persisting the final answer. All anchor queries must use the same extracted date window and shop filter; anchors without a usable scope must not produce a green trust result. Use the existing company-scoped readonly query gateway and stable session workspace; do not add a Query IR compiler.

**Tech Stack:** TypeScript, Express, Vitest, PostgreSQL readonly views through `ReadonlyQueryGateway`, existing `company_data_context` pack, existing `enterprise_ai_session/message/run/artifact` tables.

---

## File Structure

Create these files:

- `finance-agents/enterprise_ai_assistant/src/answerTrust/types.ts`
  - Shared risk, anchor, trust report, and policy types.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/diffPolicy.ts`
  - Green/yellow/red/unavailable classification.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/riskClassifier.ts`
  - Deterministic question classifier.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/scopeExtractor.ts`
  - Extracts date window, shop filter, and date-basis confidence for anchor queries.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/riskPlanWriter.ts`
  - Writes `risk_plan.json` and `analysis_scope.json`; renders a compact context section.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/fieldSelectors.ts`
  - Selects datasets and fields from `CompanyDataContextPack`.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/anchorPlanner.ts`
  - Converts a risk plan and company context into anchor query jobs.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/revenueAnchors.ts`
  - Builds order revenue and bill revenue aggregate SQL templates.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/refundAnchors.ts`
  - Builds refund aggregate SQL templates.
  - Note: cost/fee coverage anchors (`coverageAnchors.ts`) are Phase 2 per the design
    rollout. V1 keeps the `cost_fee_coverage_anchor` check name as a marker only:
    profit completeness is decided at classify time from `dataGaps`, and the anchor
    planner intentionally skips this check.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/trustGate.ts`
  - Runs planned anchors through the readonly query gateway and produces `trust_report.json`.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/answerPolicy.ts`
  - Applies deterministic final-answer notes, downgrade, block, or unavailable policy.
- `finance-agents/enterprise_ai_assistant/src/answerTrust/artifactWriter.ts`
  - Writes trust artifacts to the workspace and optionally records DB artifact rows.

Modify these files:

- `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`
  - Accept and write `risk_plan.json` and `analysis_scope.json`; add an answer trust section to `context.md`.
- `finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts`
  - Return prepared context and risk plan from `prepareSessionQuestion`.
- `finance-agents/enterprise_ai_assistant/src/runtime/types.ts`
  - No runtime contract change; server buffers final-answer deltas.
- `finance-agents/enterprise_ai_assistant/src/server.ts`
  - Buffer candidate final answer, run Trust Gate after runtime, stream the adjusted final answer once, and persist trust metadata.
- `finance-agents/enterprise_ai_assistant/src/index.ts`
  - Wire `AnswerTrustService`, `ReadonlyQueryGateway`, and `PostgresArtifactRepository`.
- `finance-agents/enterprise_ai_assistant/src/db/queryGateway.ts`
  - Allow `regexp_replace`, `replace`, and `left` so numeric and date JSON strings can be safely normalized by templates.
- `finance-agents/enterprise_ai_assistant/src/artifacts/artifactRepository.ts`
  - Reuse existing `result_json` artifact type; no schema change required.

Add these tests:

- `finance-agents/enterprise_ai_assistant/tests/answerTrustRiskClassifier.test.ts`
- `finance-agents/enterprise_ai_assistant/tests/answerTrustDiffPolicy.test.ts`
- `finance-agents/enterprise_ai_assistant/tests/answerTrustScopeExtractor.test.ts`
- `finance-agents/enterprise_ai_assistant/tests/answerTrustRiskPlanWriter.test.ts`
- `finance-agents/enterprise_ai_assistant/tests/answerTrustAnchorPlanner.test.ts`
- `finance-agents/enterprise_ai_assistant/tests/answerTrustTrustGate.test.ts`
- `finance-agents/enterprise_ai_assistant/tests/answerTrustAnswerPolicy.test.ts`
- Extend `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts`
- Extend `finance-agents/enterprise_ai_assistant/tests/queryGateway.test.ts`
- Extend `finance-agents/enterprise_ai_assistant/tests/health.test.ts`

---

### Task 1: Core Types, Scope Extractor, Risk Classifier, And Diff Policy

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/types.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/scopeExtractor.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/diffPolicy.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/riskClassifier.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/answerTrustDiffPolicy.test.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/answerTrustScopeExtractor.test.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/answerTrustRiskClassifier.test.ts`

- [x] **Step 1: Write failing diff policy tests**

Create `finance-agents/enterprise_ai_assistant/tests/answerTrustDiffPolicy.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import { classifyDifference } from '../src/answerTrust/diffPolicy.js';

describe('classifyDifference', () => {
  it('marks tiny amount or tiny rate differences green', () => {
    expect(classifyDifference({ leftAmount: 277786.89, rightAmount: 277781.82 })).toMatchObject({
      status: 'green',
      diffAmount: -5.07,
    });
    expect(classifyDifference({ leftAmount: 10000000, rightAmount: 10000020 }).status).toBe('green');
  });

  it('marks moderate differences yellow', () => {
    const result = classifyDifference({ leftAmount: 100000, rightAmount: 99800 });
    expect(result.status).toBe('yellow');
    expect(result.diffAmount).toBe(-200);
  });

  it('marks material absolute and relative differences red', () => {
    const result = classifyDifference({ leftAmount: 277786.89, rightAmount: 180000 });
    expect(result.status).toBe('red');
    expect(result.diffAmount).toBe(-97786.89);
    expect(result.diffRate).toBeLessThan(-0.3);
  });

  it('returns unavailable when one side is missing', () => {
    expect(classifyDifference({ leftAmount: null, rightAmount: 100 }).status).toBe('unavailable');
  });
});
```

- [x] **Step 2: Write failing scope extractor tests**

Create `finance-agents/enterprise_ai_assistant/tests/answerTrustScopeExtractor.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import { extractAnalysisScope } from '../src/answerTrust/scopeExtractor.js';
import type { CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';

const pack: CompanyDataContextPack = {
  packType: 'company_data_context',
  companyId: 'company-1',
  generatedAt: '2026-07-03T00:00:00.000Z',
  sourceHash: 'hash-1',
  datasets: [
    {
      datasetId: 'orders',
      datasetCode: 'orders',
      datasetName: '订单明细',
      businessName: '订单明细',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'sold_orders',
      grain: 'order',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '',
      columns: [],
      keyFields: [],
      lowConfidenceFields: [],
      stats: { rowCount: 10, activeCount: 10, bizDateCount: 90, dateRange: ['2026-04-01', '2026-06-30'], dataCutoff: '2026-07-01' },
      usage: { usedByReconCount: 0, usedByProcCount: 0, usedByGenericCount: 0, usedByExecutionCount: 0 },
    },
    {
      datasetId: 'bills',
      datasetCode: 'bills',
      datasetName: '收支明细',
      businessName: '收支明细',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'settlement_bill',
      grain: 'bill_line',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '',
      columns: [],
      keyFields: [],
      lowConfidenceFields: [],
      stats: { rowCount: 10, activeCount: 10, bizDateCount: 30, dateRange: ['2026-06-01', '2026-06-30'], dataCutoff: '2026-07-01' },
      usage: { usedByReconCount: 0, usedByProcCount: 0, usedByGenericCount: 0, usedByExecutionCount: 0 },
    },
  ],
  availableAnalysis: ['收入分析'],
  dataGaps: [],
  queryExamples: [],
};

describe('extractAnalysisScope', () => {
  it('extracts explicit month as a closed-open date window', () => {
    const scope = extractAnalysisScope({
      question: '6月订单和收支明细差异多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    });

    expect(scope.dateRange).toEqual({ start: '2026-06-01', endExclusive: '2026-07-01' });
    expect(scope.scopeConfidence).toBe('explicit');
  });

  it('leaves scope unbounded when no date is explicit; anchor planner will resolve selected dataset intersection', () => {
    const scope = extractAnalysisScope({
      question: '订单和收支明细差异多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    });

    expect(scope.dateRange).toBeNull();
    expect(scope.scopeConfidence).toBe('unbounded');
  });

  it('extracts an explicit shop name when the question contains one', () => {
    const scope = extractAnalysisScope({
      question: '博宽服务专营店6月收入多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    });

    expect(scope.shopFilter).toEqual({ shopName: '博宽服务专营店', confidence: 'explicit' });
  });

  it('uses order date basis only when explicitly requested', () => {
    expect(extractAnalysisScope({
      question: '按下单时间看6月收入',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).dateBasis).toBe('order');
  });

  it('resolves a bare month later than the current month to last year', () => {
    const scope = extractAnalysisScope({
      question: '12月收入多少',
      companyDataContext: pack,
      now: new Date('2026-01-05T12:00:00+08:00'),
    });

    expect(scope.dateRange).toEqual({ start: '2025-12-01', endExclusive: '2026-01-01' });
  });

  it('computes 本月 in Asia/Shanghai even when the process runs in UTC', () => {
    // 2026-07-01 00:30 +08:00 == 2026-06-30 16:30 UTC；本月必须是 7 月。
    const scope = extractAnalysisScope({
      question: '本月收入多少',
      companyDataContext: pack,
      now: new Date('2026-06-30T16:30:00.000Z'),
    });

    expect(scope.dateRange).toEqual({ start: '2026-07-01', endExclusive: '2026-08-01' });
  });

  it('strips leading colloquial noise from shop names and ignores bare 店 suffix', () => {
    const scoped = extractAnalysisScope({
      question: '帮我看下博宽服务专营店6月收入',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    });
    expect(scoped.shopFilter).toEqual({ shopName: '博宽服务专营店', confidence: 'explicit' });

    expect(extractAnalysisScope({
      question: '看下博宽店收入',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).shopFilter).toBeNull();
  });
});
```

- [x] **Step 3: Write failing risk classifier tests**

Create `finance-agents/enterprise_ai_assistant/tests/answerTrustRiskClassifier.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import { classifyQuestionRisk } from '../src/answerTrust/riskClassifier.js';
import type { CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';

const basePack: CompanyDataContextPack = {
  packType: 'company_data_context',
  companyId: 'company-1',
  generatedAt: '2026-07-03T00:00:00.000Z',
  sourceHash: 'hash-1',
  datasets: [],
  availableAnalysis: ['收入分析', '退款分析'],
  dataGaps: [],
  queryExamples: [],
};

describe('classifyQuestionRisk', () => {
  it('classifies detail lookup as low risk', () => {
    expect(classifyQuestionRisk({ question: '退款最高的10个订单', companyDataContext: basePack })).toMatchObject({
      riskLevel: 'low',
      topic: 'detail_lookup',
      requiredChecks: [],
    });
  });

  it('classifies amount aggregate as medium risk', () => {
    expect(classifyQuestionRisk({ question: '本月收入多少', companyDataContext: basePack })).toMatchObject({
      riskLevel: 'medium',
      topic: 'revenue',
      requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
    });
  });

  it('classifies reconciliation and profit questions as high risk', () => {
    expect(classifyQuestionRisk({ question: '订单和收支明细差异多少', companyDataContext: basePack }).riskLevel).toBe('high');
    expect(classifyQuestionRisk({ question: '这个月利润为什么下降', companyDataContext: basePack }).riskLevel).toBe('high');
  });

  it('blocks complete profit when context says cost is missing', () => {
    const pack = {
      ...basePack,
      dataGaps: [{ type: 'missing_metric' as const, metric: '完整成本', message: '未发现成本字段' }],
    };
    expect(classifyQuestionRisk({ question: '这个月净利润多少', companyDataContext: pack })).toMatchObject({
      riskLevel: 'blocked',
      topic: 'profit',
    });
  });
});
```

- [x] **Step 4: Run tests to verify they fail**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustDiffPolicy.test.ts tests/answerTrustScopeExtractor.test.ts tests/answerTrustRiskClassifier.test.ts
```

Expected: FAIL because `answerTrust/*` modules do not exist.

- [x] **Step 5: Add types**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/types.ts`:

```typescript
import type { CompanyDataContextPack } from '../context/companyDataContextTypes.js';
import type { ReadonlyQueryResult } from '../db/queryGateway.js';

export type AnswerRiskLevel = 'low' | 'medium' | 'high' | 'blocked';
export type AnswerTrustStatus = 'green' | 'yellow' | 'red' | 'blocked' | 'single_source' | 'unavailable';
export type VerificationStatus = 'not_required' | 'completed' | 'single_source' | 'unavailable';
export type AnswerTrustTopic =
  | 'detail_lookup'
  | 'revenue'
  | 'refund'
  | 'profit'
  | 'reconciliation'
  | 'decision'
  | 'general';

export type RequiredTrustCheck =
  | 'order_revenue_anchor'
  | 'bill_revenue_anchor'
  | 'order_refund_anchor'
  | 'bill_refund_anchor'
  | 'cost_fee_coverage_anchor';

export type DateBasis = 'settlement' | 'order' | 'record_biz_date';
export type ScopeConfidence = 'explicit' | 'intersection' | 'unbounded';

export interface AnalysisDateRange {
  start: string;
  endExclusive: string;
}

export interface ShopFilter {
  shopName: string;
  confidence: 'explicit';
}

export interface AnalysisScope {
  dateRange: AnalysisDateRange | null;
  dateBasis: DateBasis;
  scopeConfidence: ScopeConfidence;
  shopFilter: ShopFilter | null;
  notes: string[];
}

export interface DiffPolicy {
  greenAbs: number;
  greenRate: number;
  redAbs: number;
  redRate: number;
}

export const DEFAULT_DIFF_POLICY: DiffPolicy = {
  greenAbs: 10,
  greenRate: 0.0005,
  redAbs: 500,
  redRate: 0.005,
};

export interface AnswerRiskPlan {
  riskLevel: AnswerRiskLevel;
  topic: AnswerTrustTopic;
  defaultDateBasis: DateBasis;
  analysisScope: AnalysisScope;
  requiredChecks: RequiredTrustCheck[];
  diffPolicy: DiffPolicy;
  reasons: string[];
  blockedReason?: string;
}

export interface DifferenceClassification {
  status: AnswerTrustStatus;
  diffAmount: number | null;
  diffRate: number | null;
}

export interface AnchorQueryPlan {
  id: string;
  check: RequiredTrustCheck;
  label: string;
  sql: string;
  params: unknown[];
  amountField: string;
  dateBasis: DateBasis;
  scope: AnalysisScope;
}

export interface AnchorRunResult {
  id: string;
  check: RequiredTrustCheck;
  label: string;
  status: 'completed' | 'unavailable';
  amount: number | null;
  rowCount: number;
  dateBasis: DateBasis;
  scope: AnalysisScope;
  raw?: ReadonlyQueryResult;
  errorMessage?: string;
}

export interface TrustCheckResult {
  name: string;
  leftLabel: string;
  rightLabel: string;
  leftAmount: number | null;
  rightAmount: number | null;
  diffAmount: number | null;
  diffRate: number | null;
  dateBasis: DateBasis;
  status: AnswerTrustStatus;
  likelyReason: string;
}

export type AnswerPolicyAction =
  | 'pass'
  | 'append_note'
  | 'downgrade_to_connected_scope'
  | 'block_definitive_answer'
  | 'single_source_note'
  | 'verification_unavailable';

export interface TrustReport {
  status: AnswerTrustStatus;
  verificationStatus: VerificationStatus;
  riskPlan: AnswerRiskPlan;
  checks: TrustCheckResult[];
  anchors: AnchorRunResult[];
  answerPolicy: AnswerPolicyAction;
  generatedAt: string;
}

export interface TrustGateInput {
  companyId: string;
  question: string;
  candidateAnswer: string;
  companyDataContext: CompanyDataContextPack | null;
  riskPlan: AnswerRiskPlan;
}
```

- [x] **Step 6: Add scope extractor implementation**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/scopeExtractor.ts`:

```typescript
import type { CompanyDataContextPack } from '../context/companyDataContextTypes.js';
import type { AnalysisScope, DateBasis } from './types.js';

export function extractAnalysisScope(input: {
  question: string;
  companyDataContext: CompanyDataContextPack | null;
  now?: Date;
}): AnalysisScope {
  const now = input.now || new Date();
  const dateRange = extractExplicitDateRange(input.question, now);
  const scopeConfidence = dateRange ? 'explicit' : 'unbounded';
  const dateBasis = extractDateBasis(input.question);
  const shopName = extractShopName(input.question);
  const notes: string[] = [];

  if (!dateRange) {
    notes.push('未识别到明确时间范围；如需要自动交叉校验，锚点规划会在选中两侧数据集后尝试使用两侧日期交集。');
  }
  if (dateBasis === 'order') {
    notes.push('用户明确要求下单时间口径。');
  }

  return {
    dateRange,
    dateBasis,
    scopeConfidence,
    shopFilter: shopName ? { shopName, confidence: 'explicit' } : null,
    notes,
  };
}

const SHANGHAI_OFFSET_MS = 8 * 3600 * 1000;

/** 业务时区固定 Asia/Shanghai:把 now 平移 +08:00 后统一用 getUTC* 取年月，
 *  避免容器 TZ=UTC 时"本月"在月初的前 8 小时算错月份。 */
function shanghaiParts(now: Date): { year: number; month: number } {
  const shifted = new Date(now.getTime() + SHANGHAI_OFFSET_MS);
  return { year: shifted.getUTCFullYear(), month: shifted.getUTCMonth() };
}

function extractExplicitDateRange(question: string, now: Date): AnalysisScope['dateRange'] {
  const today = shanghaiParts(now);
  if (/本月|这个月/.test(question)) {
    return monthRange(today.year, today.month);
  }
  if (/上月|上个月/.test(question)) {
    return monthRange(today.year, today.month - 1);
  }
  const monthMatch = question.match(/(?<!\d)(\d{1,2})\s*月(?!\d)/);
  if (monthMatch) {
    const monthNumber = Number(monthMatch[1]);
    if (monthNumber >= 1 && monthNumber <= 12) {
      // 裸月份指"最近一个不晚于当前的该月份"：1 月问"12月"要落到去年 12 月，
      // 而不是解析成今年 12 月（未来窗口 → 0 行 → 假绿）。
      const year = monthNumber - 1 > today.month ? today.year - 1 : today.year;
      return monthRange(year, monthNumber - 1);
    }
  }
  const dayRange = question.match(/(\d{4}-\d{2}-\d{2})\s*(?:到|至|-)\s*(\d{4}-\d{2}-\d{2})/);
  if (dayRange) {
    return {
      start: dayRange[1],
      endExclusive: addDays(dayRange[2], 1),
    };
  }
  return null;
}

function extractDateBasis(question: string): DateBasis {
  if (/下单时间|订单创建时间|创建时间|order\s*time/i.test(question)) {
    return 'order';
  }
  return 'settlement';
}

const SHOP_NAME_LEADING_NOISE = /^(?:请问|帮我|看下|看看|查下|查查|查一下|统计|一下|那个|我们|我家|的)+/;

/** 只认带明确店铺后缀的名称（不含裸"店"，太容易把动宾短语吞进来），
 *  并剥掉常见口语前缀。错误的店铺过滤会让两侧锚点同时查成 0 行，
 *  叠加 Trust Gate 的 0 行守卫兜底，这里仍要尽量少产生假过滤。 */
function extractShopName(question: string): string {
  const match = question.match(/([\p{Script=Han}A-Za-z0-9（）()·_-]{2,40}(?:旗舰店|专营店|专卖店|官方店|小店))/u);
  if (!match) return '';
  return match[1].replace(SHOP_NAME_LEADING_NOISE, '');
}

function monthRange(year: number, zeroBasedMonth: number): AnalysisScope['dateRange'] {
  const start = new Date(Date.UTC(year, zeroBasedMonth, 1));
  const end = new Date(Date.UTC(year, zeroBasedMonth + 1, 1));
  return {
    start: formatDate(start),
    endExclusive: formatDate(end),
  };
}

function addDays(date: string, days: number): string {
  const value = new Date(`${date}T00:00:00.000Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return formatDate(value);
}

function formatDate(date: Date): string {
  return date.toISOString().slice(0, 10);
}
```

- [x] **Step 7: Add diff policy implementation**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/diffPolicy.ts`:

```typescript
import {
  DEFAULT_DIFF_POLICY,
  type DifferenceClassification,
  type DiffPolicy,
} from './types.js';

export function classifyDifference(input: {
  leftAmount: number | null;
  rightAmount: number | null;
  policy?: DiffPolicy;
}): DifferenceClassification {
  if (!isFiniteNumber(input.leftAmount) || !isFiniteNumber(input.rightAmount)) {
    return { status: 'unavailable', diffAmount: null, diffRate: null };
  }

  const policy = input.policy || DEFAULT_DIFF_POLICY;
  const diffAmount = roundMoney(input.rightAmount - input.leftAmount);
  const base = Math.max(Math.abs(input.leftAmount), Math.abs(input.rightAmount), 1);
  const diffRate = diffAmount / base;
  const absDiff = Math.abs(diffAmount);
  const absRate = Math.abs(diffRate);

  if (absDiff < policy.greenAbs || absRate < policy.greenRate) {
    return { status: 'green', diffAmount, diffRate };
  }
  if (absDiff > policy.redAbs && absRate > policy.redRate) {
    return { status: 'red', diffAmount, diffRate };
  }
  return { status: 'yellow', diffAmount, diffRate };
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function roundMoney(value: number): number {
  return Math.round(value * 100) / 100;
}
```

- [x] **Step 8: Add risk classifier implementation**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/riskClassifier.ts`:

```typescript
import type { CompanyDataContextPack } from '../context/companyDataContextTypes.js';
import {
  DEFAULT_DIFF_POLICY,
  type AnswerRiskPlan,
  type RequiredTrustCheck,
} from './types.js';
import { extractAnalysisScope } from './scopeExtractor.js';

const RECON_WORDS = /核对|对账|差异|是否一致|为什么不一致|校验|验证/;
const PROFIT_WORDS = /利润|毛利|净利润|亏损|成本|费用率|毛利率/;
const DECISION_WORDS = /哪个.*(关|停|投)|不赚钱|投不投|异常|下降原因|增长原因/;
const REFUND_WORDS = /退款|退货|refund/i;
const REVENUE_WORDS = /收入|销售额|实收|实付|货款|GMV|成交额|revenue|income|sales/i;
const DETAIL_WORDS = /明细|订单|列表|最高|最低|top|前\d+/i;

export function classifyQuestionRisk(input: {
  question: string;
  companyDataContext: CompanyDataContextPack | null;
  now?: Date;
}): AnswerRiskPlan {
  const question = input.question.trim();
  const reasons: string[] = [];
  const analysisScope = extractAnalysisScope({
    question,
    companyDataContext: input.companyDataContext,
    now: input.now,
  });

  if (PROFIT_WORDS.test(question) && hasBlockingProfitGap(input.companyDataContext)) {
    return {
      riskLevel: 'blocked',
      topic: 'profit',
      defaultDateBasis: analysisScope.dateBasis,
      analysisScope,
      requiredChecks: ['cost_fee_coverage_anchor'],
      diffPolicy: DEFAULT_DIFF_POLICY,
      reasons: ['问题要求完整利润，但当前公司数据上下文存在成本或费用缺口'],
      blockedReason: '完整利润所需的成本、费用或分摊数据未完整接入',
    };
  }

  if (RECON_WORDS.test(question)) {
    reasons.push('问题包含对账或差异校验意图');
    return plan('high', 'reconciliation', ['order_revenue_anchor', 'bill_revenue_anchor'], reasons, analysisScope);
  }

  if (PROFIT_WORDS.test(question)) {
    reasons.push('问题涉及利润、成本、费用或毛利率');
    return plan('high', 'profit', ['order_revenue_anchor', 'bill_revenue_anchor', 'cost_fee_coverage_anchor'], reasons, analysisScope);
  }

  if (DECISION_WORDS.test(question)) {
    reasons.push('问题会影响经营决策');
    return plan('high', 'decision', ['order_revenue_anchor', 'bill_revenue_anchor'], reasons, analysisScope);
  }

  if (DETAIL_WORDS.test(question)) {
    reasons.push('问题偏明细查询或排行，不做金额交叉校验背书');
    return plan('low', 'detail_lookup', [], reasons, analysisScope);
  }

  if (REFUND_WORDS.test(question)) {
    reasons.push('问题涉及退款金额');
    return plan('medium', 'refund', ['order_refund_anchor', 'bill_refund_anchor'], reasons, analysisScope);
  }

  if (REVENUE_WORDS.test(question)) {
    reasons.push('问题涉及收入金额');
    return plan('medium', 'revenue', ['order_revenue_anchor', 'bill_revenue_anchor'], reasons, analysisScope);
  }

  return plan('low', 'general', [], ['未命中高风险财务口径词'], analysisScope);
}

function plan(
  riskLevel: AnswerRiskPlan['riskLevel'],
  topic: AnswerRiskPlan['topic'],
  requiredChecks: RequiredTrustCheck[],
  reasons: string[],
  analysisScope: AnswerRiskPlan['analysisScope'],
): AnswerRiskPlan {
  return {
    riskLevel,
    topic,
    defaultDateBasis: analysisScope.dateBasis,
    analysisScope,
    requiredChecks,
    diffPolicy: DEFAULT_DIFF_POLICY,
    reasons,
  };
}

function hasBlockingProfitGap(pack: CompanyDataContextPack | null): boolean {
  if (!pack) return false;
  return pack.dataGaps.some((gap) =>
    gap.type === 'missing_metric' &&
    /完整成本|成本|平台费|费用|净利润/.test(`${gap.metric} ${gap.message}`),
  );
}
```

- [x] **Step 9: Run tests to verify Task 1 passes**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustDiffPolicy.test.ts tests/answerTrustScopeExtractor.test.ts tests/answerTrustRiskClassifier.test.ts
```

Expected: PASS.

- [ ] **Step 10: Commit Task 1**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/types.ts \
  finance-agents/enterprise_ai_assistant/src/answerTrust/scopeExtractor.ts \
  finance-agents/enterprise_ai_assistant/src/answerTrust/diffPolicy.ts \
  finance-agents/enterprise_ai_assistant/src/answerTrust/riskClassifier.ts \
  finance-agents/enterprise_ai_assistant/tests/answerTrustDiffPolicy.test.ts \
  finance-agents/enterprise_ai_assistant/tests/answerTrustScopeExtractor.test.ts \
  finance-agents/enterprise_ai_assistant/tests/answerTrustRiskClassifier.test.ts
git commit -m "feat: classify enterprise ai answer trust risk"
```

---

### Task 2: Write Risk Plan Into Session Workspace

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/riskPlanWriter.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/answerTrustRiskPlanWriter.test.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts`

- [x] **Step 1: Write failing risk plan writer test**

Create `finance-agents/enterprise_ai_assistant/tests/answerTrustRiskPlanWriter.test.ts`:

```typescript
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { writeRiskPlanFile, renderRiskPlanContext } from '../src/answerTrust/riskPlanWriter.js';
import { buildWorkspacePaths, ensureWorkspace } from '../src/sessions/workspace.js';
import type { AnswerRiskPlan } from '../src/answerTrust/types.js';

const riskPlan: AnswerRiskPlan = {
  riskLevel: 'high',
  topic: 'reconciliation',
  defaultDateBasis: 'settlement',
  analysisScope: {
    dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
    dateBasis: 'settlement',
    scopeConfidence: 'explicit',
    shopFilter: null,
    notes: [],
  },
  requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
  diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
  reasons: ['问题包含差异校验意图'],
};

describe('risk plan writer', () => {
  it('writes risk_plan.json and renders compact context', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-risk-plan-'));
    try {
      const workspace = buildWorkspacePaths({ workRoot: root, companyId: 'company-1', sessionId: 'session-1' });
      await ensureWorkspace(workspace);

      await writeRiskPlanFile({ workspace, riskPlan });

      const raw = await readFile(join(workspace.workDir, 'risk_plan.json'), 'utf-8');
      const scopeRaw = await readFile(join(workspace.workDir, 'analysis_scope.json'), 'utf-8');
      expect(JSON.parse(raw)).toMatchObject({ riskLevel: 'high', topic: 'reconciliation' });
      expect(JSON.parse(scopeRaw)).toMatchObject({ scopeConfidence: 'explicit' });
      expect(renderRiskPlanContext(riskPlan)).toContain('Answer Trust Plan');
      expect(renderRiskPlanContext(riskPlan)).toContain('high');
      expect(renderRiskPlanContext(riskPlan)).toContain('order_revenue_anchor');
      expect(renderRiskPlanContext(riskPlan)).toContain('2026-06-01');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
```

- [x] **Step 2: Extend failing workspace test**

In `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts`, extend the `creates workspace directories and context files` test after reading `question`:

```typescript
      const riskPlan = await readFile(join(workspace.workDir, 'risk_plan.json'), 'utf-8');
      const analysisScope = await readFile(join(workspace.workDir, 'analysis_scope.json'), 'utf-8');

      expect(context).toContain('Answer Trust Plan');
      expect(riskPlan).toContain('"riskLevel"');
      expect(analysisScope).toContain('"scopeConfidence"');
```

Also update the `writeSessionContext` call in that test to include:

```typescript
        riskPlan: {
          riskLevel: 'medium',
          topic: 'revenue',
          defaultDateBasis: 'settlement',
          analysisScope: {
            dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
            dateBasis: 'settlement',
            scopeConfidence: 'explicit',
            shopFilter: null,
            notes: [],
          },
          requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
          diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
          reasons: ['测试收入问题'],
        },
```

- [x] **Step 3: Run tests to verify they fail**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustRiskPlanWriter.test.ts tests/workspace.test.ts
```

Expected: FAIL because `riskPlanWriter` and `writeSessionContext.riskPlan` are not implemented.

- [x] **Step 4: Implement risk plan writer**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/riskPlanWriter.ts`:

```typescript
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';

import type { SessionWorkspace } from '../sessions/workspace.js';
import type { AnswerRiskPlan } from './types.js';

export async function writeRiskPlanFile(input: {
  workspace: SessionWorkspace;
  riskPlan: AnswerRiskPlan;
}): Promise<void> {
  await Promise.all([
    writeFile(
      join(input.workspace.workDir, 'risk_plan.json'),
      JSON.stringify(input.riskPlan, null, 2),
      'utf-8',
    ),
    writeFile(
      join(input.workspace.workDir, 'analysis_scope.json'),
      JSON.stringify(input.riskPlan.analysisScope, null, 2),
      'utf-8',
    ),
  ]);
}

export function renderRiskPlanContext(riskPlan: AnswerRiskPlan | null | undefined): string {
  if (!riskPlan) {
    return [
      '# Answer Trust Plan',
      '',
      '- Risk: low',
      '- Verification: not required unless the answer discovers a cross-source mismatch.',
    ].join('\n');
  }

  return [
    '# Answer Trust Plan',
    '',
    `- Risk: ${riskPlan.riskLevel}`,
    `- Topic: ${riskPlan.topic}`,
    `- Default date basis: ${riskPlan.defaultDateBasis}`,
    `- Date range: ${riskPlan.analysisScope.dateRange ? `${riskPlan.analysisScope.dateRange.start} to ${riskPlan.analysisScope.dateRange.endExclusive}` : 'not bounded'}`,
    `- Scope confidence: ${riskPlan.analysisScope.scopeConfidence}`,
    `- Shop filter: ${riskPlan.analysisScope.shopFilter?.shopName || 'none'}`,
    `- Required checks: ${riskPlan.requiredChecks.length ? riskPlan.requiredChecks.join(', ') : 'none'}`,
    `- Reasons: ${riskPlan.reasons.join('; ') || 'none'}`,
    '',
    'For high-risk questions, avoid presenting a single definitive number when automatic checks report a material mismatch or missing inputs.',
  ].join('\n');
}
```

- [x] **Step 5: Modify context writer**

In `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`, add imports:

```typescript
import type { AnswerRiskPlan } from '../answerTrust/types.js';
import { renderRiskPlanContext, writeRiskPlanFile } from '../answerTrust/riskPlanWriter.js';
```

Add `riskPlan?: AnswerRiskPlan | null;` to `WriteSessionContextInput`.

Append risk context to the `context.md` write:

```typescript
    writeFile(
      join(input.workspace.workDir, 'context.md'),
      `${CONTEXT_MD}${companyContextMarkdown}\n\n${renderRiskPlanContext(input.riskPlan)}\n`,
      'utf-8',
    ),
```

Add `writeRiskPlanFile` to the `Promise.all` list:

```typescript
    writeRiskPlanFile({
      workspace: input.workspace,
      riskPlan: input.riskPlan ?? {
        riskLevel: 'low',
        topic: 'general',
        defaultDateBasis: 'settlement',
        analysisScope: {
          dateRange: null,
          dateBasis: 'settlement',
          scopeConfidence: 'unbounded',
          shopFilter: null,
          notes: ['未生成风险计划'],
        },
        requiredChecks: [],
        diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
        reasons: ['未启用自动交叉校验'],
      },
    }),
```

- [x] **Step 6: Return prepared context from session store**

In `finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts`, import:

```typescript
import type { CompanyDataContextResolved } from '../context/companyDataContextTypes.js';
import { classifyQuestionRisk } from '../answerTrust/riskClassifier.js';
import type { AnswerRiskPlan } from '../answerTrust/types.js';
```

Add:

```typescript
export interface PreparedSessionQuestion {
  companyDataContext: CompanyDataContextResolved | null;
  riskPlan: AnswerRiskPlan;
}
```

Change the `RuntimeSessionStore.prepareSessionQuestion` signature to:

```typescript
  prepareSessionQuestion?(input: {
    session: RuntimeSessionRecord;
    question: string;
  }): Promise<PreparedSessionQuestion | void>;
```

In `InMemoryRuntimeSessionStore.prepareSessionQuestion`, classify and pass risk plan:

```typescript
    const riskPlan = classifyQuestionRisk({
      question: input.question,
      companyDataContext: null,
    });
    await writeSessionContext({
      workspace: workspaceFromSession(input.session.homeDir, input.session.workDir),
      question: input.question,
      riskPlan,
    });
    return { companyDataContext: null, riskPlan };
```

In `PostgresRuntimeSessionStore.prepareSessionQuestion`, after resolving `companyDataContext`, add:

```typescript
    const riskPlan = classifyQuestionRisk({
      question: input.question,
      companyDataContext: companyDataContext?.pack ?? null,
    });
```

Pass `riskPlan` into `writeSessionContext`, and return:

```typescript
    return { companyDataContext, riskPlan };
```

- [x] **Step 7: Run tests to verify Task 2 passes**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustRiskPlanWriter.test.ts tests/workspace.test.ts
```

Expected: PASS.

- [ ] **Step 8: Commit Task 2**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/riskPlanWriter.ts \
  finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts \
  finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts \
  finance-agents/enterprise_ai_assistant/tests/answerTrustRiskPlanWriter.test.ts \
  finance-agents/enterprise_ai_assistant/tests/workspace.test.ts
git commit -m "feat: write enterprise ai risk plans to workspace"
```

---

### Task 3: Anchor Planning And Safe Aggregate SQL Templates

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/fieldSelectors.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/anchorPlanner.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/revenueAnchors.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/refundAnchors.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/db/queryGateway.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/answerTrustAnchorPlanner.test.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/queryGateway.test.ts`

- [x] **Step 1: Write failing anchor planner tests**

Create `finance-agents/enterprise_ai_assistant/tests/answerTrustAnchorPlanner.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import { planTrustAnchors } from '../src/answerTrust/anchorPlanner.js';
import type { AnswerRiskPlan } from '../src/answerTrust/types.js';
import type { CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';

const riskPlan: AnswerRiskPlan = {
  riskLevel: 'high',
  topic: 'reconciliation',
  defaultDateBasis: 'settlement',
  analysisScope: {
    dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
    dateBasis: 'settlement',
    scopeConfidence: 'explicit',
    shopFilter: null,
    notes: [],
  },
  requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
  diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
  reasons: ['问题包含差异校验意图'],
};

const pack: CompanyDataContextPack = {
  packType: 'company_data_context',
  companyId: 'company-1',
  generatedAt: '2026-07-03T00:00:00.000Z',
  sourceHash: 'hash-1',
  datasets: [
    {
      datasetId: 'order-dataset',
      datasetCode: 'orders',
      datasetName: '订单明细',
      businessName: '店铺订单',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'sold_orders',
      grain: 'order',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '订单 收入 买家实付',
      keyFields: [],
      lowConfidenceFields: [],
      stats: { rowCount: 10, activeCount: 10, bizDateCount: 1, dateRange: ['2026-06-01', '2026-06-30'], dataCutoff: '2026-07-01' },
      usage: { usedByReconCount: 0, usedByProcCount: 0, usedByGenericCount: 0, usedByExecutionCount: 0 },
      columns: [
        { name: '买家实付金额', dataType: 'decimal', displayName: '买家实付金额', semanticType: 'amount', businessRole: 'amount', businessMeanings: ['revenue'], confidence: 0.9, confirmedByUser: true },
        { name: '确认收货时间', dataType: 'datetime', displayName: '确认收货时间', semanticType: 'time', businessRole: 'time', businessMeanings: ['date', 'settlement_date'], confidence: 0.9, confirmedByUser: true },
        { name: '店铺名称', dataType: 'string', displayName: '店铺名称', semanticType: 'dimension', businessRole: 'name', businessMeanings: ['shop'], confidence: 0.9, confirmedByUser: true },
      ],
    },
    {
      datasetId: 'bill-dataset',
      datasetCode: 'bills',
      datasetName: '收支明细',
      businessName: '收支明细',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'settlement_bill',
      grain: 'bill_line',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '账单 收支 明细 交易货款',
      keyFields: [],
      lowConfidenceFields: [],
      stats: { rowCount: 10, activeCount: 10, bizDateCount: 1, dateRange: ['2026-06-01', '2026-06-30'], dataCutoff: '2026-07-01' },
      usage: { usedByReconCount: 0, usedByProcCount: 0, usedByGenericCount: 0, usedByExecutionCount: 0 },
      columns: [
        { name: '订单实际金额（元）', dataType: 'decimal', displayName: '订单实际金额（元）', semanticType: 'amount', businessRole: 'amount', businessMeanings: ['revenue'], confidence: 0.9, confirmedByUser: true },
        { name: '账期', dataType: 'date', displayName: '账期', semanticType: 'time', businessRole: 'time', businessMeanings: ['date', 'settlement_date'], confidence: 0.9, confirmedByUser: true },
        { name: '店铺名称', dataType: 'string', displayName: '店铺名称', semanticType: 'dimension', businessRole: 'name', businessMeanings: ['shop'], confidence: 0.9, confirmedByUser: true },
      ],
    },
  ],
  availableAnalysis: ['收入分析'],
  dataGaps: [],
  queryExamples: [],
};

describe('planTrustAnchors', () => {
  it('plans order and bill revenue anchors with settlement date basis', () => {
    const anchors = planTrustAnchors({ riskPlan, companyDataContext: pack, question: '6月订单和收支明细差异多少' });

    expect(anchors.map((anchor) => anchor.check)).toEqual(['order_revenue_anchor', 'bill_revenue_anchor']);
    expect(anchors[0].sql).toContain('enterprise_ai.dataset_collection_records');
    expect(anchors[0].sql).toContain('enterprise_ai.browser_collection_records');
    expect(anchors[0].params).toContain('order-dataset');
    expect(anchors[0].params).toContain('2026-06-01');
    expect(anchors[0].params).toContain('2026-07-01');
    expect(anchors[0].sql).toContain('anchor_date >= $4');
    expect(anchors[0].sql).toContain('anchor_date < $5');
    expect(anchors[1].params).toContain('bill-dataset');
    expect(anchors[1].dateBasis).toBe('settlement');
  });

  it('adds an explicit shop filter when the scope contains a shop name', () => {
    const scopedPlan: AnswerRiskPlan = {
      ...riskPlan,
      analysisScope: {
        ...riskPlan.analysisScope,
        shopFilter: { shopName: '博宽服务专营店', confidence: 'explicit' },
      },
    };

    const anchors = planTrustAnchors({ riskPlan: scopedPlan, companyDataContext: pack, question: '博宽服务专营店6月收入差异多少' });

    expect(anchors[0].params).toContain(true);
    expect(anchors[0].params).toContain('店铺名称');
    expect(anchors[0].params).toContain('博宽服务专营店');
    expect(anchors[0].sql).toContain('ILIKE');
  });

  it('uses selected anchor dataset date intersection when the question has no explicit date', () => {
    const unboundedPlan: AnswerRiskPlan = {
      ...riskPlan,
      analysisScope: {
        ...riskPlan.analysisScope,
        dateRange: null,
        scopeConfidence: 'unbounded',
        notes: ['未识别到明确时间范围'],
      },
    };
    const noisyPack: CompanyDataContextPack = {
      ...pack,
      datasets: [
        ...pack.datasets,
        {
          ...pack.datasets[0],
          datasetId: 'unrelated-cost-dataset',
          datasetCode: 'costs',
          datasetName: '成本表',
          businessName: '成本表',
          businessObjectType: 'cost_sheet',
          searchText: '成本',
          stats: { rowCount: 10, activeCount: 10, bizDateCount: 31, dateRange: ['2025-01-01', '2025-01-31'], dataCutoff: '2025-02-01' },
        },
      ],
    };

    const anchors = planTrustAnchors({ riskPlan: unboundedPlan, companyDataContext: noisyPack, question: '订单和收支明细差异多少' });

    expect(anchors[0].scope.scopeConfidence).toBe('intersection');
    expect(anchors[0].scope.dateRange).toEqual({ start: '2026-06-01', endExclusive: '2026-07-01' });
    expect(anchors[0].params).toContain('2026-06-01');
    expect(anchors[0].params).not.toContain('2025-01-01');
  });

  it('returns no anchors when no usable context exists', () => {
    expect(planTrustAnchors({ riskPlan, companyDataContext: null, question: '收入多少' })).toEqual([]);
  });
});
```

- [x] **Step 2: Extend query gateway test for numeric normalization functions**

In `finance-agents/enterprise_ai_assistant/tests/queryGateway.test.ts`, add:

```typescript
  it('allows regexp_replace for template-owned numeric normalization', async () => {
    const client = new FakeClient([{ total: '1234.56' }]);
    const gateway = createGateway(client);

    const result = await gateway.runReadonlyQuery({
      companyId: 'company-1',
      sql: "WITH normalized AS (SELECT regexp_replace(payload->>'金额', '[^0-9.-]', '', 'g') AS cleaned FROM enterprise_ai.dataset_collection_records) SELECT sum(CASE WHEN cleaned ~ '^-?\\d+(\\.\\d+)?$' THEN cleaned::numeric END) AS total FROM normalized",
    });

    expect(result.rows).toEqual([{ total: '1234.56' }]);
  });
```

- [x] **Step 3: Run tests to verify they fail**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustAnchorPlanner.test.ts tests/queryGateway.test.ts
```

Expected: FAIL because anchor planner does not exist and `regexp_replace` is not allowlisted.

- [x] **Step 4: Allow template numeric normalization functions**

In `finance-agents/enterprise_ai_assistant/src/db/queryGateway.ts`, add these names to `ALLOWED_FUNCTIONS`:

```typescript
  'left',
  'regexp_replace',
  'replace',
```

- [x] **Step 5: Implement field selectors**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/fieldSelectors.ts`:

```typescript
import type {
  CompanyDataContextColumn,
  CompanyDataContextDataset,
  CompanyDataContextPack,
} from '../context/companyDataContextTypes.js';

export interface SelectedAnchorField {
  dataset: CompanyDataContextDataset;
  amountColumn: CompanyDataContextColumn;
  dateColumn: CompanyDataContextColumn | null;
  shopColumn: CompanyDataContextColumn | null;
}

export function selectRevenueField(input: {
  pack: CompanyDataContextPack;
  sourceKind: 'order' | 'bill';
  preferSettlementDate: boolean;
}): SelectedAnchorField | null {
  return selectFieldByMeaning({
    pack: input.pack,
    sourceKind: input.sourceKind,
    amountMeaning: 'revenue',
    preferSettlementDate: input.preferSettlementDate,
  });
}

export function selectRefundField(input: {
  pack: CompanyDataContextPack;
  sourceKind: 'order' | 'bill';
  preferSettlementDate: boolean;
}): SelectedAnchorField | null {
  return selectFieldByMeaning({
    pack: input.pack,
    sourceKind: input.sourceKind,
    amountMeaning: 'refund',
    preferSettlementDate: input.preferSettlementDate,
  });
}

export function hasMeaning(pack: CompanyDataContextPack | null, meaning: string): boolean {
  return Boolean(pack?.datasets.some((dataset) =>
    dataset.columns.some((column) => column.businessMeanings.includes(meaning)),
  ));
}

function selectFieldByMeaning(input: {
  pack: CompanyDataContextPack;
  sourceKind: 'order' | 'bill';
  amountMeaning: string;
  preferSettlementDate: boolean;
}): SelectedAnchorField | null {
  const candidates = input.pack.datasets
    .filter((dataset) => sourceScore(dataset, input.sourceKind) > 0)
    .map((dataset) => ({
      dataset,
      score: sourceScore(dataset, input.sourceKind) + dataset.usage.usedByReconCount * 2,
    }))
    .sort((left, right) => right.score - left.score);

  for (const candidate of candidates) {
    const amountColumn = candidate.dataset.columns.find((column) =>
      column.businessMeanings.includes(input.amountMeaning),
    );
    if (!amountColumn) continue;
    return {
      dataset: candidate.dataset,
      amountColumn,
      dateColumn: selectDateColumn(candidate.dataset, input.preferSettlementDate),
      shopColumn: selectShopColumn(candidate.dataset),
    };
  }

  return null;
}

function selectDateColumn(
  dataset: CompanyDataContextDataset,
  preferSettlementDate: boolean,
): CompanyDataContextColumn | null {
  const preferredMeaning = preferSettlementDate ? 'settlement_date' : 'order_date';
  return (
    dataset.columns.find((column) => column.businessMeanings.includes(preferredMeaning)) ||
    dataset.columns.find((column) => column.businessMeanings.includes('date')) ||
    null
  );
}

function selectShopColumn(dataset: CompanyDataContextDataset): CompanyDataContextColumn | null {
  return (
    dataset.columns.find((column) => column.businessMeanings.includes('shop')) ||
    dataset.columns.find((column) => /店铺|门店|shop|store/i.test(`${column.name} ${column.displayName}`)) ||
    null
  );
}

function sourceScore(dataset: CompanyDataContextDataset, sourceKind: 'order' | 'bill'): number {
  const text = [
    dataset.datasetCode,
    dataset.datasetName,
    dataset.businessName,
    dataset.businessObjectType,
    dataset.searchText,
  ].join(' ');

  if (sourceKind === 'order') {
    return /订单|sold|order|交易订单/i.test(text) ? 10 : 0;
  }
  return /收支|账单|bill|settlement|资金|入账|打款/i.test(text) ? 10 : 0;
}
```

- [x] **Step 6: Implement revenue and refund SQL builders**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/revenueAnchors.ts`:

```typescript
import type { AnchorQueryPlan, AnalysisScope } from '../types.js';
import type { SelectedAnchorField } from '../fieldSelectors.js';

export function buildRevenueAnchor(input: {
  id: string;
  check:
    | 'order_revenue_anchor'
    | 'bill_revenue_anchor'
    | 'order_refund_anchor'
    | 'bill_refund_anchor';
  label: string;
  selected: SelectedAnchorField;
  dateBasis: 'settlement' | 'order' | 'record_biz_date';
  scope: AnalysisScope;
}): AnchorQueryPlan {
  const hasShopFilter = Boolean(input.scope.shopFilter && input.selected.shopColumn);
  return {
    id: input.id,
    check: input.check,
    label: input.label,
    amountField: input.selected.amountColumn.name,
    dateBasis: input.dateBasis,
    scope: input.scope,
    sql: buildAmountSql(Boolean(input.selected.dateColumn)),
    params: [
      input.selected.dataset.datasetId,
      input.selected.amountColumn.name,
      input.selected.dateColumn?.name || '',
      input.scope.dateRange?.start || '0001-01-01',
      input.scope.dateRange?.endExclusive || '9999-12-31',
      hasShopFilter,
      input.selected.shopColumn?.name || '',
      input.scope.shopFilter?.shopName || '',
    ],
  };
}

function buildAmountSql(hasDateField: boolean): string {
  const dateExpression = hasDateField
    ? "NULLIF(payload ->> $3, '')"
    : 'biz_date::text';
  return `
    WITH records AS (
      SELECT dataset_id::text, biz_date::text, payload, record_status
      FROM enterprise_ai.dataset_collection_records
      WHERE dataset_id = $1
      UNION ALL
      SELECT dataset_id::text, biz_date::text, payload, record_status
      FROM enterprise_ai.browser_collection_records
      WHERE dataset_id = $1
    ),
    normalized AS (
      SELECT
        regexp_replace(payload ->> $2, '[^0-9.-]', '', 'g') AS cleaned_amount,
        left(${dateExpression}, 10) AS anchor_date,
        payload
      FROM records
      WHERE record_status <> 'deleted'
    ),
    typed AS (
      SELECT
        CASE
          WHEN cleaned_amount ~ '^-?\\d+(\\.\\d+)?$' THEN cleaned_amount::numeric
          ELSE NULL
        END AS amount,
        anchor_date,
        payload
      FROM normalized
    )
    SELECT
      COALESCE(sum(amount), 0)::numeric AS amount,
      COUNT(*)::int AS row_count,
      MIN(anchor_date)::text AS min_anchor_date,
      MAX(anchor_date)::text AS max_anchor_date
    FROM typed
    WHERE amount IS NOT NULL
      AND anchor_date >= $4
      AND anchor_date < $5
      AND (NOT $6::boolean OR COALESCE(payload ->> $7, '') ILIKE '%' || $8 || '%')
  `;
}
```

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/refundAnchors.ts`:

```typescript
import { buildRevenueAnchor } from './revenueAnchors.js';
import type { AnchorQueryPlan, AnalysisScope } from '../types.js';
import type { SelectedAnchorField } from '../fieldSelectors.js';

export function buildRefundAnchor(input: {
  id: string;
  check: 'order_refund_anchor' | 'bill_refund_anchor';
  label: string;
  selected: SelectedAnchorField;
  dateBasis: 'settlement' | 'order' | 'record_biz_date';
  scope: AnalysisScope;
}): AnchorQueryPlan {
  return buildRevenueAnchor({
    id: input.id,
    check: input.check,
    label: input.label,
    selected: input.selected,
    dateBasis: input.dateBasis,
    scope: input.scope,
  });
}
```

- [x] **Step 7: Implement anchor planner**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/anchorPlanner.ts`:

```typescript
import type { CompanyDataContextPack } from '../context/companyDataContextTypes.js';
import { buildRefundAnchor } from './anchors/refundAnchors.js';
import { buildRevenueAnchor } from './anchors/revenueAnchors.js';
import { selectRefundField, selectRevenueField, type SelectedAnchorField } from './fieldSelectors.js';
import type { AnchorQueryPlan, AnswerRiskPlan, AnalysisScope } from './types.js';

export function planTrustAnchors(input: {
  riskPlan: AnswerRiskPlan;
  companyDataContext: CompanyDataContextPack | null;
  question: string;
}): AnchorQueryPlan[] {
  if (!input.companyDataContext || input.riskPlan.riskLevel === 'low') {
    return [];
  }

  // 口径只来自 risk plan 的 analysisScope（scopeExtractor 是唯一出处），
  // 但没有显式时间时，日期窗口必须在选中锚点数据集之后再算交集，
  // 避免被成本表、商品表、其他平台表等无关数据集污染。
  const baseScope = input.riskPlan.analysisScope;
  const preferSettlementDate = baseScope.dateBasis !== 'order';
  const anchors: AnchorQueryPlan[] = [];
  // 注意：'cost_fee_coverage_anchor' 是 Phase 2 的检查项，V1 planner 有意不处理
  // （利润完整性在分类阶段由 dataGaps 判定并直接走 blocked/降级）。
  const orderRevenue = input.riskPlan.requiredChecks.includes('order_revenue_anchor')
    ? selectRevenueField({ pack: input.companyDataContext, sourceKind: 'order', preferSettlementDate })
    : null;
  const billRevenue = input.riskPlan.requiredChecks.includes('bill_revenue_anchor')
    ? selectRevenueField({ pack: input.companyDataContext, sourceKind: 'bill', preferSettlementDate })
    : null;
  const orderRefund = input.riskPlan.requiredChecks.includes('order_refund_anchor')
    ? selectRefundField({ pack: input.companyDataContext, sourceKind: 'order', preferSettlementDate })
    : null;
  const billRefund = input.riskPlan.requiredChecks.includes('bill_refund_anchor')
    ? selectRefundField({ pack: input.companyDataContext, sourceKind: 'bill', preferSettlementDate })
    : null;
  const selectedFields = [orderRevenue, billRevenue, orderRefund, billRefund].filter(
    (field): field is SelectedAnchorField => Boolean(field),
  );
  const scope = resolveAnchorScope(baseScope, selectedFields);

  if (orderRevenue) {
    anchors.push(buildRevenueAnchor({
      id: 'order_revenue_anchor',
      check: 'order_revenue_anchor',
      label: '订单侧收入',
      selected: orderRevenue,
      dateBasis: scope.dateBasis,
      scope,
    }));
  }

  if (billRevenue) {
    anchors.push(buildRevenueAnchor({
      id: 'bill_revenue_anchor',
      check: 'bill_revenue_anchor',
      label: '收支明细入账收入',
      selected: billRevenue,
      dateBasis: scope.dateBasis,
      scope,
    }));
  }

  if (orderRefund) {
    anchors.push(buildRefundAnchor({
      id: 'order_refund_anchor',
      check: 'order_refund_anchor',
      label: '订单侧退款',
      selected: orderRefund,
      dateBasis: scope.dateBasis,
      scope,
    }));
  }

  if (billRefund) {
    anchors.push(buildRefundAnchor({
      id: 'bill_refund_anchor',
      check: 'bill_refund_anchor',
      label: '收支明细退款',
      selected: billRefund,
      dateBasis: scope.dateBasis,
      scope,
    }));
  }

  return anchors;
}

function resolveAnchorScope(baseScope: AnalysisScope, selectedFields: SelectedAnchorField[]): AnalysisScope {
  if (baseScope.dateRange || selectedFields.length === 0) {
    return baseScope;
  }
  const ranges = selectedFields
    .map((field) => field.dataset.stats.dateRange)
    .filter((range) => range[0] && range[1]);
  if (ranges.length === 0) {
    return baseScope;
  }
  const start = ranges.map((range) => range[0]).sort().at(-1) || '';
  const end = ranges.map((range) => range[1]).sort()[0] || '';
  if (!start || !end || start > end) {
    return baseScope;
  }
  return {
    ...baseScope,
    dateRange: { start, endExclusive: addDays(end, 1) },
    scopeConfidence: 'intersection',
    notes: [...baseScope.notes, '问题未给出明确时间范围，自动校验使用已选锚点数据集日期交集。'],
  };
}

function addDays(date: string, days: number): string {
  const value = new Date(`${date}T00:00:00.000Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}
```

- [x] **Step 8: Run tests to verify Task 3 passes**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustAnchorPlanner.test.ts tests/queryGateway.test.ts
```

Expected: PASS.

- [ ] **Step 9: Commit Task 3**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/fieldSelectors.ts \
  finance-agents/enterprise_ai_assistant/src/answerTrust/anchorPlanner.ts \
  finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/revenueAnchors.ts \
  finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/refundAnchors.ts \
  finance-agents/enterprise_ai_assistant/src/db/queryGateway.ts \
  finance-agents/enterprise_ai_assistant/tests/answerTrustAnchorPlanner.test.ts \
  finance-agents/enterprise_ai_assistant/tests/queryGateway.test.ts
git commit -m "feat: plan enterprise ai trust anchor queries"
```

---

### Task 4: Trust Gate Runner And Trust Artifacts

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/trustGate.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/artifactWriter.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/answerTrustTrustGate.test.ts`

- [x] **Step 1: Write failing Trust Gate test**

Create `finance-agents/enterprise_ai_assistant/tests/answerTrustTrustGate.test.ts`:

```typescript
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { describe, expect, it } from 'vitest';

import { AnswerTrustService } from '../src/answerTrust/trustGate.js';
import { writeTrustArtifacts } from '../src/answerTrust/artifactWriter.js';
import { buildWorkspacePaths, ensureWorkspace } from '../src/sessions/workspace.js';
import type { CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';
import type { InternalQueryGateway } from '../src/internalServer.js';
import type { AnswerRiskPlan } from '../src/answerTrust/types.js';

class FakeGateway implements InternalQueryGateway {
  public calls: string[] = [];

  async runReadonlyQuery(input: { sql: string; params?: unknown[] }) {
    this.calls.push(input.sql);
    const datasetId = input.params?.[0];
    const amount = datasetId === 'bill-dataset' ? '277781.82' : '277786.89';
    return {
      columns: ['amount', 'row_count'],
      rows: [{ amount, row_count: '10' }],
      rowCount: 1,
      truncated: false,
    };
  }
}

const riskPlan: AnswerRiskPlan = {
  riskLevel: 'high',
  topic: 'reconciliation',
  defaultDateBasis: 'settlement',
  analysisScope: {
    dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
    dateBasis: 'settlement',
    scopeConfidence: 'explicit',
    shopFilter: null,
    notes: [],
  },
  requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
  diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
  reasons: ['问题包含差异校验意图'],
};

const pack: CompanyDataContextPack = {
  packType: 'company_data_context',
  companyId: 'company-1',
  generatedAt: '2026-07-03T00:00:00.000Z',
  sourceHash: 'hash-1',
  availableAnalysis: ['收入分析'],
  dataGaps: [],
  queryExamples: [],
  datasets: [
    {
      datasetId: 'order-dataset',
      datasetCode: 'orders',
      datasetName: '订单明细',
      businessName: '店铺订单',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'sold_orders',
      grain: 'order',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '订单 收入',
      keyFields: [],
      lowConfidenceFields: [],
      stats: { rowCount: 10, activeCount: 10, bizDateCount: 1, dateRange: ['2026-06-01', '2026-06-30'], dataCutoff: '2026-07-01' },
      usage: { usedByReconCount: 0, usedByProcCount: 0, usedByGenericCount: 0, usedByExecutionCount: 0 },
      columns: [
        { name: '买家实付金额', dataType: 'decimal', displayName: '买家实付金额', semanticType: 'amount', businessRole: 'amount', businessMeanings: ['revenue'], confidence: 0.9, confirmedByUser: true },
      ],
    },
    {
      datasetId: 'bill-dataset',
      datasetCode: 'bills',
      datasetName: '收支明细',
      businessName: '收支明细',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'settlement_bill',
      grain: 'bill_line',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '账单 收支 明细',
      keyFields: [],
      lowConfidenceFields: [],
      stats: { rowCount: 10, activeCount: 10, bizDateCount: 1, dateRange: ['2026-06-01', '2026-06-30'], dataCutoff: '2026-07-01' },
      usage: { usedByReconCount: 0, usedByProcCount: 0, usedByGenericCount: 0, usedByExecutionCount: 0 },
      columns: [
        { name: '订单实际金额（元）', dataType: 'decimal', displayName: '订单实际金额（元）', semanticType: 'amount', businessRole: 'amount', businessMeanings: ['revenue'], confidence: 0.9, confirmedByUser: true },
        { name: '账期', dataType: 'date', displayName: '账期', semanticType: 'time', businessRole: 'time', businessMeanings: ['date', 'settlement_date'], confidence: 0.9, confirmedByUser: true },
      ],
    },
  ],
};

describe('AnswerTrustService', () => {
  it('runs planned anchors and returns a green trust report for tiny differences', async () => {
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '6月订单和收支明细差异多少',
      candidateAnswer: '订单收入 277,786.89 元',
      companyDataContext: pack,
      riskPlan,
    });

    expect(report.status).toBe('green');
    expect(report.verificationStatus).toBe('completed');
    expect(report.checks[0]).toMatchObject({
      leftAmount: 277786.89,
      rightAmount: 277781.82,
      status: 'green',
    });
  });

  it('writes trust_report.json and anchor result files', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-trust-artifacts-'));
    try {
      const workspace = buildWorkspacePaths({ workRoot: root, companyId: 'company-1', sessionId: 'session-1' });
      await ensureWorkspace(workspace);
      const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });
      const report = await service.evaluate({
        companyId: 'company-1',
        question: '6月订单和收支明细差异多少',
        candidateAnswer: '订单收入 277,786.89 元',
        companyDataContext: pack,
        riskPlan,
      });

      await writeTrustArtifacts({ workspace, report });

      expect(JSON.parse(await readFile(join(workspace.workDir, 'trust_report.json'), 'utf-8')).status).toBe('green');
      expect(await readFile(join(workspace.workDir, 'anchor_order_revenue_anchor.json'), 'utf-8')).toContain('277786.89');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('reports single_source instead of green when only one anchor completes', async () => {
    const orderOnlyPack = { ...pack, datasets: [pack.datasets[0]] };
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '6月订单和收支明细差异多少',
      candidateAnswer: '订单收入 277,786.89 元',
      companyDataContext: orderOnlyPack,
      riskPlan,
    });

    expect(report.status).toBe('single_source');
    expect(report.verificationStatus).toBe('single_source');
    expect(report.answerPolicy).toBe('single_source_note');
    expect(report.checks).toEqual([]);
  });

  it('reports unavailable instead of green when both anchors match zero rows', async () => {
    const zeroRowGateway = {
      async runReadonlyQuery() {
        return {
          columns: ['amount', 'row_count'],
          rows: [{ amount: '0', row_count: '0' }],
          rowCount: 1,
          truncated: false,
        };
      },
    };
    const service = new AnswerTrustService({ queryGateway: zeroRowGateway, timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '不存在的店铺6月收入差异多少',
      candidateAnswer: '收入 0 元',
      companyDataContext: pack,
      riskPlan,
    });

    expect(report.status).toBe('unavailable');
    expect(report.answerPolicy).toBe('verification_unavailable');
  });

  it('downgrades green to yellow when the analysis scope is unbounded', async () => {
    const unboundedPlan: AnswerRiskPlan = {
      ...riskPlan,
      analysisScope: { ...riskPlan.analysisScope, dateRange: null, scopeConfidence: 'unbounded' },
    };
    const noDateRangePack: CompanyDataContextPack = {
      ...pack,
      datasets: pack.datasets.map((dataset) => ({
        ...dataset,
        stats: { ...dataset.stats, dateRange: ['', ''] },
      })),
    };
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '订单和收支明细差异多少',
      candidateAnswer: '订单收入 277,786.89 元',
      companyDataContext: noDateRangePack,
      riskPlan: unboundedPlan,
    });

    expect(report.status).toBe('yellow');
    expect(report.checks[0].likelyReason).toContain('全量累计口径');
  });
});
```

- [x] **Step 2: Run tests to verify they fail**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustTrustGate.test.ts
```

Expected: FAIL because Trust Gate modules do not exist.

- [x] **Step 3: Implement Trust Gate**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/trustGate.ts`:

```typescript
import type { InternalQueryGateway } from '../internalServer.js';
import { planTrustAnchors } from './anchorPlanner.js';
import { classifyDifference } from './diffPolicy.js';
import type { AnchorRunResult, TrustGateInput, TrustReport } from './types.js';

export class AnswerTrustService {
  constructor(private readonly deps: {
    queryGateway: InternalQueryGateway;
    timeoutMs: number;
  }) {}

  async evaluate(input: TrustGateInput): Promise<TrustReport> {
    if (input.riskPlan.riskLevel === 'low') {
      return {
        status: 'green',
        verificationStatus: 'not_required',
        riskPlan: input.riskPlan,
        checks: [],
        anchors: [],
        answerPolicy: 'pass',
        generatedAt: new Date().toISOString(),
      };
    }

    if (input.riskPlan.riskLevel === 'blocked') {
      return {
        status: 'blocked',
        verificationStatus: 'completed',
        riskPlan: input.riskPlan,
        checks: [],
        anchors: [],
        answerPolicy: 'downgrade_to_connected_scope',
        generatedAt: new Date().toISOString(),
      };
    }

    const anchors = planTrustAnchors({
      riskPlan: input.riskPlan,
      companyDataContext: input.companyDataContext,
      question: input.question,
    });

    if (anchors.length === 0) {
      return {
        status: 'unavailable',
        verificationStatus: 'unavailable',
        riskPlan: input.riskPlan,
        checks: [],
        anchors: [],
        answerPolicy: 'verification_unavailable',
        generatedAt: new Date().toISOString(),
      };
    }

    const anchorResults = await Promise.all(
      anchors.map(async (anchor): Promise<AnchorRunResult> => {
        try {
          const raw = await withTimeout(
            this.deps.queryGateway.runReadonlyQuery({
              companyId: input.companyId,
              sql: anchor.sql,
              params: anchor.params,
            }),
            this.deps.timeoutMs,
          );
          const row = raw.rows[0] || {};
          const anchorRowCount = toNumber(row.row_count);
          return {
            id: anchor.id,
            check: anchor.check,
            label: anchor.label,
            status: 'completed',
            amount: toNumber(row.amount),
            rowCount: anchorRowCount ?? raw.rowCount,
            dateBasis: anchor.dateBasis,
            scope: anchor.scope,
            raw,
          };
        } catch (error) {
          return {
            id: anchor.id,
            check: anchor.check,
            label: anchor.label,
            status: 'unavailable',
            amount: null,
            rowCount: 0,
            dateBasis: anchor.dateBasis,
            scope: anchor.scope,
            errorMessage: error instanceof Error ? error.message : String(error),
          };
        }
      }),
    );

    const orderRevenue = anchorResults.find((anchor) => anchor.check === 'order_revenue_anchor');
    const billRevenue = anchorResults.find((anchor) => anchor.check === 'bill_revenue_anchor');
    const completedPair = Boolean(
      orderRevenue?.status === 'completed' && billRevenue?.status === 'completed',
    );
    const checks = completedPair
      ? [buildAmountCheck('订单收入 vs 收支明细入账收入', orderRevenue!, billRevenue!, input.riskPlan)]
      : [];

    // 三条守卫，顺序即优先级。绿色是一种背书，只有"双源、同窗、两侧都有数据"
    // 才允许出现；其余一律降级，宁可少背书也不给假绿。
    // 1) 没凑成双源对（只计划出一个锚点/一侧失败）→ single_source，不做 green 背书。
    if (!completedPair) {
      const status = anchorResults.some((anchor) => anchor.status === 'completed')
        ? 'single_source'
        : 'unavailable';
      return {
        status,
        verificationStatus: status === 'single_source' ? 'single_source' : 'unavailable',
        riskPlan: input.riskPlan,
        checks,
        anchors: anchorResults,
        answerPolicy: policyForStatus(status),
        generatedAt: new Date().toISOString(),
      };
    }

    // 2) 两侧都是 0 行：多半是过滤条件错了（店铺名/时间窗落空），0 vs 0 的
    //    diff=0 会被误判 green，必须拦下。
    if (orderRevenue!.rowCount === 0 && billRevenue!.rowCount === 0) {
      return {
        status: 'unavailable',
        verificationStatus: 'unavailable',
        riskPlan: input.riskPlan,
        checks: [],
        anchors: anchorResults,
        answerPolicy: policyForStatus('unavailable'),
        generatedAt: new Date().toISOString(),
      };
    }

    // 3) scope 无法限定时间范围（unbounded）时，校验只是全量累计口径，
    //    green 降级为 yellow；red/yellow 保留（红仍有信息量）。
    let status = checks[0]?.status || 'green';
    const verificationScope = orderRevenue!.scope;
    if (status === 'green' && verificationScope.scopeConfidence === 'unbounded') {
      status = 'yellow';
      checks[0].status = 'yellow';
      checks[0].likelyReason = '未能限定时间范围，本次为全量累计口径校验，不代表精确期间一致';
    }

    return {
      status,
      verificationStatus: 'completed',
      riskPlan: input.riskPlan,
      checks,
      anchors: anchorResults,
      answerPolicy: policyForStatus(status),
      generatedAt: new Date().toISOString(),
    };
  }
}

function buildAmountCheck(
  name: string,
  left: AnchorRunResult,
  right: AnchorRunResult,
  input: Pick<TrustGateInput['riskPlan'], 'diffPolicy'>,
) {
  const diff = classifyDifference({
    leftAmount: left.amount,
    rightAmount: right.amount,
    policy: input.diffPolicy,
  });
  return {
    name,
    leftLabel: left.label,
    rightLabel: right.label,
    leftAmount: left.amount,
    rightAmount: right.amount,
    diffAmount: diff.diffAmount,
    diffRate: diff.diffRate,
    dateBasis: right.dateBasis,
    status: diff.status,
    likelyReason: diff.status === 'green'
      ? '少量跨日入账或时间归属差异'
      : '需要确认收支明细完整性和时间口径',
  };
}

function policyForStatus(status: TrustReport['status']): TrustReport['answerPolicy'] {
  if (status === 'green') return 'append_note';
  if (status === 'yellow') return 'append_note';
  if (status === 'red') return 'block_definitive_answer';
  if (status === 'blocked') return 'downgrade_to_connected_scope';
  if (status === 'single_source') return 'single_source_note';
  return 'verification_unavailable';
}

async function withTimeout<T>(promise: Promise<T>, timeoutMs: number): Promise<T> {
  let timer: NodeJS.Timeout | undefined;
  try {
    return await Promise.race([
      promise,
      new Promise<T>((_, reject) => {
        timer = setTimeout(() => reject(new Error('trust gate anchor timed out')), timeoutMs);
      }),
    ]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

function toNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}
```

- [x] **Step 4: Implement trust artifact writer**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/artifactWriter.ts`:

```typescript
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';

import type { ArtifactRepository } from '../artifacts/artifactRepository.js';
import type { SessionWorkspace } from '../sessions/workspace.js';
import type { TrustReport } from './types.js';

export async function writeTrustArtifacts(input: {
  workspace: SessionWorkspace;
  report: TrustReport;
  artifactRepository?: ArtifactRepository;
  sessionId?: string;
  runId?: string;
}): Promise<void> {
  const reportPath = join(input.workspace.workDir, 'trust_report.json');
  await writeFile(reportPath, JSON.stringify(input.report, null, 2), 'utf-8');
  await record(input, 'trust_report.json', input.report.status, { kind: 'trust_report' });

  await Promise.all(input.report.anchors.map(async (anchor) => {
    const filename = `anchor_${anchor.id}.json`;
    await writeFile(join(input.workspace.workDir, filename), JSON.stringify(anchor, null, 2), 'utf-8');
    await record(input, filename, `${anchor.label}: ${anchor.amount ?? 'unavailable'}`, {
      kind: 'anchor_result',
      check: anchor.check,
      status: anchor.status,
    });
  }));
}

async function record(
  input: {
    workspace: SessionWorkspace;
    artifactRepository?: ArtifactRepository;
    sessionId?: string;
    runId?: string;
  },
  filename: string,
  preview: string,
  metadata: Record<string, unknown>,
): Promise<void> {
  if (!input.artifactRepository || !input.sessionId || !input.runId) return;
  await input.artifactRepository.recordArtifact({
    sessionId: input.sessionId,
    runId: input.runId,
    artifactType: 'result_json',
    storageRef: join(input.workspace.workDir, filename),
    contentPreview: preview,
    metadata,
  });
}
```

- [x] **Step 5: Run tests to verify Task 4 passes**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustTrustGate.test.ts
```

Expected: PASS.

- [ ] **Step 6: Commit Task 4**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/trustGate.ts \
  finance-agents/enterprise_ai_assistant/src/answerTrust/artifactWriter.ts \
  finance-agents/enterprise_ai_assistant/tests/answerTrustTrustGate.test.ts
git commit -m "feat: run enterprise ai answer trust gate"
```

---

### Task 5: Answer Policy And Browser Server Integration

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/answerPolicy.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/server.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/types.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/answerTrustAnswerPolicy.test.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/health.test.ts`

- [x] **Step 1: Write failing answer policy tests**

Create `finance-agents/enterprise_ai_assistant/tests/answerTrustAnswerPolicy.test.ts`:

```typescript
import { describe, expect, it } from 'vitest';

import { applyAnswerPolicy } from '../src/answerTrust/answerPolicy.js';
import type { TrustReport } from '../src/answerTrust/types.js';

function report(status: TrustReport['status'], answerPolicy: TrustReport['answerPolicy']): TrustReport {
  return {
    status,
    verificationStatus: status === 'unavailable' ? 'unavailable' : 'completed',
    answerPolicy,
    generatedAt: '2026-07-03T00:00:00.000Z',
    riskPlan: {
      riskLevel: 'high',
      topic: 'reconciliation',
      defaultDateBasis: 'settlement',
      analysisScope: {
        dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
        dateBasis: 'settlement',
        scopeConfidence: 'explicit',
        shopFilter: null,
        notes: [],
      },
      requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
      diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
      reasons: ['测试'],
    },
    anchors: [],
    checks: [{
      name: '订单收入 vs 收支明细入账收入',
      leftLabel: '订单侧收入',
      rightLabel: '收支明细入账收入',
      leftAmount: 277786.89,
      rightAmount: 277781.82,
      diffAmount: -5.07,
      diffRate: -0.000018,
      dateBasis: 'settlement',
      status,
      likelyReason: '少量跨日入账或时间归属差异',
    }],
  };
}

describe('applyAnswerPolicy', () => {
  it('appends a compact green trust note', () => {
    const text = applyAnswerPolicy('本月收入 27.78 万元。', report('green', 'append_note'));

    expect(text).toContain('本月收入 27.78 万元。');
    expect(text).toContain('可信度说明');
    expect(text).toContain('差异 5.07 元');
    expect(text).toContain('入账口径');
  });

  it('blocks a definitive red answer with conflict details', () => {
    const redReport = report('red', 'block_definitive_answer');
    redReport.checks[0].rightAmount = 180000;
    redReport.checks[0].diffAmount = -97786.89;
    redReport.checks[0].diffRate = -0.352;

    const text = applyAnswerPolicy('本月收入 27.78 万元。', redReport);

    expect(text).toContain('发现明显口径差异');
    expect(text).not.toContain('本月收入 27.78 万元。');
    expect(text).toContain('277,786.89');
    expect(text).toContain('180,000.00');
  });

  it('keeps the candidate answer when verification is unavailable', () => {
    const text = applyAnswerPolicy('本月收入 27.78 万元。', report('unavailable', 'verification_unavailable'));

    expect(text).toContain('本月收入 27.78 万元。');
    expect(text).toContain('自动交叉校验未完成');
  });

  it('replaces blocked complete-profit candidates with a deterministic blocked answer', () => {
    const blockedReport = report('blocked', 'downgrade_to_connected_scope');
    blockedReport.riskPlan.blockedReason = '完整利润所需的成本、费用或分摊数据未完整接入';
    blockedReport.checks = [];

    const text = applyAnswerPolicy('完整净利润为 100 万元。', blockedReport);

    expect(text).toContain('不能计算完整净利润');
    expect(text).toContain('成本、费用或分摊数据');
    expect(text).not.toContain('100 万元');
  });

  it('marks single-source results without a green endorsement', () => {
    const singleReport = report('single_source', 'single_source_note');
    singleReport.checks = [];

    const text = applyAnswerPolicy('本月收入 27.78 万元。', singleReport);

    expect(text).toContain('本月收入 27.78 万元。');
    expect(text).toContain('单一数据源');
    expect(text).not.toContain('极小差异');
  });

  it('discloses the verification window in trust notes', () => {
    const text = applyAnswerPolicy('本月收入 27.78 万元。', report('green', 'append_note'));

    expect(text).toContain('2026-06-01');
  });
});
```

- [x] **Step 2: Extend server stream test for buffering and trust metadata**

In `finance-agents/enterprise_ai_assistant/tests/health.test.ts`, add a test after `streams chat events...`:

```typescript
  it('buffers candidate final answer and streams trust-adjusted final answer once', async () => {
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: createMockRuntime({ answer: '最终答案：本月收入 27.78 万元。' }),
      sessionStore,
      answerTrustService: {
        evaluate: async () => ({
          status: 'unavailable',
          verificationStatus: 'unavailable',
          answerPolicy: 'verification_unavailable',
          generatedAt: '2026-07-03T00:00:00.000Z',
          riskPlan: {
            riskLevel: 'medium',
            topic: 'revenue',
            defaultDateBasis: 'settlement',
            analysisScope: {
              dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
              dateBasis: 'settlement',
              scopeConfidence: 'explicit',
              shopFilter: null,
              notes: [],
            },
            requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
            diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
            reasons: ['测试'],
          },
          anchors: [],
          checks: [],
        }),
      },
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-1', message: '本月收入多少？' });

    const events = response.text.trim().split('\n').map((line) => JSON.parse(line));
    const finalDeltas = events.filter((event) => event.type === 'assistant_delta' && event.text.includes('最终答案'));
    expect(finalDeltas).toHaveLength(1);
    expect(finalDeltas[0].text).toContain('自动交叉校验未完成');
    expect(sessionStore.messages.at(-1)?.metadata).toMatchObject({
      trust_status: 'unavailable',
      verification_status: 'unavailable',
    });
  });
```

- [x] **Step 3: Run tests to verify they fail**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustAnswerPolicy.test.ts tests/health.test.ts
```

Expected: FAIL because answer policy and server integration do not exist.

- [x] **Step 4: Implement answer policy**

Create `finance-agents/enterprise_ai_assistant/src/answerTrust/answerPolicy.ts`:

```typescript
import type { TrustCheckResult, TrustReport } from './types.js';

export function applyAnswerPolicy(candidateAnswer: string, report: TrustReport | null): string {
  if (!report || report.answerPolicy === 'pass') {
    return candidateAnswer.trim();
  }
  if (report.answerPolicy === 'block_definitive_answer') {
    return buildRedAnswer(report);
  }
  if (report.answerPolicy === 'downgrade_to_connected_scope') {
    return buildBlockedProfitAnswer(report);
  }
  if (report.answerPolicy === 'verification_unavailable') {
    return `${candidateAnswer.trim()}\n\n可信度说明：本次自动交叉校验未完成，主结果来自当前已接入数据。用于经营趋势判断可以参考；用于结算或财务确认前，请再核对关键入账金额。`;
  }
  if (report.answerPolicy === 'single_source_note') {
    return `${candidateAnswer.trim()}\n\n可信度说明：本次结果仅基于单一数据源统计${scopeWindowText(report)}，未能与第二数据源交叉核对。用于经营参考可以；用于结算或财务确认前，建议接入或核对对应的入账/账单数据。`;
  }
  return `${candidateAnswer.trim()}\n\n${buildTrustNote(report)}`;
}

function buildBlockedProfitAnswer(report: TrustReport): string {
  const reason = report.riskPlan.blockedReason || '完整净利润所需数据尚未完整接入';
  return [
    '不能计算完整净利润。',
    '',
    `原因：${reason}。`,
    '',
    '当前可以回答已接入数据范围内的收入、退款、费用或毛利线索，但不能把这些结果包装成公司完整净利润。需要补齐成本、平台费、推广费、人工、税费或分摊成本后，再做完整利润判断。',
  ].join('\n');
}

function buildTrustNote(report: TrustReport): string {
  const check = report.checks[0];
  if (!check) {
    return '可信度说明：本次问题未发现需要展示的自动交叉校验差异。';
  }
  const diff = Math.abs(check.diffAmount ?? 0);
  const rate = Math.abs(check.diffRate ?? 0) * 100;
  const levelText = check.status === 'green' ? '属于极小差异，不影响本期间判断' : '存在一定差异，需要结合口径查看';
  return `可信度说明：已按入账口径做自动交叉校验${scopeWindowText(report)}，${check.leftLabel}与${check.rightLabel}差异 ${formatMoney(diff)} 元，差异率约 ${formatRate(rate)}%，${levelText}。`;
}

/** 把实际使用的校验窗口写进说明——scope 的意义就是可解释,不披露等于没做。 */
function scopeWindowText(report: TrustReport): string {
  const effectiveScope = report.anchors[0]?.scope ?? report.riskPlan.analysisScope;
  const range = effectiveScope.dateRange;
  if (!range) return '（全量累计口径）';
  return `（校验窗口 ${range.start} 至 ${range.endExclusive} 前一日）`;
}

function buildRedAnswer(report: TrustReport): string {
  const check = report.checks[0];
  if (!check) {
    return '发现明显口径差异，暂不建议直接采用单一结论。请先确认数据覆盖范围和时间口径。';
  }
  return [
    '发现明显口径差异，暂不建议直接采用单一结论。',
    '',
    `按${check.leftLabel}，金额为 ${formatMoney(check.leftAmount)} 元；按${check.rightLabel}，金额为 ${formatMoney(check.rightAmount)} 元，两者差异 ${formatMoney(Math.abs(check.diffAmount ?? 0))} 元，差异率约 ${formatRate(Math.abs(check.diffRate ?? 0) * 100)}%。`,
    '',
    '当前可以确认的是两种口径下的结果不一致；用于结算、利润分析或经营决策前，需要先确认收支明细是否完整，以及本题应采用订单口径还是入账口径。',
  ].join('\n');
}

function formatMoney(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '不可用';
  return value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function formatRate(value: number): string {
  return value.toLocaleString('en-US', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}
```

- [x] **Step 5: Modify stream event type metadata**

In `finance-agents/enterprise_ai_assistant/src/types.ts`, add optional fields to `StreamEvent`:

```typescript
  trust_status?: string;
  verification_status?: string;
```

- [x] **Step 6: Integrate Trust Gate in server**

In `finance-agents/enterprise_ai_assistant/src/server.ts`, import:

```typescript
import { applyAnswerPolicy } from './answerTrust/answerPolicy.js';
import { writeTrustArtifacts } from './answerTrust/artifactWriter.js';
import type { AnswerTrustService } from './answerTrust/trustGate.js';
import type { ArtifactRepository } from './artifacts/artifactRepository.js';
```

Add to `BrowserServerDeps`:

```typescript
  answerTrustService?: Pick<AnswerTrustService, 'evaluate'>;
  artifactRepository?: ArtifactRepository;
```

Capture prepared context:

```typescript
      const prepared = await sessionStore.prepareSessionQuestion?.({
        session,
        question: parsed.data.message,
      });
```

Replace the existing `await sessionStore.prepareSessionQuestion?.(...)` call with that assignment.

During runtime event handling, do not stream candidate final answers immediately. Replace the `assistant_delta` branch with:

```typescript
        if (event.type === 'assistant_delta' && event.text) {
          fullAssistantText += event.text;
          const classified = classifyAssistantDeltaForFinalAnswer(event.text);
          if (classified?.kind === 'answer') {
            finalAnswer += classified.text;
          } else if (classified?.kind === 'progress') {
            stream.write({ type: 'assistant_delta', text: `过程：${classified.text}` });
          }
```

After the runtime loop and before `createMessage`, add:

```typescript
      const candidateAnswer = buildPersistedFinalAnswer(fullAssistantText, finalAnswer);
      const trustReport = deps.answerTrustService
        ? await deps.answerTrustService.evaluate({
            companyId: user.companyId,
            question: parsed.data.message,
            candidateAnswer,
            companyDataContext: prepared?.companyDataContext?.pack ?? null,
            riskPlan: prepared?.riskPlan ?? {
              riskLevel: 'low',
              topic: 'general',
              defaultDateBasis: 'settlement',
              analysisScope: {
                dateRange: null,
                dateBasis: 'settlement',
                scopeConfidence: 'unbounded',
                shopFilter: null,
                notes: ['未生成风险计划'],
              },
              requiredChecks: [],
              diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
              reasons: ['未生成风险计划'],
            },
          })
        : null;

      if (trustReport) {
        await writeTrustArtifacts({
          workspace: {
            homeDir: session.homeDir,
            workDir: session.workDir,
            scriptsDir: `${session.workDir}/scripts`,
            resultsDir: `${session.workDir}/results`,
            tracesDir: `${session.workDir}/traces`,
          },
          report: trustReport,
          artifactRepository: deps.artifactRepository,
          sessionId: session.id,
          runId,
        });
      }

      const persistedAnswer = applyAnswerPolicy(candidateAnswer, trustReport);
      stream.write({ type: 'assistant_delta', text: `最终答案：${persistedAnswer}` });
```

Update `createMessage` content and metadata:

```typescript
        content: persistedAnswer,
        metadata: {
          message_type: 'final_answer',
          renderContext: 'enterprise_ai_final_answer',
          risk_level: trustReport?.riskPlan.riskLevel ?? prepared?.riskPlan.riskLevel ?? 'low',
          trust_status: trustReport?.status ?? 'unavailable',
          verification_status: trustReport?.verificationStatus ?? 'unavailable',
          answer_policy: trustReport?.answerPolicy ?? 'pass',
        },
```

- [x] **Step 7: Run tests to verify Task 5 passes**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustAnswerPolicy.test.ts tests/health.test.ts
```

Expected: PASS.

- [ ] **Step 8: Commit Task 5**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/answerPolicy.ts \
  finance-agents/enterprise_ai_assistant/src/server.ts \
  finance-agents/enterprise_ai_assistant/src/types.ts \
  finance-agents/enterprise_ai_assistant/tests/answerTrustAnswerPolicy.test.ts \
  finance-agents/enterprise_ai_assistant/tests/health.test.ts
git commit -m "feat: apply enterprise ai answer trust policy"
```

---

### Task 6: Wire Trust Service In Production Entrypoint

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/index.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/health.test.ts`

- [x] **Step 1: Write a failing wiring-oriented health test**

In `finance-agents/enterprise_ai_assistant/tests/health.test.ts`, add:

```typescript
  it('can create the server with answer trust dependencies enabled', async () => {
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: createMockRuntime({ answer: '最终答案：本月收入 100 元。' }),
      sessionStore: new CapturingSessionStore(),
      answerTrustService: {
        evaluate: async (input) => ({
          status: 'green',
          verificationStatus: 'not_required',
          answerPolicy: 'pass',
          generatedAt: '2026-07-03T00:00:00.000Z',
          riskPlan: input.riskPlan,
          anchors: [],
          checks: [],
        }),
      },
    });

    const response = await request(app).get('/health');

    expect(response.status).toBe(200);
  });
```

- [x] **Step 2: Run test to verify it passes with Task 5 changes**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/health.test.ts
```

Expected: PASS. This test protects the dependency shape before production wiring.

- [x] **Step 3: Wire production dependencies**

In `finance-agents/enterprise_ai_assistant/src/index.ts`, import:

```typescript
import { PostgresArtifactRepository } from './artifacts/artifactRepository.js';
import { AnswerTrustService } from './answerTrust/trustGate.js';
```

Move `const queryGateway = ...` before `createServer`.

Create:

```typescript
  const answerTrustService = queryPool
    ? new AnswerTrustService({
        queryGateway,
        timeoutMs: Math.min(config.dbStatementTimeoutMs, 3000),
      })
    : undefined;
  const artifactRepository = persistencePool
    ? new PostgresArtifactRepository(persistencePool)
    : undefined;
```

Pass both into `createServer`:

```typescript
    answerTrustService,
    artifactRepository,
```

Keep the internal server using the same `queryGateway` instance:

```typescript
  const internalApp = createInternalServer({
    verifySessionToken: ({ sessionId, token }) => sessionStore.verifySessionToken(sessionId, token),
    queryGateway,
    logger,
  });
```

- [x] **Step 4: Run tests and build**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/health.test.ts
npm run build
```

Expected: PASS and TypeScript build completes.

- [ ] **Step 5: Commit Task 6**

Run:

```bash
git add finance-agents/enterprise_ai_assistant/src/index.ts \
  finance-agents/enterprise_ai_assistant/tests/health.test.ts
git commit -m "feat: wire enterprise ai answer trust service"
```

---

### Task 7: Full Verification And Service Restart

**Files:**
- No new source files.
- Verify: `finance-agents/enterprise_ai_assistant`, service startup scripts.

- [x] **Step 1: Run focused enterprise AI tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- --run tests/answerTrustDiffPolicy.test.ts \
  tests/answerTrustRiskClassifier.test.ts \
  tests/answerTrustRiskPlanWriter.test.ts \
  tests/answerTrustAnchorPlanner.test.ts \
  tests/answerTrustTrustGate.test.ts \
  tests/answerTrustAnswerPolicy.test.ts \
  tests/workspace.test.ts \
  tests/queryGateway.test.ts \
  tests/health.test.ts
```

Expected: PASS.

- [x] **Step 2: Run full enterprise AI assistant tests**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test
```

Expected: PASS.

- [x] **Step 3: Build enterprise AI assistant**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm run build
```

Expected: PASS.

- [x] **Step 4: Restart services**

Run:

```bash
cd /Users/kevin/workspace/financial-ai
./START_ALL_SERVICES.sh
```

Expected: `finance-web`, `finance-mcp`, `data-agent`, and `enterprise_ai_assistant` are healthy.

- [x] **Step 5: Manual smoke test with the known discrepancy scenario**

Ask in finance-web Enterprise AI:

```text
店铺维度的收入和收支明细差异是多少？
```

Expected final answer:

- Shows one final answer bubble, not the raw candidate answer followed by a corrected answer.
- Includes a trust note.
- For the known small mismatch, says the difference is about `5.07` yuan under settlement basis.
- Does not mention internal table names, scripts, `schema`, or `enterprise_ai`.

- [x] **Step 6: Confirm no extra verification edits are pending**

Run:

```bash
git status --short
```

Expected: no unexpected files from verification. If verification forced a source or test edit, return to the task that owns that file, make the focused fix there, rerun its tests, and commit under that task's commit message pattern.

---

## Self-Review

Spec coverage:

- Risk classification maps to Task 1 and Task 2.
- `risk_plan.json` maps to Task 2.
- Programmatic anchor SQL maps to Task 3.
- Trust Gate and `trust_report.json` maps to Task 4.
- Green/yellow/red/blocked/single_source/unavailable answer behavior maps to Task 5.
- Artifact persistence maps to Task 4 and Task 6.
- Existing Claude Agent SDK flow is preserved; Task 5 buffers final answer only, while still streaming progress.
- Performance constraint is handled by service-side anchors, a 3 second timeout cap in Task 6, and no extra LLM call.

Green endorsement guards (Task 4):

- Green requires a completed order+bill anchor pair over the same analysis scope.
- Single completed anchor → `single_source` + `single_source_note`; never green.
- Both anchors matching zero rows → `unavailable` (bad shop/date filter must not
  produce a 0-vs-0 fake green).
- Effective anchor scope `scopeConfidence = unbounded` caps green at yellow with
  an explicit 全量累计口径 note; red/yellow keep their information value.
- Trust notes disclose the actual verification window (`scopeWindowText`).

Deliberate V1 scope cuts:

- `coverageAnchors.ts` (cost/fee coverage anchors) is deferred to Phase 2;
  `cost_fee_coverage_anchor` stays in types as a marker and the planner skips it.
  Profit completeness is decided at classify time from `dataGaps`.

Placeholder scan:

- No placeholder terms, empty task, or unnamed file path is required to execute this plan.
- Commands include exact working directories and expected outcomes.

Type consistency:

- `AnswerRiskPlan`, `TrustReport`, and `AnswerTrustService.evaluate` are defined once in Task 1/4 and reused consistently.
- Server metadata keys use snake_case because persisted message metadata already stores plain JSON consumed by frontend history.
