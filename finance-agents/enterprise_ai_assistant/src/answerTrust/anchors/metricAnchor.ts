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
    where.push(`biz_date >= $${params.length}::date`);
    params.push(input.dateRange.endExclusive);
    where.push(`biz_date < $${params.length}::date`);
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
    agg = `SUM(NULLIF(regexp_replace(payload->>'${binding.field}', '[^0-9.-]', '', 'g'), '')::numeric)`;
  }

  const sql = `
    SELECT ${agg} AS amount, COUNT(*) AS row_count
    FROM enterprise_ai.dataset_collection_records
    WHERE ${where.join(' AND ')}
  `;
  return { sql, params };
}
