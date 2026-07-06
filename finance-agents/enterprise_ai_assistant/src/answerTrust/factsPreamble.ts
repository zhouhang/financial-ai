import type { InternalQueryGateway } from '../internalServer.js';
import type { AnalysisDateRange, EnumerationDatasetFact, EnumerationFacts } from './types.js';

// 只跨已授权视图，按 dataset_id 聚合当窗口行数 / 最新业务日期 / 收入合计。
// 收入合计对没有 revenue 绑定的数据集为 NULL（Phase 1 尚无绑定，全部为 NULL，
// 仅用行数与日期即可支撑「有哪些数据集、各多少行、新鲜度」）。
const ENUMERATION_SQL = `
  WITH rows_union AS (
    SELECT dataset_id, dataset_name, biz_date
    FROM enterprise_ai.browser_collection_records
    WHERE record_status <> 'deleted'
      AND ($1::date IS NULL OR biz_date >= $1::date)
      AND ($2::date IS NULL OR biz_date < $2::date)
    UNION ALL
    SELECT dataset_id, dataset_code AS dataset_name, biz_date
    FROM enterprise_ai.dataset_collection_records
    WHERE record_status <> 'deleted'
      AND ($1::date IS NULL OR biz_date >= $1::date)
      AND ($2::date IS NULL OR biz_date < $2::date)
  )
  SELECT dataset_id,
         MAX(dataset_name) AS dataset_name,
         COUNT(*) AS row_count,
         MAX(biz_date)::text AS max_biz_date,
         NULL::numeric AS revenue_sum
  FROM rows_union
  GROUP BY dataset_id
  HAVING COUNT(*) > 0
  ORDER BY row_count DESC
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
      params: [start, endExclusive],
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
