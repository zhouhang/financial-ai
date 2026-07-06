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
