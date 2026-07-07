import { describe, expect, it } from 'vitest';

import { classifyQuestionRisk } from '../src/answerTrust/riskClassifier.js';
import type { CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';

const basePack: CompanyDataContextPack = {
  packType: 'company_data_context',
  companyId: 'company-1',
  generatedAt: '2026-07-03T00:00:00.000Z',
  sourceHash: 'hash-1',
  datasets: [],
  availableAnalysis: ['收入分析', '退款分析'],
  dataGaps: [],
  queryExamples: [],
};

describe('classifyQuestionRisk', () => {
  it('classifies detail lookup as low risk', () => {
    expect(classifyQuestionRisk({
      question: '退款最高的10个订单',
      companyDataContext: basePack,
    })).toMatchObject({
      riskLevel: 'low',
      topic: 'detail_lookup',
      requiredChecks: [],
    });
  });

  it('classifies amount aggregate as medium risk', () => {
    expect(classifyQuestionRisk({
      question: '本月收入多少',
      companyDataContext: basePack,
    })).toMatchObject({
      riskLevel: 'medium',
      topic: 'revenue',
      requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
    });
  });

  it('classifies reconciliation and profit questions as high risk', () => {
    expect(classifyQuestionRisk({
      question: '订单和收支明细差异多少',
      companyDataContext: basePack,
    }).riskLevel).toBe('high');
    expect(classifyQuestionRisk({
      question: '这个月利润为什么下降',
      companyDataContext: basePack,
    }).riskLevel).toBe('high');
  });

  it('keeps reconciliation and decision questions ahead of plain amount classification', () => {
    expect(classifyQuestionRisk({
      question: '本月收入和收支明细差异多少',
      companyDataContext: basePack,
    })).toMatchObject({
      riskLevel: 'high',
      topic: 'reconciliation',
    });

    expect(classifyQuestionRisk({
      question: '哪个店铺收入下降原因最大',
      companyDataContext: basePack,
    })).toMatchObject({
      riskLevel: 'high',
      topic: 'decision',
    });
  });

  it('uses refund anchors for refund reconciliation questions', () => {
    expect(classifyQuestionRisk({
      question: '核对6月退款和收支明细差异',
      companyDataContext: basePack,
    })).toMatchObject({
      riskLevel: 'high',
      topic: 'refund',
      requiredChecks: ['order_refund_anchor', 'bill_refund_anchor'],
    });
  });

  it('adds metric_cost_anchor for cost-topic questions without a blocking gap', () => {
    expect(classifyQuestionRisk({
      question: '这个店铺的成本是多少',
      companyDataContext: basePack,
    })).toMatchObject({
      riskLevel: 'high',
      topic: 'profit',
      requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor', 'cost_fee_coverage_anchor', 'metric_cost_anchor'],
    });
  });

  it('does not add metric_cost_anchor for non-cost questions', () => {
    const result = classifyQuestionRisk({
      question: '本月收入多少',
      companyDataContext: basePack,
    });
    expect(result.requiredChecks).not.toContain('metric_cost_anchor');
  });

  it('blocks complete profit when context says cost is missing', () => {
    const pack = {
      ...basePack,
      dataGaps: [{ type: 'missing_metric' as const, metric: '完整成本', message: '未发现成本字段' }],
    };

    expect(classifyQuestionRisk({
      question: '这个月净利润多少',
      companyDataContext: pack,
    })).toMatchObject({
      riskLevel: 'blocked',
      topic: 'profit',
    });
  });
});
