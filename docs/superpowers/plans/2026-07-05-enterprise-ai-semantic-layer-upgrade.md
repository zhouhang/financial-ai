# 企业 AI 语义层升级实施计划（完整性契约 + 指标口径化）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让企业 AI 对「排名/枚举/金额聚合」类问题不漏数据集、不用错成本口径，机制全部通用、客户差异只进配置。

**Architecture:** 两条通用机制装进现有管线：(1) 答前对相关数据集做确定性枚举并注入事实清单（根治「漏」，Phase 1）；(2) 数据集在 `meta.semantic_profile.metrics` 绑定 canonical 指标口径，取数/校验按绑定公式直出（根治「错」，Phase 2）。不新建服务、不新建数据库表。

**Tech Stack:** TypeScript (Node ESM, `.js` import 后缀) + Vitest（enterprise_ai_assistant）；Python + pytest（finance-mcp 发布校验与种子脚本）；PostgreSQL（只读网关 `enterprise_ai.*` 视图）。

## Global Constraints

- 所有 TS 相对 import 必须带 `.js` 后缀（ESM），与现有代码一致。
- 只读查询只能命中 `queryGateway` 允许清单：`enterprise_ai.dataset_collection_records`、`enterprise_ai.browser_collection_records`、`enterprise_ai.data_source_datasets` 等（见 `src/db/queryGateway.ts` ALLOWED_RELATIONS），禁止直查 `public.*`。
- canonical 指标只能取自单一注册表 `metricRegistry.ts`；引擎/anchor/renderer 不得硬编码具体指标字段名。
- `rowFilter` DSL 仅允许 `col = '值'` / `col IN ('a','b')` / 以上用 `AND` 连接；解析失败即视为无绑定，禁止拼接任意 SQL。
- 无指标绑定 = 「无可信口径」，由机制显式声明，禁止按字段名猜测。
- 每个 Vitest 文件用 `npm test -- <file>` 运行；每完成一个 Task 提交一次。
- 工作分支：`mvp`（开发主干），完成后再合 `main` 触发部署。

---

## 文件结构

**Phase 1（完整性）**
- 新建 `src/answerTrust/enumerationIntent.ts` — 判定问题是否属于「排名/枚举/金额聚合」及其目标对象（店铺/数据集）。
- 新建 `src/answerTrust/factsPreamble.ts` — 按时间窗对相关数据集做枚举 SQL，产出 `EnumerationFacts` 并渲染为注入用 markdown。
- 新建 `src/answerTrust/anchors/enumerationAnchor.ts` — 从答案文本抽取被回答的数据集集合，与 facts 比对，产出缺漏清单。
- 修改 `src/answerTrust/types.ts` — 新增 `EnumerationFacts` / `EnumerationDatasetFact` 类型、`AnswerPolicyAction` 增加 `'append_enumeration_correction'`。
- 修改 `src/context/companyDataContextRenderer.ts` — 截断时输出「共 N 个，仅展示 20」完整性声明。
- 修改 `src/runtime/sessionStore.ts` + `src/sessions/contextWriter.ts` — 在 `prepareSessionQuestion` 里生成 facts 并写入会话上下文。
- 修改 `src/server.ts` — trust 评估后，若枚举比对发现缺漏则确定性追加更正块。
- 修改 `src/answerPolicy.ts`（`src/answerTrust/answerPolicy.ts`）— 实现更正块追加。

**Phase 2（口径）**
- 新建 `src/answerTrust/metricRegistry.ts` — canonical 指标单一注册表。
- 新建 `src/answerTrust/metricBindings.ts` — 从 pack 数据集读取/校验 metric 绑定 + `rowFilter` DSL 解析。
- 新建 `src/answerTrust/anchors/metricAnchor.ts` — 按绑定公式生成通用指标校验 SQL。
- 修改 `src/context/companyDataContextTypes.ts` + `companyDataContextDataRepository.ts` + `companyDataContextBuilder.ts` — dataset 携带 `metrics`。
- 修改 `src/context/companyDataContextRenderer.ts` — 每数据集渲染「可信口径」段。
- 修改 `finance-mcp/tools/data_sources.py` — 发布时校验 `semantic_profile.metrics`。
- 新建 `finance-mcp/scripts/seed_fuyou_metric_bindings.py` — 福游一次性绑定脚本。

---

# Phase 1：完整性契约（根治「漏」）

> Phase 1 不依赖任何新数据模型，可独立发布。

### Task 1: 问题意图判定（enumerationIntent）

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/enumerationIntent.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/enumerationIntent.test.ts`

**Interfaces:**
- Produces: `classifyEnumerationIntent(question: string): EnumerationIntent`，其中 `EnumerationIntent = { isEnumeration: boolean; kind: 'ranking' | 'aggregation' | 'none' }`。`ranking` = 「哪个最高/排名/最多」；`aggregation` = 「一共/总收入/各店铺」；两者都要触发 facts 注入。

- [ ] **Step 1: 写失败测试**

```typescript
// tests/enumerationIntent.test.ts
import { describe, it, expect } from 'vitest';
import { classifyEnumerationIntent } from '../src/answerTrust/enumerationIntent.js';

describe('classifyEnumerationIntent', () => {
  it('识别排名类问题', () => {
    expect(classifyEnumerationIntent('昨天哪个店铺收入最高，成本多少')).toEqual({
      isEnumeration: true,
      kind: 'ranking',
    });
  });
  it('识别聚合类问题', () => {
    expect(classifyEnumerationIntent('上月各店铺一共卖了多少')).toEqual({
      isEnumeration: true,
      kind: 'aggregation',
    });
  });
  it('普通明细查询不触发', () => {
    expect(classifyEnumerationIntent('订单号 123 的付款时间')).toEqual({
      isEnumeration: false,
      kind: 'none',
    });
  });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `cd finance-agents/enterprise_ai_assistant && npm test -- enumerationIntent`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

```typescript
// src/answerTrust/enumerationIntent.ts
export interface EnumerationIntent {
  isEnumeration: boolean;
  kind: 'ranking' | 'aggregation' | 'none';
}

const RANKING_PATTERNS = [/哪(个|家|些)/, /最(高|多|大|低|少)/, /排名/, /排行/, /top\s*\d+/i, /前\s*\d+\s*(名|家)/];
const AGGREGATION_PATTERNS = [/各(个)?(店铺|店|渠道|平台)/, /所有(店铺|店|渠道)/, /一共/, /总(收入|成本|金额|销售|销量|额)/, /合计/, /汇总/];

export function classifyEnumerationIntent(question: string): EnumerationIntent {
  const text = question || '';
  if (RANKING_PATTERNS.some((re) => re.test(text))) {
    return { isEnumeration: true, kind: 'ranking' };
  }
  if (AGGREGATION_PATTERNS.some((re) => re.test(text))) {
    return { isEnumeration: true, kind: 'aggregation' };
  }
  return { isEnumeration: false, kind: 'none' };
}
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- enumerationIntent`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/enumerationIntent.ts finance-agents/enterprise_ai_assistant/tests/enumerationIntent.test.ts
git commit -m "feat(enterprise-ai): 新增枚举/排名类问题意图判定"
```

---

### Task 2: 枚举事实类型定义

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/answerTrust/types.ts`（在文件末尾追加）

**Interfaces:**
- Produces: `EnumerationDatasetFact`、`EnumerationFacts` 类型。后续 Task 3/4/6/7/8 依赖这些类型。
- 说明：枚举更正走 server.ts 直接改写答案（Task 7），不经 `applyAnswerPolicy` 分发，故 **不** 新增 `AnswerPolicyAction` 变体，避免死枚举。

- [ ] **Step 1: 在 types.ts 末尾追加枚举事实类型**

```typescript
export interface EnumerationDatasetFact {
  datasetId: string;
  datasetName: string;
  rowCount: number;
  maxBizDate: string | null;
  revenueSum: number | null;
}

export interface EnumerationFacts {
  dateRange: AnalysisDateRange | null;
  datasets: EnumerationDatasetFact[];
  totalDatasetCount: number;
  staleDatasets: EnumerationDatasetFact[];
}
```

- [ ] **Step 2: 类型检查**

Run: `cd finance-agents/enterprise_ai_assistant && npx tsc --noEmit`
Expected: 无新增错误

- [ ] **Step 3: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/types.ts
git commit -m "feat(enterprise-ai): 新增枚举事实类型"
```

---

### Task 3: 枚举事实生成与渲染（factsPreamble）

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/factsPreamble.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/factsPreamble.test.ts`

**Interfaces:**
- Consumes: `InternalQueryGateway`（`src/internalServer.ts`，方法 `runReadonlyQuery({ companyId, sql, params, statementTimeoutMs })`，返回 `{ rows: Record<string,unknown>[]; rowCount: number }`）；`EnumerationFacts` / `AnalysisDateRange`（Task 2）。
- Produces:
  - `buildEnumerationFacts(input: { companyId: string; dateRange: AnalysisDateRange | null; queryGateway: Pick<InternalQueryGateway,'runReadonlyQuery'>; timeoutMs: number }): Promise<EnumerationFacts | null>`（查询失败/超时返回 null，不抛）。
  - `renderEnumerationFactsMarkdown(facts: EnumerationFacts): string`。

- [ ] **Step 1: 写失败测试**

```typescript
// tests/factsPreamble.test.ts
import { describe, it, expect } from 'vitest';
import { buildEnumerationFacts, renderEnumerationFactsMarkdown } from '../src/answerTrust/factsPreamble.js';

const fakeGateway = (rows: Record<string, unknown>[]) => ({
  runReadonlyQuery: async () => ({ rows, rowCount: rows.length }),
});

describe('buildEnumerationFacts', () => {
  it('聚合每个数据集的行数/最新业务日期/收入，并标出过期数据集', async () => {
    const facts = await buildEnumerationFacts({
      companyId: 'c1',
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
      queryGateway: fakeGateway([
        { dataset_id: 'd1', dataset_name: 'A店订单', row_count: '100', max_biz_date: '2026-07-04', revenue_sum: '1000' },
        { dataset_id: 'd2', dataset_name: 'B店订单', row_count: '5', max_biz_date: '2026-07-03', revenue_sum: '50' },
      ]),
      timeoutMs: 5000,
    });
    expect(facts?.totalDatasetCount).toBe(2);
    expect(facts?.datasets).toHaveLength(2);
    expect(facts?.staleDatasets.map((d) => d.datasetId)).toEqual(['d2']); // 07-03 < 请求窗口末日 07-04
  });

  it('查询抛错时返回 null，不影响主流程', async () => {
    const facts = await buildEnumerationFacts({
      companyId: 'c1',
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
      queryGateway: { runReadonlyQuery: async () => { throw new Error('timeout'); } },
      timeoutMs: 5000,
    });
    expect(facts).toBeNull();
  });
});

describe('renderEnumerationFactsMarkdown', () => {
  it('渲染完整清单并声明过期缺口', () => {
    const md = renderEnumerationFactsMarkdown({
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
      totalDatasetCount: 2,
      datasets: [
        { datasetId: 'd1', datasetName: 'A店订单', rowCount: 100, maxBizDate: '2026-07-04', revenueSum: 1000 },
        { datasetId: 'd2', datasetName: 'B店订单', rowCount: 5, maxBizDate: '2026-07-03', revenueSum: 50 },
      ],
      staleDatasets: [
        { datasetId: 'd2', datasetName: 'B店订单', rowCount: 5, maxBizDate: '2026-07-03', revenueSum: 50 },
      ],
    });
    expect(md).toContain('共 2 个数据集有数据');
    expect(md).toContain('A店订单');
    expect(md).toContain('B店订单');
    expect(md).toContain('数据止于 2026-07-03');
  });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- factsPreamble`
Expected: FAIL（模块不存在）

- [ ] **Step 3: 实现**

```typescript
// src/answerTrust/factsPreamble.ts
import type { InternalQueryGateway } from '../internalServer.js';
import type { AnalysisDateRange, EnumerationDatasetFact, EnumerationFacts } from './types.js';

// 只跨已授权视图，按 dataset_id 聚合当窗口行数 / 最新业务日期。
// 关键实现约束（均已对生产 enterprise_ai 视图 + 校验器实测）：
//  1. 两张明细视图的 biz_date 类型不同：browser_collection_records 是 date，
//     dataset_collection_records 是 varchar 且含少量非 ISO 值。UNION 前必须把
//     varchar 分支安全转 date：`CASE WHEN biz_date ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
//     THEN left(biz_date,10)::date ELSE NULL END`（非法值→NULL，窗口过滤自然排除）。
//  2. 两视图都只有 dataset_code（slug），没有 dataset_name；真实店铺名在
//     data_source_datasets.dataset_name，必须 LEFT JOIN 取回（Task 6 按店铺名匹配，
//     用 slug 会导致每次都误报遗漏）。
//  3. 日期过滤放到 UNION 之后（agg 里），使 varchar→NULL 的行在有窗口时被排除、
//     无窗口时保留计数。
//  4. gateway 校验器不允许 substring；用 left + CASE + ~ 正则（均已通过 validateReadonlySql）。
// revenue_sum 恒为 NULL（Phase 1 无绑定，行数+日期已足够支撑枚举与新鲜度）。
// 性能约束（实测生产：旧的 CASE...::date 过滤全表扫描 4.9s，超 3s anchor 超时→功能永久失效）：
// 必须让每条腿在 UNION 之前用【原生类型 + 索引友好谓词】各自先过滤，命中
// (company_id, dataset_id, biz_date, ...) btree 索引。优化后：窗口查询 64ms、无窗口 1.5s。
//   - browser 腿 biz_date 是 date：`biz_date >= $1::date`（$1/$2 date 参数）。
//   - dataset 腿 biz_date 是 varchar 且 ISO 格式：用【字符串比较】`biz_date >= $3`
//     （$3/$4 text 参数）——ISO 'YYYY-MM-DD' 字典序==日期序，索引可用，且避免每行 ::date 转换。
// 参数必须分腿传：同一 $1 既当 date 又当 text 会触发 pg "operator does not exist:
// character varying >= date"（已实测）。故传 4 个参数 [start, endExclusive, start, endExclusive]。
// max(biz_date) 输出用 text（两腿都归一为 ISO 文本，字典序即时间序）。
const ENUMERATION_SQL = `
  WITH rows_union AS (
    SELECT dataset_id, biz_date::text AS biz_date
    FROM browser_collection_records
    WHERE record_status <> 'deleted'
      AND ($1::date IS NULL OR biz_date >= $1::date)
      AND ($2::date IS NULL OR biz_date < $2::date)
    UNION ALL
    SELECT dataset_id, biz_date
    FROM dataset_collection_records
    WHERE record_status <> 'deleted'
      AND ($3::text IS NULL OR biz_date >= $3)
      AND ($4::text IS NULL OR biz_date < $4)
  ),
  agg AS (
    SELECT dataset_id, count(*) AS row_count, max(biz_date) AS max_biz_date
    FROM rows_union
    GROUP BY dataset_id
  )
  SELECT a.dataset_id,
         coalesce(d.dataset_name, a.dataset_id::text) AS dataset_name,
         a.row_count,
         a.max_biz_date,
         NULL::numeric AS revenue_sum
  FROM agg a
  LEFT JOIN data_source_datasets d ON d.id = a.dataset_id
  ORDER BY a.row_count DESC
`;

export async function buildEnumerationFacts(input: {
  companyId: string;
  dateRange: AnalysisDateRange | null;
  queryGateway: Pick<InternalQueryGateway, 'runReadonlyQuery'>;
  timeoutMs: number;
}): Promise<EnumerationFacts | null> {
  try {
    const start = input.dateRange?.start ?? null;
    const endExclusive = input.dateRange?.endExclusive ?? null;
    const result = await input.queryGateway.runReadonlyQuery({
      companyId: input.companyId,
      sql: ENUMERATION_SQL,
      // 分腿参数：$1/$2 date（browser 腿），$3/$4 text（dataset varchar 腿），同值传两遍。
      params: [start, endExclusive, start, endExclusive],
      statementTimeoutMs: input.timeoutMs,
    });
    const datasets: EnumerationDatasetFact[] = result.rows.map((row) => ({
      datasetId: String(row.dataset_id ?? ''),
      datasetName: String(row.dataset_name ?? row.dataset_id ?? ''),
      rowCount: toNumber(row.row_count) ?? 0,
      maxBizDate: row.max_biz_date ? String(row.max_biz_date) : null,
      revenueSum: toNumber(row.revenue_sum),
    }));
    const lastRequestedDay = input.dateRange ? addDays(input.dateRange.endExclusive, -1) : null;
    const staleDatasets = lastRequestedDay
      ? datasets.filter((d) => d.maxBizDate !== null && d.maxBizDate < lastRequestedDay)
      : [];
    return { dateRange: input.dateRange, datasets, totalDatasetCount: datasets.length, staleDatasets };
  } catch {
    return null;
  }
}

export function renderEnumerationFactsMarkdown(facts: EnumerationFacts): string {
  const lines: string[] = ['## 确定性事实（本轮问题时间窗内，务必据此穷举，勿凭记忆枚举）', ''];
  const windowText = facts.dateRange
    ? `${facts.dateRange.start} 至 ${addDays(facts.dateRange.endExclusive, -1)}`
    : '全部已接入数据';
  lines.push(`- 时间窗：${windowText}`);
  lines.push(`- 共 ${facts.totalDatasetCount} 个数据集有数据。回答排名/汇总/枚举时必须覆盖全部，禁止只列部分。`);
  lines.push('');
  lines.push('| 数据集ID | 名称 | 行数 | 最新业务日期 |');
  lines.push('|---|---|---|---|');
  for (const d of facts.datasets) {
    lines.push(`| ${d.datasetId} | ${d.datasetName} | ${d.rowCount} | ${d.maxBizDate ?? '无'} |`);
  }
  lines.push('');
  if (facts.staleDatasets.length > 0) {
    lines.push('- 新鲜度缺口（回答须显式声明）：');
    for (const d of facts.staleDatasets) {
      lines.push(`  - ${d.datasetName} 数据止于 ${d.maxBizDate}，晚于该日期的部分未采集。`);
    }
    lines.push('');
  }
  return lines.join('\n');
}

function toNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function addDays(date: string, days: number): string {
  const value = new Date(`${date}T00:00:00.000Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- factsPreamble`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/factsPreamble.ts finance-agents/enterprise_ai_assistant/tests/factsPreamble.test.ts
git commit -m "feat(enterprise-ai): 枚举事实生成与渲染(答前注入素材)"
```

---

### Task 4: 答前事实注入到会话上下文

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`（`WriteSessionContextInput` 增加可选 `enumerationFactsMarkdown`，拼进 markdown）
- Modify: `finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts`（`DbSessionStore.options` 增加 `queryGateway` + `anchorTimeoutMs`；`prepareSessionQuestion` 生成 facts 并传入）
- Modify: `finance-agents/enterprise_ai_assistant/src/index.ts`（构造 `DbSessionStore` 处注入 `queryGateway`、`anchorTimeoutMs`）
- Test: `finance-agents/enterprise_ai_assistant/tests/companyDataContextService.test.ts` 不动；新增 `tests/sessionQuestionFacts.test.ts` 验证 `prepareSessionQuestion` 在排名类问题时调用 gateway 并把 facts 写入。

**Interfaces:**
- Consumes: `buildEnumerationFacts` / `renderEnumerationFactsMarkdown`（Task 3）、`classifyEnumerationIntent`（Task 1）、`extractAnalysisScope`（`src/answerTrust/scopeExtractor.ts`，返回含 `dateRange` 的 `AnalysisScope`）。
- Produces: 无新导出；行为变更 = 排名/聚合类问题的会话上下文尾部追加事实清单。

- [ ] **Step 1: 写失败测试**

```typescript
// tests/sessionQuestionFacts.test.ts
import { describe, it, expect, vi } from 'vitest';
import { buildEnumerationPreamble } from '../src/runtime/sessionStore.js';

describe('buildEnumerationPreamble', () => {
  it('排名类问题触发 gateway 枚举并返回 markdown', async () => {
    const runReadonlyQuery = vi.fn(async () => ({
      rows: [{ dataset_id: 'd1', dataset_name: 'A店订单', row_count: '100', max_biz_date: '2026-07-04', revenue_sum: null }],
      rowCount: 1,
    }));
    const md = await buildEnumerationPreamble({
      companyId: 'c1',
      question: '2026-07-04 哪个店铺收入最高',
      queryGateway: { runReadonlyQuery },
      timeoutMs: 5000,
    });
    expect(runReadonlyQuery).toHaveBeenCalledOnce();
    expect(md).toContain('共 1 个数据集有数据');
  });

  it('明细类问题不触发 gateway', async () => {
    const runReadonlyQuery = vi.fn();
    const md = await buildEnumerationPreamble({
      companyId: 'c1',
      question: '订单号 123 的付款时间',
      queryGateway: { runReadonlyQuery },
      timeoutMs: 5000,
    });
    expect(runReadonlyQuery).not.toHaveBeenCalled();
    expect(md).toBeNull();
  });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- sessionQuestionFacts`
Expected: FAIL（`buildEnumerationPreamble` 未导出）

- [ ] **Step 3: 在 sessionStore.ts 新增并导出 `buildEnumerationPreamble`**

在 `src/runtime/sessionStore.ts` 顶部 import 区加入：
```typescript
import { classifyEnumerationIntent } from '../answerTrust/enumerationIntent.js';
import { buildEnumerationFacts, renderEnumerationFactsMarkdown } from '../answerTrust/factsPreamble.js';
import { extractAnalysisScope } from '../answerTrust/scopeExtractor.js';
import type { InternalQueryGateway } from '../internalServer.js';
```

在文件内新增导出函数：
```typescript
export async function buildEnumerationPreamble(input: {
  companyId: string;
  question: string;
  queryGateway: Pick<InternalQueryGateway, 'runReadonlyQuery'>;
  timeoutMs: number;
}): Promise<string | null> {
  const intent = classifyEnumerationIntent(input.question);
  if (!intent.isEnumeration) return null;
  const scope = extractAnalysisScope({ question: input.question, companyDataContext: null });
  const facts = await buildEnumerationFacts({
    companyId: input.companyId,
    dateRange: scope.dateRange,
    queryGateway: input.queryGateway,
    timeoutMs: input.timeoutMs,
  });
  if (!facts || facts.datasets.length === 0) return null;
  return renderEnumerationFactsMarkdown(facts);
}
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- sessionQuestionFacts`
Expected: PASS

- [ ] **Step 5: 接线 —— options 增加依赖并在 prepareSessionQuestion 使用**

在 `DbSessionStore.options` 类型（sessionStore.ts:282 起）追加：
```typescript
      queryGateway?: Pick<InternalQueryGateway, 'runReadonlyQuery'>;
      anchorTimeoutMs?: number;
```
在 `prepareSessionQuestion`（sessionStore.ts:368 起）内、`writeSessionContext` 调用前生成 preamble：
```typescript
    const enumerationFactsMarkdown = this.options.queryGateway
      ? await buildEnumerationPreamble({
          companyId: input.session.companyId,
          question: input.question,
          queryGateway: this.options.queryGateway,
          timeoutMs: this.options.anchorTimeoutMs ?? 8000,
        })
      : null;
```
并把 `enumerationFactsMarkdown` 传入 `writeSessionContext({... enumerationFactsMarkdown })`。

- [ ] **Step 6: contextWriter 拼接 facts**

在 `src/sessions/contextWriter.ts` 的 `WriteSessionContextInput` 增加：
```typescript
  enumerationFactsMarkdown?: string | null;
```
在拼 markdown 处（`companyContextMarkdown` 之后）追加：
```typescript
  const factsMarkdown = input.enumerationFactsMarkdown?.trim()
    ? `\n\n${input.enumerationFactsMarkdown.trim()}\n`
    : '';
```
并把 `factsMarkdown` 拼进最终写入的上下文字符串（紧跟公司数据上下文之后）。

- [ ] **Step 7: index.ts 注入 queryGateway**

在 `src/index.ts` 构造 `DbSessionStore` 的 options 里加入已有的 queryGateway 实例与 `anchorTimeoutMs: config` 对应值（复用 trust gate 用的同一 `queryGateway` 与超时配置）。

- [ ] **Step 8: 全量类型检查 + 相关测试**

Run: `npx tsc --noEmit && npm test -- sessionQuestionFacts factsPreamble`
Expected: PASS

- [ ] **Step 9: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src
git commit -m "feat(enterprise-ai): 排名/汇总类问题答前注入确定性事实清单"
```

---

### Task 5: Pack 渲染完整性声明（去掉「静默截断」）

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextRenderer.ts:40-47`
- Test: `finance-agents/enterprise_ai_assistant/tests/companyDataContextRenderer.test.ts`（追加用例）

**Interfaces:**
- 无新导出；`renderCompanyDataContextMarkdown` 在数据集数 > 20 时输出「共 N 个，仅展示前 20 个高频数据集；穷举/排名类问题必须先枚举」。

- [ ] **Step 1: 追加失败测试**

```typescript
it('数据集超过展示上限时声明总数与穷举要求', () => {
  const datasets = Array.from({ length: 23 }, (_, i) => makeDataset(`d${i}`)); // 复用文件内既有 makeDataset 工厂
  const md = renderCompanyDataContextMarkdown(makePack({ datasets }));
  expect(md).toContain('共 23 个已发布数据集');
  expect(md).toContain('仅展示');
  expect(md).toContain('穷举');
});
```
> 若测试文件没有 `makeDataset`/`makePack` 工厂，则在测试内直接构造最小 `CompanyDataContextPack`（`packType: 'company_data_context'`，`datasets` 为 23 个含 `stats`/`columns` 空数组的对象），与文件既有构造方式保持一致。

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- companyDataContextRenderer`
Expected: FAIL

- [ ] **Step 3: 实现（renderer.ts:42-47）**

将：
```typescript
  } else {
    lines.push('## 已发布数据集', '');
    for (const dataset of pack.datasets.slice(0, DEFAULT_MAX_DATASETS)) {
      lines.push(...renderDataset(dataset), '');
    }
  }
```
改为：
```typescript
  } else {
    lines.push('## 已发布数据集', '');
    if (pack.datasets.length > DEFAULT_MAX_DATASETS) {
      lines.push(
        `> 共 ${pack.datasets.length} 个已发布数据集，此处仅展示前 ${DEFAULT_MAX_DATASETS} 个高频数据集。` +
          `涉及排名/汇总/「有哪些」等穷举类问题时，必须先用 SQL 按数据集枚举，不能只依据下表作答。`,
        '',
      );
    }
    for (const dataset of pack.datasets.slice(0, DEFAULT_MAX_DATASETS)) {
      lines.push(...renderDataset(dataset), '');
    }
  }
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- companyDataContextRenderer`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/context/companyDataContextRenderer.ts finance-agents/enterprise_ai_assistant/tests/companyDataContextRenderer.test.ts
git commit -m "feat(enterprise-ai): pack 声明数据集总数与穷举要求, 消除静默截断"
```

---

### Task 6: 枚举比对 anchor（答后兜底 + 确定性更正素材）

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/enumerationAnchor.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/enumerationAnchor.test.ts`

**Interfaces:**
- Consumes: `EnumerationFacts`（Task 2）。
- Produces: `findMissingDatasets(input: { answer: string; facts: EnumerationFacts }): EnumerationDatasetFact[]`——返回 facts 中「有数据但答案未提及」的数据集（按名称子串匹配；忽略行数为 0 的）。

- [ ] **Step 1: 写失败测试**

```typescript
// tests/enumerationAnchor.test.ts
import { describe, it, expect } from 'vitest';
import { findMissingDatasets } from '../src/answerTrust/anchors/enumerationAnchor.js';
import type { EnumerationFacts } from '../src/answerTrust/types.js';

const facts: EnumerationFacts = {
  dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
  totalDatasetCount: 3,
  staleDatasets: [],
  datasets: [
    { datasetId: 'd1', datasetName: '博宽服务专营店-店铺订单', rowCount: 13225, maxBizDate: '2026-07-04', revenueSum: null },
    { datasetId: 'd2', datasetName: '博宽游戏拼多多订单', rowCount: 324, maxBizDate: '2026-07-04', revenueSum: null },
    { datasetId: 'd3', datasetName: '博宽数卡充值拼多多订单', rowCount: 80, maxBizDate: '2026-07-04', revenueSum: null },
  ],
};

describe('findMissingDatasets', () => {
  it('答案漏掉的有数据数据集会被列出', () => {
    const answer = '收入排名：1. 博宽服务专营店 ... 2. 博宽网游 ...'; // 漏了游戏、数卡充值
    const missing = findMissingDatasets({ answer, facts });
    expect(missing.map((d) => d.datasetId).sort()).toEqual(['d2', 'd3']);
  });

  it('答案覆盖全部时返回空', () => {
    const answer = '博宽服务专营店 / 博宽游戏 / 博宽数卡充值 都统计在内';
    expect(findMissingDatasets({ answer, facts })).toHaveLength(0);
  });

  it('非店铺数据集(中台表/纯 ascii slug)不参与遗漏判定', () => {
    // 枚举 SQL 会带出中台交易明细表(如 public.ods_yxst_trd_order_di_o)等非店铺数据集，
    // 店铺排名类回答不会按其英文表名点名，不能因此误报「遗漏」。
    const factsWithBackend: EnumerationFacts = {
      ...facts,
      datasets: [
        ...facts.datasets,
        { datasetId: 'bk', datasetName: 'public.ods_yxst_trd_order_di_o', rowCount: 50534, maxBizDate: '2026-07-04', revenueSum: null },
      ],
    };
    const answer = '博宽服务专营店 / 博宽游戏 / 博宽数卡充值';
    expect(findMissingDatasets({ answer, facts: factsWithBackend }).map((d) => d.datasetId)).toEqual([]);
  });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- enumerationAnchor`
Expected: FAIL

- [ ] **Step 3: 实现**

```typescript
// src/answerTrust/anchors/enumerationAnchor.ts
import type { EnumerationDatasetFact, EnumerationFacts } from '../types.js';

// 数据集名多为「<店铺名>-店铺订单」「<店铺名>拼多多订单」等；取「订单/店铺订单/账单」
// 之前的核心店铺名做子串匹配，避免后缀噪声导致误判为遗漏。
function coreShopName(datasetName: string): string {
  return datasetName
    .replace(/[-—]?店铺订单$/, '')
    .replace(/(拼多多|淘宝|京东|抖音)?(订单|账单|收支明细)$/, '')
    .trim();
}

// 只有含中文的店铺名才参与遗漏判定：枚举 SQL 会带出中台交易明细等纯英文/slug 命名的
// 非店铺数据集，店铺排名类回答不会按其表名点名，纳入会造成假的「遗漏」更正。
const HAS_CJK = /[一-鿿]/;

export function findMissingDatasets(input: {
  answer: string;
  facts: EnumerationFacts;
}): EnumerationDatasetFact[] {
  const answer = input.answer || '';
  return input.facts.datasets.filter((d) => {
    if (d.rowCount <= 0) return false;
    const core = coreShopName(d.datasetName);
    if (!core || !HAS_CJK.test(core)) return false;
    return !answer.includes(core);
  });
}
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- enumerationAnchor`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/enumerationAnchor.ts finance-agents/enterprise_ai_assistant/tests/enumerationAnchor.test.ts
git commit -m "feat(enterprise-ai): 枚举比对 anchor 检出答案遗漏的有数据数据集"
```

---

### Task 7: 答后确定性更正接线（server + answerPolicy）

> **设计说明（对原 brainstorm 的落地细化）：** 因事实已在答前注入，遗漏是小概率；一旦发生，直接用已知 facts **确定性追加更正块**，比让模型「重答一次」更快、更准，也避免 answer 已流式输出后再替换的糟糕体验。这是「准优先但不常慢」的最终形态。

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/answerTrust/answerPolicy.ts`（新增更正块渲染）
- Modify: `finance-agents/enterprise_ai_assistant/src/server.ts:427-477`（trust 评估后跑枚举比对，命中则改写 `persistedAnswer`）
- Test: `finance-agents/enterprise_ai_assistant/tests/answerTrustAnswerPolicy.test.ts`（追加）

**Interfaces:**
- Consumes: `findMissingDatasets`（Task 6）、`buildEnumerationFacts`（Task 3）、`EnumerationDatasetFact`。
- Produces: `appendEnumerationCorrection(answer: string, missing: EnumerationDatasetFact[]): string`（answerPolicy.ts 导出）。

- [ ] **Step 1: 追加失败测试**

```typescript
// tests/answerTrustAnswerPolicy.test.ts 追加
import { appendEnumerationCorrection } from '../src/answerTrust/answerPolicy.js';

it('appendEnumerationCorrection 在顶部追加遗漏店铺更正块', () => {
  const out = appendEnumerationCorrection('原始排名……', [
    { datasetId: 'd2', datasetName: '博宽游戏拼多多订单', rowCount: 324, maxBizDate: '2026-07-04', revenueSum: null },
  ]);
  expect(out).toContain('数据完整性更正');
  expect(out).toContain('博宽游戏拼多多订单');
  expect(out).toContain('324');
  expect(out).toContain('原始排名……');
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- answerTrustAnswerPolicy`
Expected: FAIL

- [ ] **Step 3: 实现 appendEnumerationCorrection（answerPolicy.ts）**

```typescript
// src/answerTrust/answerPolicy.ts 追加
import type { EnumerationDatasetFact } from './types.js';

export function appendEnumerationCorrection(
  answer: string,
  missing: EnumerationDatasetFact[],
): string {
  if (missing.length === 0) return answer;
  const lines = [
    '> ⚠️ 数据完整性更正：以下数据集在本时间窗内有数据，但上文未纳入，请一并考虑：',
    ...missing.map((d) => `> - ${d.datasetName}：${d.rowCount} 条记录（业务日期至 ${d.maxBizDate ?? '未知'}）`),
    '',
  ];
  return `${lines.join('\n')}\n${answer}`;
}
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- answerTrustAnswerPolicy`
Expected: PASS

- [ ] **Step 5: server.ts 接线**

在 `src/server.ts` 顶部 import：
```typescript
import { classifyEnumerationIntent } from './answerTrust/enumerationIntent.js';
import { buildEnumerationFacts } from './answerTrust/factsPreamble.js';
import { findMissingDatasets } from './answerTrust/anchors/enumerationAnchor.js';
import { appendEnumerationCorrection } from './answerTrust/answerPolicy.js';
import { extractAnalysisScope } from './answerTrust/scopeExtractor.js';
```
在 `const persistedAnswer = applyAnswerPolicy(candidateAnswer, trustReport);`（server.ts:477）之后追加：
```typescript
      let finalPersistedAnswer = persistedAnswer;
      if (deps.queryGateway && classifyEnumerationIntent(parsed.data.message).isEnumeration) {
        try {
          const scope = extractAnalysisScope({ question: parsed.data.message, companyDataContext: null });
          const facts = await buildEnumerationFacts({
            companyId: user.companyId,
            dateRange: scope.dateRange,
            queryGateway: deps.queryGateway,
            timeoutMs: deps.config.anchorTimeoutMs ?? 8000,
          });
          if (facts) {
            const missing = findMissingDatasets({ answer: candidateAnswer, facts });
            if (missing.length > 0) {
              finalPersistedAnswer = appendEnumerationCorrection(finalPersistedAnswer, missing);
              log.info('enumeration correction applied', { runId, missing: missing.length });
            }
          }
        } catch (enumError) {
          log.error('enumeration guard failed', {
            runId,
            message: enumError instanceof Error ? enumError.message : String(enumError),
          });
        }
      }
```
并把后续使用 `persistedAnswer` 的两处（流式 `最终答案：${persistedAnswer}` 与 `createMessage` 落库内容）改为 `finalPersistedAnswer`。
> 若 `deps` 尚无 `queryGateway`/`config.anchorTimeoutMs`，在 `ServerDeps` 类型与 `index.ts` 构造处补上（复用 trust gate 同一实例与配置）。

- [ ] **Step 6: 类型检查 + 全量测试**

Run: `npx tsc --noEmit && npm test`
Expected: PASS（全绿）

- [ ] **Step 7: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src
git commit -m "feat(enterprise-ai): 答后枚举兜底, 遗漏数据集确定性更正"
```

---

### Task 8: Phase 1 端到端本地验证

**Files:**
- Test: `finance-agents/enterprise_ai_assistant/tests/enumerationGuardIntegration.test.ts`（集成，钉死本次「漏 2 家拼多多店」故障）

**Interfaces:**
- Consumes: `buildEnumerationFacts` + `findMissingDatasets`，用假 gateway 复刻 20 数据集、答案只覆盖 18 个的场景。

- [ ] **Step 1: 写集成测试**

```typescript
// tests/enumerationGuardIntegration.test.ts
import { describe, it, expect } from 'vitest';
import { buildEnumerationFacts } from '../src/answerTrust/factsPreamble.js';
import { findMissingDatasets } from '../src/answerTrust/anchors/enumerationAnchor.js';

describe('枚举守卫集成（复刻 2026-07-04 漏店铺故障）', () => {
  it('20 数据集、答案仅覆盖 18 个 → 检出 2 个遗漏', async () => {
    const rows = Array.from({ length: 20 }, (_, i) => ({
      dataset_id: `d${i}`,
      dataset_name: i === 5 ? '博宽游戏拼多多订单' : i === 6 ? '博宽数卡充值拼多多订单' : `店铺${i}订单`,
      row_count: String(100 + i),
      max_biz_date: '2026-07-04',
      revenue_sum: null,
    }));
    const facts = await buildEnumerationFacts({
      companyId: 'c1',
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
      queryGateway: { runReadonlyQuery: async () => ({ rows, rowCount: rows.length }) },
      timeoutMs: 5000,
    });
    // 答案覆盖除「博宽游戏」「博宽数卡充值」外的 18 个
    const answer = facts!.datasets
      .filter((d) => !d.datasetName.startsWith('博宽游戏') && !d.datasetName.startsWith('博宽数卡充值'))
      .map((d) => d.datasetName)
      .join('、');
    const missing = findMissingDatasets({ answer, facts: facts! });
    expect(missing.map((d) => d.datasetName).sort()).toEqual(
      ['博宽数卡充值拼多多订单', '博宽游戏拼多多订单'].sort(),
    );
  });
});
```

- [ ] **Step 2: 运行确认通过**

Run: `npm test -- enumerationGuardIntegration`
Expected: PASS

- [ ] **Step 3: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/tests/enumerationGuardIntegration.test.ts
git commit -m "test(enterprise-ai): 钉死漏店铺回归(Phase1 E2E)"
```

> **Phase 1 可发布检查点**：`npm test` 全绿、`npx tsc --noEmit` 无错。合入 main 部署后，用生产原题「昨天哪个店铺收入最高」验证枚举 20/20 不漏、抖音断档被声明。Phase 2 未上线前，成本口径仍可能错——此为已知、下一阶段修复。

---

# Phase 2：指标口径化（根治「错」）

### Task 9: canonical 指标注册表（metricRegistry）

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/metricRegistry.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/metricRegistry.test.ts`

**Interfaces:**
- Produces: `CANONICAL_METRICS`（只读数组，元素 `{ metricCode; label; kind: 'base' | 'derived' }`）、`isCanonicalMetric(code: string): boolean`、`type CanonicalMetricCode`。这是词表唯一事实来源（扩展性 Tier B 的单点）。

- [ ] **Step 1: 写失败测试**

```typescript
// tests/metricRegistry.test.ts
import { describe, it, expect } from 'vitest';
import { CANONICAL_METRICS, isCanonicalMetric } from '../src/answerTrust/metricRegistry.js';

describe('metricRegistry', () => {
  it('包含六个基础指标', () => {
    const codes = CANONICAL_METRICS.filter((m) => m.kind === 'base').map((m) => m.metricCode).sort();
    expect(codes).toEqual(['cogs', 'fee', 'order_count', 'refund', 'revenue', 'settlement_amount']);
  });
  it('isCanonicalMetric 校验成员', () => {
    expect(isCanonicalMetric('cogs')).toBe(true);
    expect(isCanonicalMetric('gross_profit')).toBe(false);
  });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- metricRegistry`
Expected: FAIL

- [ ] **Step 3: 实现**

```typescript
// src/answerTrust/metricRegistry.ts
export type CanonicalMetricKind = 'base' | 'derived';

export interface CanonicalMetricDef {
  metricCode: string;
  label: string;
  kind: CanonicalMetricKind;
}

// 唯一事实来源。新增基础口径 = 此处加一行（扩展性 Tier B）。
// derived（如毛利=收入-成本）留接缝，本期不实现。
export const CANONICAL_METRICS: readonly CanonicalMetricDef[] = [
  { metricCode: 'revenue', label: '收入', kind: 'base' },
  { metricCode: 'cogs', label: '商品成本', kind: 'base' },
  { metricCode: 'refund', label: '退款', kind: 'base' },
  { metricCode: 'fee', label: '平台费用', kind: 'base' },
  { metricCode: 'settlement_amount', label: '结算金额', kind: 'base' },
  { metricCode: 'order_count', label: '订单数', kind: 'base' },
];

export type CanonicalMetricCode = (typeof CANONICAL_METRICS)[number]['metricCode'];

const CODES = new Set(CANONICAL_METRICS.map((m) => m.metricCode));

export function isCanonicalMetric(code: string): boolean {
  return CODES.has(code);
}
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- metricRegistry`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/metricRegistry.ts finance-agents/enterprise_ai_assistant/tests/metricRegistry.test.ts
git commit -m "feat(enterprise-ai): canonical 指标单一注册表"
```

---

### Task 10: 指标绑定解析与 rowFilter DSL 校验（metricBindings）

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/metricBindings.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/metricBindings.test.ts`

**Interfaces:**
- Consumes: `isCanonicalMetric`（Task 9）。
- Produces:
  - `type MetricBinding = { metricCode: string; field: string; agg: 'SUM'|'COUNT'|'COUNT_DISTINCT'; rowFilter: string | null; dateField: string; status: string }`
  - `type MetricRowFilter = { column: string; op: '='|'IN'; values: string[] }[]`（AND 连接的条件列表）
  - `parseRowFilter(expr: string | null): MetricRowFilter | null`（非法返回 null）
  - `validateBinding(binding: unknown, availableColumns: string[]): { ok: true; binding: MetricBinding } | { ok: false; reason: string }`

- [ ] **Step 1: 写失败测试**

```typescript
// tests/metricBindings.test.ts
import { describe, it, expect } from 'vitest';
import { parseRowFilter, validateBinding } from '../src/answerTrust/metricBindings.js';

describe('parseRowFilter', () => {
  it('解析等值', () => {
    expect(parseRowFilter("order_type = '供货'")).toEqual([{ column: 'order_type', op: '=', values: ['供货'] }]);
  });
  it('解析 IN 与 AND', () => {
    expect(parseRowFilter("order_type = '供货' AND form_type IN ('正向交易','退款')")).toEqual([
      { column: 'order_type', op: '=', values: ['供货'] },
      { column: 'form_type', op: 'IN', values: ['正向交易', '退款'] },
    ]);
  });
  it('拒绝非法表达式(子查询/函数/OR)', () => {
    expect(parseRowFilter('order_type = foo()')).toBeNull();
    expect(parseRowFilter("a='1' OR b='2'")).toBeNull();
    expect(parseRowFilter('1=1; DROP TABLE x')).toBeNull();
  });
  it('空过滤返回空数组', () => {
    expect(parseRowFilter(null)).toEqual([]);
  });
});

describe('validateBinding', () => {
  const cols = ['tax_sale_amount', 'order_type', 'biz_date'];
  it('接受合法绑定', () => {
    const r = validateBinding(
      { metric_code: 'cogs', field: 'tax_sale_amount', agg: 'SUM', row_filter: "order_type = '供货'", date_field: 'biz_date', status: 'manual_confirmed' },
      cols,
    );
    expect(r.ok).toBe(true);
  });
  it('拒绝非 canonical 指标', () => {
    const r = validateBinding({ metric_code: 'gross_profit', field: 'tax_sale_amount', agg: 'SUM', row_filter: null, date_field: 'biz_date' }, cols);
    expect(r).toEqual({ ok: false, reason: expect.stringContaining('canonical') });
  });
  it('拒绝引用不存在的列', () => {
    const r = validateBinding({ metric_code: 'cogs', field: 'not_a_col', agg: 'SUM', row_filter: null, date_field: 'biz_date' }, cols);
    expect(r.ok).toBe(false);
  });
  it('拒绝 row_filter 引用不存在的列', () => {
    const r = validateBinding({ metric_code: 'cogs', field: 'tax_sale_amount', agg: 'SUM', row_filter: "ghost = '1'", date_field: 'biz_date' }, cols);
    expect(r.ok).toBe(false);
  });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- metricBindings`
Expected: FAIL

- [ ] **Step 3: 实现**

```typescript
// src/answerTrust/metricBindings.ts
import { isCanonicalMetric } from './metricRegistry.js';

export type MetricAgg = 'SUM' | 'COUNT' | 'COUNT_DISTINCT';

export interface MetricBinding {
  metricCode: string;
  field: string;
  agg: MetricAgg;
  rowFilter: string | null;
  dateField: string;
  status: string;
}

export interface MetricRowCondition {
  column: string;
  op: '=' | 'IN';
  values: string[];
}
export type MetricRowFilter = MetricRowCondition[];

const IDENT = /^[a-zA-Z_][a-zA-Z0-9_]*$/;

// 受限 DSL：<col> = '值'  |  <col> IN ('a','b')  ，多条以 AND 连接。
// 任何不符者返回 null（视为无绑定，禁止拼进 SQL）。
export function parseRowFilter(expr: string | null): MetricRowFilter | null {
  if (expr == null || expr.trim() === '') return [];
  const parts = expr.split(/\s+AND\s+/i);
  const out: MetricRowFilter = [];
  for (const raw of parts) {
    const seg = raw.trim();
    const eq = seg.match(/^([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*'([^']*)'$/);
    if (eq && IDENT.test(eq[1])) {
      out.push({ column: eq[1], op: '=', values: [eq[2]] });
      continue;
    }
    const inm = seg.match(/^([a-zA-Z_][a-zA-Z0-9_]*)\s+IN\s*\(([^)]*)\)$/i);
    if (inm && IDENT.test(inm[1])) {
      const values = inm[2].split(',').map((v) => v.trim());
      if (values.every((v) => /^'[^']*'$/.test(v))) {
        out.push({ column: inm[1], op: 'IN', values: values.map((v) => v.slice(1, -1)) });
        continue;
      }
    }
    return null; // 任一段非法 → 整体拒绝
  }
  return out;
}

export function validateBinding(
  binding: unknown,
  availableColumns: string[],
): { ok: true; binding: MetricBinding } | { ok: false; reason: string } {
  if (typeof binding !== 'object' || binding === null) return { ok: false, reason: 'binding 非对象' };
  const b = binding as Record<string, unknown>;
  const metricCode = String(b.metric_code ?? '');
  const field = String(b.field ?? '');
  const agg = String(b.agg ?? 'SUM').toUpperCase();
  const dateField = String(b.date_field ?? '');
  const rowFilter = b.row_filter == null ? null : String(b.row_filter);
  const cols = new Set(availableColumns);

  if (!isCanonicalMetric(metricCode)) return { ok: false, reason: `metric_code 不在 canonical 词表: ${metricCode}` };
  if (agg !== 'SUM' && agg !== 'COUNT' && agg !== 'COUNT_DISTINCT') return { ok: false, reason: `不支持的 agg: ${agg}` };
  if (agg !== 'COUNT' && !cols.has(field)) return { ok: false, reason: `field 不存在: ${field}` };
  // date_field 是必填：指标一律按日期窗口聚合，缺失会让下游窗口过滤失去归属列。
  if (!dateField || !cols.has(dateField)) return { ok: false, reason: `date_field 缺失或不存在: ${dateField}` };
  const parsed = parseRowFilter(rowFilter);
  if (parsed === null) return { ok: false, reason: `row_filter 非法: ${rowFilter}` };
  for (const cond of parsed) {
    if (!cols.has(cond.column)) return { ok: false, reason: `row_filter 引用列不存在: ${cond.column}` };
  }
  return {
    ok: true,
    binding: { metricCode, field, agg: agg as MetricAgg, rowFilter, dateField, status: String(b.status ?? '') },
  };
}
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- metricBindings`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/metricBindings.ts finance-agents/enterprise_ai_assistant/tests/metricBindings.test.ts
git commit -m "feat(enterprise-ai): 指标绑定解析与 rowFilter 受限 DSL 校验"
```

---

### Task 11: dataset 携带 metrics（类型 + 仓库 + 构建）

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextTypes.ts`（`CompanyDataContextDataset` 增加 `metrics: MetricBinding[]`）
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextDataRepository.ts`（从 `meta.semantic_profile.metrics` 读取）
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextBuilder.ts`（透传 metrics 到 dataset）
- Test: `finance-agents/enterprise_ai_assistant/tests/companyDataContextBuilder.test.ts`（追加）

**Interfaces:**
- Consumes: `MetricBinding` / `validateBinding`（Task 10）。
- Produces: `CompanyDataContextDataset.metrics: MetricBinding[]`（仅含通过校验的绑定；非法绑定丢弃并计入现有 `dataGaps`/`coverageNotes` 视实现而定）。

- [ ] **Step 1: 追加失败测试（builder 读取并保留合法 metrics）**

```typescript
// tests/companyDataContextBuilder.test.ts 追加
it('从 meta.semantic_profile.metrics 读取合法指标绑定', () => {
  const pack = buildCompanyDataContextPack(/* 传入含如下 dataset 行的仓库结果 */); // 复用文件既有构造/夹具
  const ds = pack.datasets.find((d) => d.datasetId === 'trade');
  expect(ds?.metrics).toEqual([
    { metricCode: 'cogs', field: 'tax_sale_amount', agg: 'SUM', rowFilter: "order_type = '供货'", dateField: 'biz_date', status: 'manual_confirmed' },
  ]);
});
```
> 依据 builder 现有夹具形态构造：dataset 行 `schema_summary.columns` 含 `tax_sale_amount/order_type/biz_date`，`meta.semantic_profile.metrics` 含上述一条绑定。

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- companyDataContextBuilder`
Expected: FAIL

- [ ] **Step 3: 类型改动**

在 `companyDataContextTypes.ts` `CompanyDataContextDataset` 接口追加：
```typescript
  metrics: import('../answerTrust/metricBindings.js').MetricBinding[];
```
（或顶部具名 import 后写 `metrics: MetricBinding[];`）

- [ ] **Step 4: 仓库/构建透传**

在 dataset 组装处（`companyDataContextDataRepository.ts` 读 `meta.semantic_profile` 附近，或 builder 组 dataset 时）：
```typescript
import { validateBinding, type MetricBinding } from '../answerTrust/metricBindings.js';

function extractMetrics(semanticProfile: unknown, columns: { name: string }[]): MetricBinding[] {
  const raw = (semanticProfile as { metrics?: unknown })?.metrics;
  if (!Array.isArray(raw)) return [];
  const colNames = columns.map((c) => c.name);
  const out: MetricBinding[] = [];
  for (const item of raw) {
    const r = validateBinding(item, colNames);
    if (r.ok) out.push(r.binding);
  }
  return out;
}
```
并在构造 dataset 对象时加入 `metrics: extractMetrics(semanticProfile, columns)`。

- [ ] **Step 5: 运行确认通过 + 类型检查**

Run: `npx tsc --noEmit && npm test -- companyDataContextBuilder`
Expected: PASS

- [ ] **Step 6: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/context
git commit -m "feat(enterprise-ai): dataset 携带并校验 metric 绑定"
```

---

### Task 12: 通用指标 anchor（metricAnchor）

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/metricAnchor.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/metricAnchor.test.ts`

**Interfaces:**
- Consumes: `MetricBinding` + `parseRowFilter`（Task 10）、`AnalysisScope`（types）。
- Produces: `buildMetricAnchorSql(input: { datasetId: string; binding: MetricBinding; dateRange: AnalysisDateRange | null }): { sql: string; params: unknown[] }`——生成对 `enterprise_ai.dataset_collection_records` / `browser_collection_records` 的聚合 SQL，`row_filter` 以参数化 `payload->>col = $n` 注入。

- [ ] **Step 1: 写失败测试**

```typescript
// tests/metricAnchor.test.ts
import { describe, it, expect } from 'vitest';
import { buildMetricAnchorSql } from '../src/answerTrust/anchors/metricAnchor.js';

describe('buildMetricAnchorSql', () => {
  it('SUM + rowFilter 生成参数化聚合 SQL', () => {
    const { sql, params } = buildMetricAnchorSql({
      datasetId: 'ds1',
      binding: { metricCode: 'cogs', field: 'tax_sale_amount', agg: 'SUM', rowFilter: "order_type = '供货'", dateField: 'biz_date', status: 'manual_confirmed' },
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
    });
    expect(sql).toContain('enterprise_ai.dataset_collection_records');
    expect(sql).toContain("payload->>'order_type'");
    expect(sql.toUpperCase()).toContain('SUM');
    expect(params).toContain('ds1');
    expect(params).toContain('供货');
    expect(params).toContain('2026-07-04');
  });
  it('COUNT 不需要 field', () => {
    const { sql } = buildMetricAnchorSql({
      datasetId: 'ds1',
      binding: { metricCode: 'order_count', field: '', agg: 'COUNT', rowFilter: null, dateField: 'biz_date', status: 'manual_confirmed' },
      dateRange: null,
    });
    expect(sql.toUpperCase()).toContain('COUNT(*)');
  });
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- metricAnchor`
Expected: FAIL

- [ ] **Step 3: 实现**

```typescript
// src/answerTrust/anchors/metricAnchor.ts
import type { AnalysisDateRange } from '../types.js';
import { parseRowFilter, type MetricBinding } from '../metricBindings.js';

// 数据集实际来源两张明细表；dataset_collection_records 覆盖中台类, browser_collection_records
// 覆盖浏览器采集类。anchor 统一查 dataset_collection_records（中台交易明细在此），
// 若未来需要浏览器侧指标可再加分支。行过滤全部参数化, 杜绝注入。
export function buildMetricAnchorSql(input: {
  datasetId: string;
  binding: MetricBinding;
  dateRange: AnalysisDateRange | null;
}): { sql: string; params: unknown[] } {
  const { binding } = input;
  const params: unknown[] = [input.datasetId];
  const where: string[] = ['dataset_id = $1', "record_status <> 'deleted'"];

  if (input.dateRange) {
    params.push(input.dateRange.start);
    // dataset_collection_records.biz_date 是 varchar(32) 的 ISO 日期串（与 Task 3 同一坑）：
    // 必须用 ::text 字符串比较（ISO 字典序==日期序），::date 会在运行时抛
    // "operator does not exist: character varying >= date"。
    where.push(`biz_date >= $${params.length}::text`);
    params.push(input.dateRange.endExclusive);
    where.push(`biz_date < $${params.length}::text`);
  }

  const conds = parseRowFilter(binding.rowFilter) ?? [];
  for (const cond of conds) {
    if (cond.op === '=') {
      params.push(cond.values[0]);
      where.push(`payload->>'${cond.column}' = $${params.length}`);
    } else {
      const placeholders = cond.values.map((v) => {
        params.push(v);
        return `$${params.length}`;
      });
      where.push(`payload->>'${cond.column}' IN (${placeholders.join(', ')})`);
    }
  }

  let agg: string;
  if (binding.agg === 'COUNT') {
    agg = 'COUNT(*)';
  } else if (binding.agg === 'COUNT_DISTINCT') {
    agg = `COUNT(DISTINCT payload->>'${binding.field}')`;
  } else {
    // SUM：payload 值可能带货币符号/千分位, 清洗后转 numeric。
    // 与 revenueAnchors 同一守卫：清洗后必须匹配纯数值形态才 ::numeric，
    // 否则置 NULL——防止错绑字段(日期/编号)抛 invalid input syntax，
    // 也防止 '(1,234.56)' 这类会计负数被剥括号后静默变正。
    const cleaned = `regexp_replace(payload->>'${binding.field}', '[^0-9.-]', '', 'g')`;
    agg = `SUM(CASE WHEN ${cleaned} ~ '^-?[0-9]+(\\.[0-9]+)?$' THEN ${cleaned}::numeric ELSE NULL END)`;
  }

  const sql = `
    SELECT ${agg} AS amount, COUNT(*) AS row_count
    FROM enterprise_ai.dataset_collection_records
    WHERE ${where.join(' AND ')}
  `;
  return { sql, params };
}
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- metricAnchor`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src/answerTrust/anchors/metricAnchor.ts finance-agents/enterprise_ai_assistant/tests/metricAnchor.test.ts
git commit -m "feat(enterprise-ai): 通用指标 anchor 按绑定公式生成校验 SQL"
```

---

### Task 13: Pack 渲染「可信口径」段 + 指标 anchor 接入 planner

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/context/companyDataContextRenderer.ts`（`renderDataset` 内追加口径段）
- Modify: `finance-agents/enterprise_ai_assistant/src/answerTrust/anchorPlanner.ts`（成本类问题规划 metric anchor）
- Modify: `finance-agents/enterprise_ai_assistant/src/answerTrust/types.ts`（`RequiredTrustCheck` 增加 `'metric_cost_anchor'`）
- Test: `tests/companyDataContextRenderer.test.ts` + `tests/answerTrustAnchorPlanner.test.ts`（各追加）

**Interfaces:**
- Consumes: `dataset.metrics`（Task 11）、`buildMetricAnchorSql`（Task 12）、`CANONICAL_METRICS`（Task 9）。
- Produces: renderer 对有绑定的数据集输出「可信口径：cogs = SUM(tax_sale_amount) WHERE order_type='供货'」；对成本问题、目标数据集无 cogs 绑定者输出「无可信成本口径」。

- [ ] **Step 1: 追加 renderer 失败测试**

```typescript
it('渲染数据集的可信口径与无口径声明', () => {
  const withCogs = makeDataset('trade', { metrics: [{ metricCode: 'cogs', field: 'tax_sale_amount', agg: 'SUM', rowFilter: "order_type = '供货'", dateField: 'biz_date', status: 'manual_confirmed' }] });
  const noCogs = makeDataset('tb', { metrics: [{ metricCode: 'revenue', field: '买家实付金额', agg: 'SUM', rowFilter: null, dateField: 'biz_date', status: 'manual_confirmed' }] });
  const md = renderCompanyDataContextMarkdown(makePack({ datasets: [withCogs, noCogs] }));
  expect(md).toContain('可信口径');
  expect(md).toContain("cogs = SUM(tax_sale_amount) WHERE order_type = '供货'");
  expect(md).toContain('revenue = SUM(买家实付金额)');
});
```

- [ ] **Step 2: 运行确认失败**

Run: `npm test -- companyDataContextRenderer`
Expected: FAIL

- [ ] **Step 3: renderer 内实现口径段**

在 `renderDataset(dataset)` 生成字段列表后追加：
```typescript
  if (dataset.metrics && dataset.metrics.length > 0) {
    lines.push('- 可信口径:');
    for (const m of dataset.metrics) {
      const filter = m.rowFilter ? ` WHERE ${m.rowFilter}` : '';
      const expr = m.agg === 'COUNT' ? 'COUNT(*)' : `${m.agg}(${m.field})`;
      lines.push(`  - ${m.metricCode} = ${expr}${filter}（按 ${m.dateField} 归属，${m.status}）`);
    }
  } else {
    lines.push('- 可信口径: 无（该数据集未绑定任何指标口径，禁止据字段名猜测金额/成本）');
  }
```

- [ ] **Step 4: 运行确认通过**

Run: `npm test -- companyDataContextRenderer`
Expected: PASS

- [ ] **Step 5: planner 追加 metric_cost_anchor（TDD）**

`types.ts` 的 `RequiredTrustCheck` 追加 `| 'metric_cost_anchor'`。
在 `tests/answerTrustAnchorPlanner.test.ts` 追加：成本类 riskPlan（`requiredChecks` 含 `'metric_cost_anchor'`）+ 目标数据集有 cogs 绑定 → `planTrustAnchors` 产出一个 check 为 `metric_cost_anchor` 的 anchor，其 `sql` 含 `SUM`。实现：在 `planTrustAnchors` 内，当 `requiredChecks.includes('metric_cost_anchor')` 且能从 pack 找到含 `cogs` 绑定、且匹配 `shopFilter` 的数据集时，用 `buildMetricAnchorSql` 生成一个 `AnchorQueryPlan`（`id/check='metric_cost_anchor'`，`amountField='amount'`）。

- [ ] **Step 6: 运行确认通过 + 类型检查**

Run: `npx tsc --noEmit && npm test -- answerTrustAnchorPlanner companyDataContextRenderer`
Expected: PASS

- [ ] **Step 7: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src
git commit -m "feat(enterprise-ai): pack 渲染可信口径, planner 接入指标成本 anchor"
```

---

### Task 14: 发布侧 metrics 校验（finance-mcp Python）

**Files:**
- Modify: `finance-mcp/tools/data_sources.py`（`_persist_dataset_semantic_profile` 或其校验前置处，新增 `_validate_semantic_metrics`）
- Test: `finance-mcp/tests/test_dataset_semantic_metrics_validation.py`

**Interfaces:**
- Produces: `_validate_semantic_metrics(metrics: list, columns: list[str]) -> tuple[list, list[str]]` 返回 `(合法绑定, 拒绝原因列表)`；非法绑定不落库，原因回传给发布调用方。校验规则与 TS 侧 `validateBinding` 一致（canonical 词表、列存在、rowFilter DSL）。

- [ ] **Step 1: 写失败测试**

```python
# finance-mcp/tests/test_dataset_semantic_metrics_validation.py
from tools.data_sources import _validate_semantic_metrics

CANON = {"revenue", "cogs", "refund", "fee", "settlement_amount", "order_count"}
COLS = ["tax_sale_amount", "order_type", "biz_date"]

def test_accepts_valid_binding():
    ok, rejected = _validate_semantic_metrics(
        [{"metric_code": "cogs", "field": "tax_sale_amount", "agg": "SUM",
          "row_filter": "order_type = '供货'", "date_field": "biz_date", "status": "manual_confirmed"}],
        COLS,
    )
    assert len(ok) == 1 and rejected == []

def test_rejects_non_canonical():
    ok, rejected = _validate_semantic_metrics(
        [{"metric_code": "gross_profit", "field": "tax_sale_amount", "agg": "SUM", "date_field": "biz_date"}], COLS)
    assert ok == [] and any("canonical" in r for r in rejected)

def test_rejects_unknown_column_in_filter():
    ok, rejected = _validate_semantic_metrics(
        [{"metric_code": "cogs", "field": "tax_sale_amount", "agg": "SUM",
          "row_filter": "ghost = '1'", "date_field": "biz_date"}], COLS)
    assert ok == [] and rejected

def test_rejects_illegal_filter_syntax():
    ok, rejected = _validate_semantic_metrics(
        [{"metric_code": "cogs", "field": "tax_sale_amount", "agg": "SUM",
          "row_filter": "1=1; DROP TABLE x", "date_field": "biz_date"}], COLS)
    assert ok == [] and rejected
```

- [ ] **Step 2: 运行确认失败**

Run: `cd finance-mcp && python -m pytest tests/test_dataset_semantic_metrics_validation.py -q`
Expected: FAIL（函数不存在）

- [ ] **Step 3: 实现 `_validate_semantic_metrics`（data_sources.py）**

```python
import re

_CANONICAL_METRICS = {"revenue", "cogs", "refund", "fee", "settlement_amount", "order_count"}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_EQ = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*'([^']*)'$")
_IN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s+IN\s*\(([^)]*)\)$", re.IGNORECASE)


def _parse_row_filter(expr):
    """受限 DSL：col='值' | col IN ('a','b')，AND 连接。非法返回 None，空返回 []。"""
    if expr is None or str(expr).strip() == "":
        return []
    conds = []
    for raw in re.split(r"\s+AND\s+", str(expr), flags=re.IGNORECASE):
        seg = raw.strip()
        m = _EQ.match(seg)
        if m:
            conds.append((m.group(1), [m.group(2)]))
            continue
        m = _IN.match(seg)
        if m:
            vals = [v.strip() for v in m.group(2).split(",")]
            if all(re.match(r"^'[^']*'$", v) for v in vals):
                conds.append((m.group(1), [v[1:-1] for v in vals]))
                continue
        return None
    return conds


def _validate_semantic_metrics(metrics, columns):
    """返回 (合法绑定列表, 拒绝原因列表)。规则与 TS validateBinding 对齐。"""
    ok, rejected = [], []
    cols = set(columns or [])
    for b in metrics or []:
        if not isinstance(b, dict):
            rejected.append("binding 非对象")
            continue
        code = str(b.get("metric_code", ""))
        field = str(b.get("field", ""))
        agg = str(b.get("agg", "SUM")).upper()
        date_field = str(b.get("date_field", ""))
        row_filter = b.get("row_filter")
        if code not in _CANONICAL_METRICS:
            rejected.append(f"metric_code 不在 canonical 词表: {code}")
            continue
        if agg not in ("SUM", "COUNT", "COUNT_DISTINCT"):
            rejected.append(f"不支持的 agg: {agg}")
            continue
        if agg != "COUNT" and field not in cols:
            rejected.append(f"field 不存在: {field}")
            continue
        # date_field 必填：指标一律按日期窗口聚合。
        if not date_field or date_field not in cols:
            rejected.append(f"date_field 缺失或不存在: {date_field}")
            continue
        parsed = _parse_row_filter(row_filter)
        if parsed is None:
            rejected.append(f"row_filter 非法: {row_filter}")
            continue
        if any(col not in cols for col, _ in parsed):
            rejected.append(f"row_filter 引用列不存在: {row_filter}")
            continue
        ok.append(b)
    return ok, rejected
```
并在 `_persist_dataset_semantic_profile` 落库前，对 `semantic_profile.get("metrics")` 调用该函数，只写回 `ok` 部分，`rejected` 记日志/回传。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_dataset_semantic_metrics_validation.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add finance-mcp/tools/data_sources.py finance-mcp/tests/test_dataset_semantic_metrics_validation.py
git commit -m "feat(finance-mcp): 发布侧校验 semantic_profile.metrics 绑定"
```

---

### Task 15: 福游指标绑定种子脚本

**Files:**
- Create: `finance-mcp/scripts/seed_fuyou_metric_bindings.py`
- Test: `finance-mcp/tests/test_seed_fuyou_metric_bindings.py`（校验脚本产出的绑定能通过 `_validate_semantic_metrics`）

**Interfaces:**
- Consumes: `_validate_semantic_metrics`（Task 14）。
- Produces: `build_fuyou_bindings() -> dict[str, list[dict]]`（dataset 匹配规则 → metrics 列表）；`main()` 连库、按数据集名/平台匹配、调用 `data_source_update_dataset_semantic_profile` 落库并标 `manual_confirmed`。

- [ ] **Step 1: 写失败测试**

```python
# finance-mcp/tests/test_seed_fuyou_metric_bindings.py
from scripts.seed_fuyou_metric_bindings import build_fuyou_bindings
from tools.data_sources import _validate_semantic_metrics

def test_all_seed_bindings_are_valid_shape():
    bindings = build_fuyou_bindings()
    # 中台交易明细的 cogs 走供货行
    trade = bindings["ods_yxst_trd_order_di_o"]
    cogs = [m for m in trade if m["metric_code"] == "cogs"][0]
    assert cogs["field"] == "tax_sale_amount"
    assert cogs["row_filter"] == "order_type = '供货'"
    # 用对应列集合校验应全部合法
    ok, rejected = _validate_semantic_metrics(trade, ["tax_sale_amount", "tax_cost_amount", "order_type", "customer_order_no", "biz_date"])
    assert rejected == []
    # 淘宝订单 revenue = 买家实付金额
    tb = bindings["taobao_sold_orders"]
    rev = [m for m in tb if m["metric_code"] == "revenue"][0]
    assert rev["field"] == "买家实付金额"
```

- [ ] **Step 2: 运行确认失败**

Run: `cd finance-mcp && python -m pytest tests/test_seed_fuyou_metric_bindings.py -q`
Expected: FAIL

- [ ] **Step 3: 实现 build_fuyou_bindings + main**

```python
# finance-mcp/scripts/seed_fuyou_metric_bindings.py
"""福游一次性指标绑定种子。仅写 metric 绑定, 标 manual_confirmed。
用法: python -m scripts.seed_fuyou_metric_bindings --commit
默认 dry-run, 打印将写入的绑定; --commit 才落库。"""

def build_fuyou_bindings():
    return {
        # 中台交易明细: 店铺 COGS = 供货行的供货价(tax_sale_amount), 不是 tax_cost_amount。
        "ods_yxst_trd_order_di_o": [
            {"metric_code": "cogs", "field": "tax_sale_amount", "agg": "SUM",
             "row_filter": "order_type = '供货'", "date_field": "biz_date", "status": "manual_confirmed"},
        ],
        # 淘宝店铺订单: 收入 = 买家实付金额, 订单数 = COUNT。
        "taobao_sold_orders": [
            {"metric_code": "revenue", "field": "买家实付金额", "agg": "SUM",
             "row_filter": None, "date_field": "biz_date", "status": "manual_confirmed"},
            {"metric_code": "order_count", "field": "", "agg": "COUNT",
             "row_filter": None, "date_field": "biz_date", "status": "manual_confirmed"},
        ],
        # 拼多多订单: 收入 = 用户实付金额(元)。
        "pdd_orders": [
            {"metric_code": "revenue", "field": "用户实付金额(元)", "agg": "SUM",
             "row_filter": None, "date_field": "biz_date", "status": "manual_confirmed"},
            {"metric_code": "order_count", "field": "", "agg": "COUNT",
             "row_filter": None, "date_field": "biz_date", "status": "manual_confirmed"},
        ],
        # 京东订单: 收入 = 实付金额。
        "jd_orders": [
            {"metric_code": "revenue", "field": "实付金额", "agg": "SUM",
             "row_filter": None, "date_field": "biz_date", "status": "manual_confirmed"},
            {"metric_code": "order_count", "field": "", "agg": "COUNT",
             "row_filter": None, "date_field": "biz_date", "status": "manual_confirmed"},
        ],
    }


def _match_binding_key(dataset_name: str, columns: list[str]) -> str | None:
    """按数据集名/字段特征匹配到 build_fuyou_bindings 的 key。"""
    if "tax_sale_amount" in columns and "order_type" in columns:
        return "ods_yxst_trd_order_di_o"
    if "买家实付金额" in columns:
        return "taobao_sold_orders"
    if "用户实付金额(元)" in columns:
        return "pdd_orders"
    if "实付金额" in columns:
        return "jd_orders"
    return None


def main(commit: bool = False):
    # 连库遍历福游 company 的已发布数据集, 读 schema_summary.columns,
    # _match_binding_key 命中后, 用 build_fuyou_bindings 对应 metrics,
    # 经 _validate_semantic_metrics 过滤后调 data_source_update_dataset_semantic_profile 落库。
    # commit=False 时只打印。实现连库部分复用 tools/data_sources 现有 DB 访问封装。
    raise SystemExit(0)


if __name__ == "__main__":
    import sys
    main(commit="--commit" in sys.argv)
```
> 连库/落库细节在 Step 5 执行时依 `tools/data_sources` 现有 DB helper 补全；`build_fuyou_bindings` 与 `_match_binding_key` 已可独立测试。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest tests/test_seed_fuyou_metric_bindings.py -q`
Expected: PASS

- [ ] **Step 5: 生产 dry-run 核对（人工）**

Run（生产库）: `ssh aliyun-tally "docker exec tally-finance-mcp-1 python -m scripts.seed_fuyou_metric_bindings"`（无 --commit，dry-run 打印将写绑定），人工核对匹配数据集与列名无误后再 `--commit`。

- [ ] **Step 6: 提交**

```bash
git add finance-mcp/scripts/seed_fuyou_metric_bindings.py finance-mcp/tests/test_seed_fuyou_metric_bindings.py
git commit -m "feat(finance-mcp): 福游指标绑定种子脚本(dry-run 默认)"
```

---

### Task 16: 指标 anchor 接入 trust gate + 成本回归 + E2E

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/answerTrust/trustGate.ts`（消费 `metric_cost_anchor` 结果：有绑定重算比对，无绑定降级声明）
- Modify: `finance-agents/enterprise_ai_assistant/src/runtime/sessionStore.ts` 的 `classifyQuestionRisk`（成本类问题 requiredChecks 加 `metric_cost_anchor`）
- Test: `finance-agents/enterprise_ai_assistant/tests/costMetricIntegration.test.ts`（钉死供货/进货双行取错故障）

**Interfaces:**
- Consumes: Task 12/13 的 anchor 规划与结果。
- Produces: 成本类问题在有 cogs 绑定时，trust 报告含 metric anchor 校验；无绑定时 answerPolicy 输出「无可信成本口径」。

- [ ] **Step 1: 写集成失败测试（复刻成本错 30 倍）**

```typescript
// tests/costMetricIntegration.test.ts
import { describe, it, expect } from 'vitest';
import { buildMetricAnchorSql } from '../src/answerTrust/anchors/metricAnchor.js';

describe('成本口径集成（复刻供货/进货双行取错）', () => {
  it('cogs 绑定生成的 SQL 只聚合供货行 tax_sale_amount', () => {
    const { sql, params } = buildMetricAnchorSql({
      datasetId: 'trade',
      binding: { metricCode: 'cogs', field: 'tax_sale_amount', agg: 'SUM', rowFilter: "order_type = '供货'", dateField: 'biz_date', status: 'manual_confirmed' },
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
    });
    // 关键：取 tax_sale_amount 而非 tax_cost_amount，且限定供货行
    expect(sql).toContain("payload->>'tax_sale_amount'");
    expect(sql).not.toContain('tax_cost_amount');
    expect(params).toContain('供货');
  });
});
```

- [ ] **Step 2: 运行确认失败/通过**

Run: `npm test -- costMetricIntegration`
Expected: 依赖 Task 12 已实现则 PASS；作为回归钉死。

- [ ] **Step 3: trustGate 消费 metric_cost_anchor**

在 `AnswerTrustService.evaluate` 中，anchor 结果含 `metric_cost_anchor` 时：
- 若成功 → 作为单源口径校验纳入 `checks`（label「成本(口径绑定)」），状态 green/single_source；
- 若目标数据集无 cogs 绑定（planner 未产出该 anchor）且问题为成本类 → `answerPolicy` 走新增分支，追加「该数据集无可信成本口径，未做成本核算」声明（复用 append_note 通道，文案区分）。

- [ ] **Step 4: classifyQuestionRisk 标注成本类**

在 `classifyQuestionRisk`（sessionStore.ts 引入的 risk 分类）中，问题命中 `/成本|COGS|毛利|利润/` 时 `requiredChecks` 追加 `'metric_cost_anchor'`，`topic` 归 `'profit'`。

- [ ] **Step 5: 类型检查 + 全量测试**

Run: `npx tsc --noEmit && npm test`
Expected: 全绿

- [ ] **Step 6: 提交**

```bash
git add finance-agents/enterprise_ai_assistant/src finance-agents/enterprise_ai_assistant/tests/costMetricIntegration.test.ts
git commit -m "feat(enterprise-ai): 成本类问题接入指标口径 anchor 与无口径降级"
```

- [ ] **Step 7: 生产 E2E 验收（人工，两阶段全部上线后）**

在生产原题「昨天哪个店铺收入最高，成本多少」重问，对照数据库真值核验：
1. 店铺枚举 20/20 不漏；
2. 总收入 ≈¥1,943,441；
3. 博宽服务专营店成本 ≈¥1,468,093（成本率 97.8%），非 ¥49,521；
4. 明示抖音数据止于 07-03；
5. 首答耗时不高于现状。
全部满足则本计划完成。

---

## 自审记录（spec 覆盖核对）

- 完整性契约（漏）→ Task 1/3/4/5/6/7/8 ✅
- 指标口径化（错）→ Task 9/10/11/12/13/14/15/16 ✅
- 新鲜度守卫 → 作为 factsPreamble 副产品（staleDatasets），Task 3/4 ✅
- canonical 单一注册表 + Tier A/B 扩展性 + derived 接缝 → Task 9 ✅
- rowFilter 受限 DSL 防注入 → Task 10（TS）+ Task 14（Python）双侧一致 ✅
- 无绑定=无可信口径显式声明 → Task 13/16 ✅
- 两阶段可独立发布 → Phase 1 到 Task 8 checkpoint，Phase 2 到 Task 16 ✅
- 回归钉死两个真实故障 → Task 8（漏店铺）、Task 12/16（成本取错）✅
- E2E 用生产原题 + 数据库真值 → Task 16 Step 7 ✅

**对 brainstorm 的一处落地细化**：枚举守卫由「重答一次」改为「确定性更正块追加」（Task 7 设计说明）——因事实已答前注入，直接用 facts 真值追加更正比重跑 LLM 更快更准，且不破坏流式体验。其余与 spec 一致。
