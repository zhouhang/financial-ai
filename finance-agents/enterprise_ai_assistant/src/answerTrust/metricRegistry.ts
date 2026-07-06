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
