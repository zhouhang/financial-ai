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
