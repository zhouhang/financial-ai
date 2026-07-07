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
