import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { describe, expect, it } from 'vitest';

import { writeTrustArtifacts } from '../src/answerTrust/artifactWriter.js';
import { AnswerTrustService } from '../src/answerTrust/trustGate.js';
import { buildWorkspacePaths, ensureWorkspace } from '../src/sessions/workspace.js';
import type { AnswerRiskPlan } from '../src/answerTrust/types.js';
import type { CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';
import type { InternalQueryGateway } from '../src/internalServer.js';

class FakeGateway implements InternalQueryGateway {
  public calls: string[] = [];

  async runReadonlyQuery(input: { sql: string; params?: unknown[] }) {
    this.calls.push(input.sql);
    const datasetId = input.params?.[0];
    const amount = datasetId === 'bill-dataset' ? '277781.82' : '277786.89';
    return {
      columns: ['amount', 'row_count'],
      rows: [{ amount, row_count: '10' }],
      rowCount: 1,
      truncated: false,
    };
  }
}

const riskPlan: AnswerRiskPlan = {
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
  reasons: ['问题包含差异校验意图'],
};

const pack: CompanyDataContextPack = {
  packType: 'company_data_context',
  companyId: 'company-1',
  generatedAt: '2026-07-03T00:00:00.000Z',
  sourceHash: 'hash-1',
  availableAnalysis: ['收入分析'],
  dataGaps: [],
  queryExamples: [],
  datasets: [
    {
      datasetId: 'order-dataset',
      datasetCode: 'orders',
      datasetName: '订单明细',
      businessName: '店铺订单',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'sold_orders',
      grain: 'order',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '订单 收入',
      keyFields: [],
      lowConfidenceFields: [],
      stats: {
        rowCount: 10,
        activeCount: 10,
        bizDateCount: 1,
        dateRange: ['2026-06-01', '2026-06-30'],
        dataCutoff: '2026-07-01',
      },
      usage: {
        usedByReconCount: 0,
        usedByProcCount: 0,
        usedByGenericCount: 0,
        usedByExecutionCount: 0,
      },
      columns: [
        {
          name: '买家实付金额',
          dataType: 'decimal',
          displayName: '买家实付金额',
          semanticType: 'amount',
          businessRole: 'amount',
          businessMeanings: ['revenue'],
          confidence: 0.9,
          confirmedByUser: true,
        },
      ],
    },
    {
      datasetId: 'bill-dataset',
      datasetCode: 'bills',
      datasetName: '收支明细',
      businessName: '收支明细',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'settlement_bill',
      grain: 'bill_line',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '账单 收支 明细',
      keyFields: [],
      lowConfidenceFields: [],
      stats: {
        rowCount: 10,
        activeCount: 10,
        bizDateCount: 1,
        dateRange: ['2026-06-01', '2026-06-30'],
        dataCutoff: '2026-07-01',
      },
      usage: {
        usedByReconCount: 0,
        usedByProcCount: 0,
        usedByGenericCount: 0,
        usedByExecutionCount: 0,
      },
      columns: [
        {
          name: '订单实际金额（元）',
          dataType: 'decimal',
          displayName: '订单实际金额（元）',
          semanticType: 'amount',
          businessRole: 'amount',
          businessMeanings: ['revenue'],
          confidence: 0.9,
          confirmedByUser: true,
        },
        {
          name: '账期',
          dataType: 'date',
          displayName: '账期',
          semanticType: 'time',
          businessRole: 'time',
          businessMeanings: ['date', 'settlement_date'],
          confidence: 0.9,
          confirmedByUser: true,
        },
        {
          name: '业务大类',
          dataType: 'text',
          displayName: '业务大类',
          semanticType: 'category',
          businessRole: 'category',
          businessMeanings: ['business_category'],
          confidence: 0.9,
          confirmedByUser: true,
        },
        {
          name: '账单大类',
          dataType: 'text',
          displayName: '账单大类',
          semanticType: 'category',
          businessRole: 'category',
          businessMeanings: ['bill_category'],
          confidence: 0.9,
          confirmedByUser: true,
        },
      ],
    },
  ],
};

describe('AnswerTrustService', () => {
  it('runs planned anchors and returns a green trust report for tiny differences', async () => {
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '6月订单和收支明细差异多少',
      candidateAnswer: '订单收入 277,786.89 元',
      companyDataContext: pack,
      riskPlan,
    });

    expect(report.status).toBe('green');
    expect(report.verificationStatus).toBe('completed');
    expect(report.checks[0]).toMatchObject({
      leftAmount: 277786.89,
      rightAmount: 277781.82,
      status: 'green',
    });
  });

  it('writes trust_report.json and anchor result files', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-trust-artifacts-'));
    try {
      const workspace = buildWorkspacePaths({
        workRoot: root,
        companyId: 'company-1',
        sessionId: 'session-1',
      });
      await ensureWorkspace(workspace);
      const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });
      const report = await service.evaluate({
        companyId: 'company-1',
        question: '6月订单和收支明细差异多少',
        candidateAnswer: '订单收入 277,786.89 元',
        companyDataContext: pack,
        riskPlan,
      });

      await writeTrustArtifacts({ workspace, report });

      expect(JSON.parse(
        await readFile(join(workspace.workDir, 'trust_report.json'), 'utf-8'),
      ).status).toBe('green');
      expect(await readFile(
        join(workspace.workDir, 'anchor_order_revenue_anchor.json'),
        'utf-8',
      )).toContain('277786.89');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('reports single_source instead of green when only one anchor completes', async () => {
    const orderOnlyPack = { ...pack, datasets: [pack.datasets[0]] };
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '6月订单和收支明细差异多少',
      candidateAnswer: '订单收入 277,786.89 元',
      companyDataContext: orderOnlyPack,
      riskPlan,
    });

    expect(report.status).toBe('single_source');
    expect(report.verificationStatus).toBe('single_source');
    expect(report.answerPolicy).toBe('single_source_note');
    expect(report.checks).toEqual([]);
  });

  it('compares refund anchors instead of treating a completed refund pair as single source', async () => {
    const refundPlan: AnswerRiskPlan = {
      ...riskPlan,
      topic: 'refund',
      requiredChecks: ['order_refund_anchor', 'bill_refund_anchor'],
    };
    const refundPack: CompanyDataContextPack = {
      ...pack,
      datasets: pack.datasets.map((dataset) => ({
        ...dataset,
        columns: dataset.columns.map((column, index) => index === 0
          ? { ...column, businessMeanings: ['refund'] }
          : column),
      })),
    };
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '6月退款金额差异多少',
      candidateAnswer: '退款 277,786.89 元',
      companyDataContext: refundPack,
      riskPlan: refundPlan,
    });

    expect(report.status).toBe('green');
    expect(report.verificationStatus).toBe('completed');
    expect(report.checks[0]).toMatchObject({
      leftLabel: '订单侧退款',
      rightLabel: '收支明细退款',
      status: 'green',
    });
  });

  it('reports unavailable instead of green when both anchors match zero rows', async () => {
    const zeroRowGateway = {
      async runReadonlyQuery() {
        return {
          columns: ['amount', 'row_count'],
          rows: [{ amount: '0', row_count: '0' }],
          rowCount: 1,
          truncated: false,
        };
      },
    };
    const service = new AnswerTrustService({ queryGateway: zeroRowGateway, timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '不存在的店铺6月收入差异多少',
      candidateAnswer: '收入 0 元',
      companyDataContext: pack,
      riskPlan,
    });

    expect(report.status).toBe('unavailable');
    expect(report.answerPolicy).toBe('verification_unavailable');
  });

  it('downgrades green to yellow when the analysis scope is unbounded', async () => {
    const unboundedPlan: AnswerRiskPlan = {
      ...riskPlan,
      analysisScope: { ...riskPlan.analysisScope, dateRange: null, scopeConfidence: 'unbounded' },
    };
    const noDateRangePack: CompanyDataContextPack = {
      ...pack,
      datasets: pack.datasets.map((dataset) => ({
        ...dataset,
        stats: { ...dataset.stats, dateRange: ['', ''] },
      })),
    };
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '订单和收支明细差异多少',
      candidateAnswer: '订单收入 277,786.89 元',
      companyDataContext: noDateRangePack,
      riskPlan: unboundedPlan,
    });

    expect(report.status).toBe('yellow');
    expect(report.checks[0].likelyReason).toContain('全量累计口径');
  });

  it('reports single_source (not a crash or paired comparison) when only metric_cost_anchor completes', async () => {
    const costPlan: AnswerRiskPlan = {
      ...riskPlan,
      topic: 'profit',
      requiredChecks: ['metric_cost_anchor'],
    };
    const costPack: CompanyDataContextPack = {
      ...pack,
      datasets: [
        ...pack.datasets,
        {
          ...pack.datasets[0],
          datasetId: 'trade-dataset',
          datasetCode: 'trade',
          datasetName: '交易明细',
          businessName: '交易明细',
          businessObjectType: 'trade',
          searchText: 'trade 交易明细',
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
        },
      ],
    };
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '6月成本是多少',
      candidateAnswer: '成本 27.78 万元',
      companyDataContext: costPack,
      riskPlan: costPlan,
    });

    expect(report.status).toBe('single_source');
    expect(report.verificationStatus).toBe('single_source');
    expect(report.answerPolicy).toBe('single_source_note');
    expect(report.checks).toEqual([]);
    expect(report.anchors).toHaveLength(1);
    expect(report.anchors[0].check).toBe('metric_cost_anchor');
  });

  it('downgrades green to yellow when explicit month scope is only partially covered by selected datasets', async () => {
    const partialPack: CompanyDataContextPack = {
      ...pack,
      datasets: pack.datasets.map((dataset) => ({
        ...dataset,
        stats: { ...dataset.stats, dateRange: ['2026-06-01', '2026-06-08'] },
      })),
    };
    const service = new AnswerTrustService({ queryGateway: new FakeGateway(), timeoutMs: 1000 });

    const report = await service.evaluate({
      companyId: 'company-1',
      question: '创想服务专营店6月收入差异多少',
      candidateAnswer: '差异 5.07 元',
      companyDataContext: partialPack,
      riskPlan,
    });

    expect(report.status).toBe('yellow');
    expect(report.verificationStatus).toBe('completed');
    expect(report.checks[0].likelyReason).toContain('覆盖不足');
    expect(report.anchors[0].scope.scopeConfidence).toBe('partial');
    expect(report.anchors[0].scope.notes.at(-1)).toContain('已接入数据实际覆盖 2026-06-01 至 2026-06-08');
  });
});
