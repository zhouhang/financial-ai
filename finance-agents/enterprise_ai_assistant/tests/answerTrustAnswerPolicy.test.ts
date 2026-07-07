import { describe, expect, it } from 'vitest';

import { applyAnswerPolicy, appendEnumerationCorrection } from '../src/answerTrust/answerPolicy.js';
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
    const text = applyAnswerPolicy(
      '本月收入 27.78 万元。',
      report('unavailable', 'verification_unavailable'),
    );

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

  it('does not endorse a full explicit window when only partial data is covered', () => {
    const partialReport = report('yellow', 'append_note');
    partialReport.checks[0].status = 'yellow';
    partialReport.anchors = [{
      id: 'order_revenue_anchor',
      check: 'order_revenue_anchor',
      label: '订单侧收入',
      status: 'completed',
      amount: 277786.89,
      rowCount: 10,
      dateBasis: 'settlement',
      scope: {
        dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
        dateBasis: 'settlement',
        scopeConfidence: 'partial',
        shopFilter: null,
        notes: ['已接入数据实际覆盖 2026-06-01 至 2026-06-08，记录不足。'],
      },
    }];

    const text = applyAnswerPolicy('本月收入 27.78 万元。', partialReport);

    expect(text).toContain('已接入数据实际覆盖 2026-06-01 至 2026-06-08');
    expect(text).toContain('不能背书完整期间');
    expect(text).not.toContain('不影响本期间判断');
  });
});

describe('applyAnswerPolicy 成本口径降级声明', () => {
  it('appends the missing-cost-caliber note when metric_cost_anchor was required but never planned', () => {
    const costReport = report('green', 'append_note');
    costReport.riskPlan = {
      ...costReport.riskPlan,
      topic: 'profit',
      requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor', 'cost_fee_coverage_anchor', 'metric_cost_anchor'],
    };
    // anchors 中没有任何 check === 'metric_cost_anchor'（无 cogs 绑定，planner 未产出该 anchor）
    costReport.anchors = [{
      id: 'order_revenue_anchor',
      check: 'order_revenue_anchor',
      label: '订单侧收入',
      status: 'completed',
      amount: 277786.89,
      rowCount: 10,
      dateBasis: 'settlement',
      scope: costReport.riskPlan.analysisScope,
    }];

    const text = applyAnswerPolicy('本月成本 27.78 万元。', costReport);

    expect(text).toContain('本月成本 27.78 万元。');
    expect(text).toContain('该数据范围内无可信成本口径，本次未做成本校验');
  });

  it('does not append the missing-cost-caliber note when metric_cost_anchor completed', () => {
    const costReport = report('single_source', 'single_source_note');
    costReport.riskPlan = {
      ...costReport.riskPlan,
      topic: 'profit',
      requiredChecks: ['metric_cost_anchor'],
    };
    costReport.checks = [];
    costReport.anchors = [{
      id: 'metric_cost_anchor',
      check: 'metric_cost_anchor',
      label: '成本(口径绑定)',
      status: 'completed',
      amount: 1468093,
      rowCount: 42,
      dateBasis: 'settlement',
      scope: costReport.riskPlan.analysisScope,
    }];

    const text = applyAnswerPolicy('本月成本 146.8 万元。', costReport);

    expect(text).not.toContain('该数据范围内无可信成本口径');
  });

  it('does not append the missing-cost-caliber note for non-cost questions', () => {
    const revenueReport = report('green', 'append_note');

    const text = applyAnswerPolicy('本月收入 27.78 万元。', revenueReport);

    expect(text).not.toContain('该数据范围内无可信成本口径');
  });
});

describe('appendEnumerationCorrection', () => {
  it('appendEnumerationCorrection 在顶部追加遗漏店铺更正块', () => {
    const out = appendEnumerationCorrection('原始排名……', [
      { datasetId: 'd2', datasetName: '博宽游戏拼多多订单', rowCount: 324, maxBizDate: '2026-07-04', revenueSum: null },
    ]);
    expect(out).toContain('数据完整性更正');
    expect(out).toContain('博宽游戏拼多多订单');
    expect(out).toContain('324');
    expect(out).toContain('原始排名……');
  });

  it('returns the answer unchanged when there are no missing datasets', () => {
    const out = appendEnumerationCorrection('原始排名……', []);
    expect(out).toBe('原始排名……');
  });
});
