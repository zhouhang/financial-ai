import { describe, expect, it } from 'vitest';

import {
  formatReadinessFailure,
  formatRunSummary,
} from '../src/capabilities/reconciliation/presentation.js';

describe('reconciliation presentation helpers', () => {
  it('formats readiness failures without queue or collection wording', () => {
    const text = formatReadinessFailure({
      missingSides: ['orders', 'bills'],
      missingDateRange: {
        start: '2026-06-10',
        endExclusive: '2026-06-11',
      },
    });

    expect(text).toContain('订单');
    expect(text).toContain('账单');
    expect(text).toContain('2026-06-10 至 2026-06-10');
    expect(text).not.toContain('自动采集');
    expect(text).not.toContain('队列');
  });

  it('formats run summaries with final answer, scheme name, diff amount, and anomaly count', () => {
    const text = formatRunSummary({
      schemeName: '博宽拼多多订单-账单对账',
      dateRange: {
        start: '2026-06-10',
        endExclusive: '2026-06-11',
      },
      dataCutoff: '2026-06-11 09:30',
      diffAmount: '12.34',
      anomalyCount: 2,
      nextAction: '请复核差异明细',
    });

    expect(text).toContain('最终答案：');
    expect(text).toContain('博宽拼多多订单-账单对账');
    expect(text).toContain('日期范围：2026-06-10 至 2026-06-10');
    expect(text).toContain('差异金额：12.34');
    expect(text).toContain('异常笔数：2');
  });
});
