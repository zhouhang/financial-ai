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
