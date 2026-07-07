import { describe, expect, it } from 'vitest';

import { planTrustAnchors } from '../src/answerTrust/anchorPlanner.js';
import type { CompanyDataContextDataset, CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';
import type { AnswerRiskPlan } from '../src/answerTrust/types.js';
import { validateReadonlySql } from '../src/db/queryGateway.js';

function dataset(input: {
  datasetId: string;
  datasetCode: string;
  datasetName: string;
  businessName: string;
  businessObjectType: string;
  searchText: string;
  dateRange: [string, string];
  usedByReconCount?: number;
  amountMeaning?: 'revenue' | 'refund';
  dateMeaning?: 'date' | 'settlement_date';
  metrics?: CompanyDataContextDataset['metrics'];
}): CompanyDataContextDataset {
  return {
    datasetId: input.datasetId,
    datasetCode: input.datasetCode,
    datasetName: input.datasetName,
    businessName: input.businessName,
    businessDescription: '',
    businessDomain: 'finance',
    businessObjectType: input.businessObjectType,
    grain: 'row',
    publishStatus: 'published',
    healthStatus: 'healthy',
    searchText: input.searchText,
    columns: [
      {
        name: 'amount',
        displayName: '收入金额',
        dataType: 'text',
        semanticType: 'currency',
        businessRole: 'metric',
        businessMeanings: [input.amountMeaning ?? 'revenue'],
        confidence: 0.95,
        confirmedByUser: true,
      },
      {
        name: 'biz_day',
        displayName: input.dateMeaning === 'settlement_date' ? '结算日期' : '订单日期',
        dataType: 'date',
        semanticType: 'date',
        businessRole: 'dimension',
        businessMeanings: [input.dateMeaning ?? 'date'],
        confidence: 0.95,
        confirmedByUser: true,
      },
      {
        name: 'shop_name',
        displayName: '店铺名称',
        dataType: 'text',
        semanticType: 'shop',
        businessRole: 'dimension',
        businessMeanings: ['shop'],
        confidence: 0.95,
        confirmedByUser: true,
      },
      {
        name: 'order_status',
        displayName: '订单状态',
        dataType: 'text',
        semanticType: 'status',
        businessRole: 'dimension',
        businessMeanings: ['status'],
        confidence: 0.95,
        confirmedByUser: true,
      },
      {
        name: 'business_category',
        displayName: '业务大类',
        dataType: 'text',
        semanticType: 'category',
        businessRole: 'dimension',
        businessMeanings: ['business_category'],
        confidence: 0.95,
        confirmedByUser: true,
      },
      {
        name: 'bill_category',
        displayName: '账单大类',
        dataType: 'text',
        semanticType: 'category',
        businessRole: 'dimension',
        businessMeanings: ['bill_category'],
        confidence: 0.95,
        confirmedByUser: true,
      },
    ],
    keyFields: [],
    lowConfidenceFields: [],
    stats: {
      rowCount: 10,
      activeCount: 10,
      bizDateCount: 10,
      dateRange: input.dateRange,
      dataCutoff: input.dateRange[1],
    },
    usage: {
      usedByReconCount: input.usedByReconCount ?? 0,
      usedByProcCount: 0,
      usedByGenericCount: 0,
      usedByExecutionCount: 0,
    },
    metrics: input.metrics ?? [],
  };
}

const contextPack: CompanyDataContextPack = {
  packType: 'company_data_context',
  companyId: 'company-1',
  generatedAt: '2026-07-02T00:00:00.000Z',
  sourceHash: 'hash',
  datasets: [
    dataset({
      datasetId: 'order-dataset',
      datasetCode: 'orders',
      datasetName: '交易订单',
      businessName: '交易订单收入',
      businessObjectType: 'order',
      searchText: 'sold order 交易订单',
      dateRange: ['2026-05-20', '2026-06-30'],
      usedByReconCount: 3,
    }),
    dataset({
      datasetId: 'bill-dataset',
      datasetCode: 'bill',
      datasetName: '收支账单',
      businessName: '资金入账',
      businessObjectType: 'settlement_bill',
      searchText: 'bill settlement 账单 打款',
      dateRange: ['2026-06-01', '2026-07-05'],
      dateMeaning: 'settlement_date',
      usedByReconCount: 2,
    }),
    dataset({
      datasetId: 'cost-dataset',
      datasetCode: 'cost',
      datasetName: '费用成本',
      businessName: '费用成本',
      businessObjectType: 'cost',
      searchText: 'cost fee 成本',
      dateRange: ['2026-01-01', '2026-12-31'],
      usedByReconCount: 9,
    }),
  ],
  availableAnalysis: [],
  dataGaps: [],
  queryExamples: [],
};

function riskPlan(input: Partial<AnswerRiskPlan> = {}): AnswerRiskPlan {
  return {
    riskLevel: 'high',
    topic: 'revenue',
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
    reasons: [],
    ...input,
  };
}

describe('answer trust anchor planner', () => {
  it('plans order and bill revenue anchors with safe SQL and explicit scope params', async () => {
    const anchors = planTrustAnchors({
      companyDataContext: contextPack,
      riskPlan: riskPlan(),
      question: '6月订单和收支明细差异多少',
    });

    expect(anchors.map((anchor) => anchor.check)).toEqual([
      'order_revenue_anchor',
      'bill_revenue_anchor',
    ]);
    expect(anchors[0].sql).toContain('enterprise_ai.dataset_collection_records');
    expect(anchors[0].sql).toContain('enterprise_ai.browser_collection_records');
    // Date range is pushed into each UNION branch on the raw biz_date column
    // (before the per-row regex), with the cast matching each table's type, and
    // is no longer re-applied on the derived anchor_date after regex cleaning.
    expect(anchors[0].sql).toContain('biz_date >= $2::text');
    expect(anchors[0].sql).toContain('biz_date < $3::text');
    expect(anchors[0].sql).toContain('biz_date >= $2::date');
    expect(anchors[0].sql).toContain('biz_date < $3::date');
    expect(anchors[0].sql).not.toContain('anchor_date >= $2');
    expect(anchors[0].sql).not.toContain('anchor_date < $3');
    expect(anchors[0].params).toEqual(
      expect.arrayContaining(['order-dataset', '2026-06-01', '2026-07-01']),
    );
    expect(anchors[0].params).toEqual(expect.arrayContaining([true]));
    expect(anchors[0].sql).toContain("payload ->> '订单状态'");
    expect(anchors[1].params).toContain('bill-dataset');
    expect(anchors[1].params[6]).toBe(true);
    expect(anchors[1].sql).toContain("payload ->> '业务大类'");
    expect(anchors[1].sql).toContain("payload ->> '账单大类'");
    expect(anchors[1].sql).toContain('交易货款');
    expect(anchors[1].sql).toContain('货款收入');
    expect(anchors[0].dateBasis).toBe('settlement');
    expect(anchors[1].dateBasis).toBe('settlement');
    await expect(validateReadonlySql(anchors[0].sql)).resolves.toBeUndefined();
    await expect(validateReadonlySql(anchors[1].sql)).resolves.toBeUndefined();
  });

  it('adds shop filters with parameterized ILIKE predicates', () => {
    const anchors = planTrustAnchors({
      companyDataContext: contextPack,
      riskPlan: riskPlan({
        analysisScope: {
          dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
          dateBasis: 'settlement',
          scopeConfidence: 'explicit',
          shopFilter: { shopName: '博宽服务专营店', confidence: 'explicit' },
          notes: [],
        },
      }),
      question: '博宽服务专营店6月收入差异多少',
    });

    expect(anchors[0].params).toEqual(expect.arrayContaining([true, '博宽服务专营店']));
    expect(anchors[0].sql).toContain("payload ->> '店铺名称'");
    expect(anchors[0].sql).toContain('ILIKE');
  });

  it('prefers shop-specific datasets over generic order and bill datasets', () => {
    const shopPack: CompanyDataContextPack = {
      ...contextPack,
      datasets: [
        ...contextPack.datasets,
        dataset({
          datasetId: 'chuangxiang-order-dataset',
          datasetCode: 'chuangxiang-orders',
          datasetName: '创想服务专营店-店铺订单',
          businessName: '创想服务专营店店铺订单',
          businessObjectType: 'order',
          searchText: '创想服务专营店 店铺订单 sold order',
          dateRange: ['2026-06-01', '2026-06-08'],
          usedByReconCount: 0,
        }),
        dataset({
          datasetId: 'chuangxiang-bill-dataset',
          datasetCode: 'chuangxiang-bill',
          datasetName: '创想服务专营店-收支明细',
          businessName: '创想服务专营店收支明细',
          businessObjectType: 'settlement_bill',
          searchText: '创想服务专营店 收支明细 bill settlement',
          dateRange: ['2026-06-01', '2026-06-08'],
          dateMeaning: 'settlement_date',
          usedByReconCount: 0,
        }),
      ],
    };

    const anchors = planTrustAnchors({
      companyDataContext: shopPack,
      riskPlan: riskPlan({
        analysisScope: {
          dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
          dateBasis: 'settlement',
          scopeConfidence: 'explicit',
          shopFilter: { shopName: '创想服务专营店', confidence: 'explicit' },
          notes: [],
        },
      }),
      question: '创想服务专营店6月收入差异多少',
    });

    expect(anchors.map((anchor) => anchor.params[0])).toEqual([
      'chuangxiang-order-dataset',
      'chuangxiang-bill-dataset',
    ]);
    expect(anchors[0].params[3]).toBe(false);
    expect(anchors[1].params[3]).toBe(false);
  });

  it('marks explicit scopes partial when selected datasets do not cover the full requested window', () => {
    const shopPack: CompanyDataContextPack = {
      ...contextPack,
      datasets: [
        dataset({
          datasetId: 'partial-order-dataset',
          datasetCode: 'partial-orders',
          datasetName: '创想服务专营店-店铺订单',
          businessName: '创想服务专营店店铺订单',
          businessObjectType: 'order',
          searchText: '创想服务专营店 店铺订单 sold order',
          dateRange: ['2026-06-01', '2026-06-08'],
        }),
        dataset({
          datasetId: 'partial-bill-dataset',
          datasetCode: 'partial-bill',
          datasetName: '创想服务专营店-收支明细',
          businessName: '创想服务专营店收支明细',
          businessObjectType: 'settlement_bill',
          searchText: '创想服务专营店 收支明细 bill settlement',
          dateRange: ['2026-06-01', '2026-06-08'],
          dateMeaning: 'settlement_date',
        }),
      ],
    };

    const anchors = planTrustAnchors({
      companyDataContext: shopPack,
      riskPlan: riskPlan({
        analysisScope: {
          dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
          dateBasis: 'settlement',
          scopeConfidence: 'explicit',
          shopFilter: { shopName: '创想服务专营店', confidence: 'explicit' },
          notes: [],
        },
      }),
      question: '创想服务专营店6月收入差异多少',
    });

    expect(anchors).toHaveLength(2);
    expect(anchors[0].scope.dateRange).toEqual({ start: '2026-06-01', endExclusive: '2026-07-01' });
    expect(anchors[0].scope.scopeConfidence).toBe('partial');
    expect(anchors[0].scope.notes.at(-1)).toContain('已接入数据实际覆盖 2026-06-01 至 2026-06-08');
  });

  it('skips generic bill revenue anchors when income category filters cannot be identified', () => {
    const billWithoutCategories: CompanyDataContextDataset = {
      ...contextPack.datasets[1],
      columns: contextPack.datasets[1].columns.filter((column) =>
        !['业务大类', '账单大类'].includes(column.displayName),
      ),
    };

    const anchors = planTrustAnchors({
      companyDataContext: { ...contextPack, datasets: [contextPack.datasets[0], billWithoutCategories] },
      riskPlan: riskPlan(),
      question: '6月订单和收支明细差异多少',
    });

    expect(anchors.map((anchor) => anchor.check)).toEqual(['order_revenue_anchor']);
  });

  it('uses the selected anchor dataset date intersection when scope has no explicit date range', () => {
    const anchors = planTrustAnchors({
      companyDataContext: contextPack,
      riskPlan: riskPlan({
        analysisScope: {
          dateRange: null,
          dateBasis: 'settlement',
          scopeConfidence: 'unbounded',
          shopFilter: null,
          notes: [],
        },
      }),
      question: '订单和收支明细差异多少',
    });

    expect(anchors).toHaveLength(2);
    expect(anchors[0].scope).toMatchObject({
      dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
      scopeConfidence: 'intersection',
    });
    expect(anchors[0].params).toEqual(
      expect.arrayContaining(['order-dataset', '2026-06-01', '2026-07-01']),
    );
  });

  it('plans a metric_cost_anchor from a dataset with a cogs binding', () => {
    const costPack: CompanyDataContextPack = {
      ...contextPack,
      datasets: [
        ...contextPack.datasets,
        dataset({
          datasetId: 'trade-dataset',
          datasetCode: 'trade',
          datasetName: '交易明细',
          businessName: '交易明细',
          businessObjectType: 'trade',
          searchText: 'trade 交易明细',
          dateRange: ['2026-06-01', '2026-06-30'],
          metrics: [
            {
              metricCode: 'cogs',
              field: 'tax_sale_amount',
              agg: 'SUM',
              rowFilter: "order_type = '供货'",
              dateField: 'biz_date',
              status: 'manual_confirmed',
            },
          ],
        }),
      ],
    };

    const anchors = planTrustAnchors({
      companyDataContext: costPack,
      riskPlan: riskPlan({ requiredChecks: ['metric_cost_anchor'] }),
      question: '6月成本是多少',
    });

    expect(anchors).toHaveLength(1);
    expect(anchors[0].check).toBe('metric_cost_anchor');
    expect(anchors[0].id).toBe('metric_cost_anchor');
    expect(anchors[0].sql).toContain('SUM');
    expect(anchors[0].amountField).toBe('amount');
  });

  it('returns no metric_cost_anchor when no dataset has a cogs binding', () => {
    const anchors = planTrustAnchors({
      companyDataContext: contextPack,
      riskPlan: riskPlan({ requiredChecks: ['metric_cost_anchor'] }),
      question: '6月成本是多少',
    });

    expect(anchors).toEqual([]);
  });

  it('returns no anchors when company data context is unavailable', () => {
    expect(
      planTrustAnchors({
        companyDataContext: null,
        riskPlan: riskPlan(),
        question: '收入多少',
      }),
    ).toEqual([]);
  });
});
