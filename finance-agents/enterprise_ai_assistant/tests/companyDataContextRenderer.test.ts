import { describe, expect, it } from 'vitest';

import { renderCompanyDataContextMarkdown } from '../src/context/companyDataContextRenderer.js';
import type { CompanyDataContextDataset, CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';

function pack(): CompanyDataContextPack {
  return {
    packType: 'company_data_context',
    companyId: 'company-1',
    generatedAt: '2026-07-03T04:00:00.000Z',
    sourceHash: 'hash-1',
    datasets: [
      {
        datasetId: 'dataset-1',
        datasetCode: 'orders',
        datasetName: '订单明细',
        businessName: '店铺订单',
        businessDescription: '已发布订单数据',
        businessDomain: 'ecommerce',
        businessObjectType: 'sold_orders',
        grain: 'order',
        publishStatus: 'published',
        healthStatus: 'healthy',
        searchText: '订单 收入 店铺',
        columns: [
          {
            name: '店铺名称',
            dataType: 'string',
            displayName: '店铺名称',
            semanticType: 'dimension',
            businessRole: 'name',
            businessMeanings: ['shop'],
            confidence: 0.95,
            confirmedByUser: true,
          },
          {
            name: '订单实际金额',
            dataType: 'decimal',
            displayName: '收入金额',
            semanticType: 'amount',
            businessRole: 'amount',
            businessMeanings: ['revenue'],
            confidence: 0.82,
            confirmedByUser: false,
          },
        ],
        keyFields: ['订单编号'],
        lowConfidenceFields: ['订单实际金额'],
        stats: {
          rowCount: 120,
          activeCount: 120,
          bizDateCount: 3,
          dateRange: ['2026-07-01', '2026-07-03'],
          dataCutoff: '2026-07-03T03:59:00.000Z',
        },
        usage: {
          usedByReconCount: 1,
          usedByProcCount: 0,
          usedByGenericCount: 0,
          usedByExecutionCount: 2,
        },
      },
    ],
    availableAnalysis: ['收入分析', '店铺维度分析'],
    dataGaps: [
      {
        type: 'missing_metric',
        metric: '完整成本',
        message: '未发现成本数据，不能回答完整净利润。',
      },
    ],
    coverageNotes: ['存在健康状态未检查的数据集。'],
    queryExamples: [
      {
        intent: '按店铺统计收入',
        guidance: '优先按店铺名称聚合收入金额字段。',
      },
    ],
  };
}

function makeDataset(
  datasetId: string,
  overrides: Partial<CompanyDataContextDataset> = {},
): CompanyDataContextDataset {
  return {
    ...pack().datasets[0],
    datasetId,
    datasetCode: datasetId,
    datasetName: datasetId,
    metrics: [],
    ...overrides,
  };
}

function makePack(overrides: Partial<CompanyDataContextPack> = {}): CompanyDataContextPack {
  return { ...pack(), ...overrides };
}

describe('renderCompanyDataContextMarkdown', () => {
  it('renders published datasets, field meanings, stats, gaps, notes, and examples', () => {
    const markdown = renderCompanyDataContextMarkdown(pack());

    expect(markdown).toContain('# Company Data Context');
    expect(markdown).toContain('订单明细');
    expect(markdown).toContain('业务含义: 店铺订单');
    expect(markdown).toContain('行数: 120');
    expect(markdown).toContain('日期范围: 2026-07-01 至 2026-07-03');
    expect(markdown).toContain('店铺名称 -> 店铺名称');
    expect(markdown).toContain('role=name; meaning=shop');
    expect(markdown).toContain('订单实际金额 -> 收入金额');
    expect(markdown).toContain('role=amount; meaning=revenue');
    expect(markdown).toContain('低置信字段: 订单实际金额');
    expect(markdown).toContain('未发现成本数据');
    expect(markdown).toContain('健康状态未检查');
    expect(markdown).toContain('按店铺统计收入');
  });

  it('does not render internal schema names, secrets, or empty sections', () => {
    const markdown = renderCompanyDataContextMarkdown({
      ...pack(),
      datasets: [],
      dataGaps: [],
      coverageNotes: [],
      queryExamples: [],
      availableAnalysis: [],
    });

    expect(markdown).toContain('当前没有已发布数据集');
    expect(markdown).not.toContain('enterprise_ai.');
    expect(markdown).not.toContain('DATABASE_URL');
    expect(markdown).not.toContain('JWT_SECRET');
    expect(markdown).not.toContain('## 查询建议');
  });

  it('limits markdown to 20 datasets and 12 fields per dataset by default', () => {
    const base = pack().datasets[0];
    const markdown = renderCompanyDataContextMarkdown({
      ...pack(),
      datasets: Array.from({ length: 25 }, (_, index) => ({
        ...base,
        datasetId: `dataset-${index}`,
        datasetName: `数据集${index}`,
        columns: Array.from({ length: 15 }, (__, columnIndex) => ({
          ...base.columns[0],
          name: `字段${columnIndex}`,
          displayName: `字段${columnIndex}`,
        })),
      })),
    });

    expect(markdown).toContain('数据集19');
    expect(markdown).not.toContain('数据集20');
    expect(markdown).toContain('字段11 -> 字段11');
    expect(markdown).not.toContain('字段12 -> 字段12');
  });

  it('selects important later fields instead of blindly rendering the first 12 columns', () => {
    const base = pack().datasets[0];
    const fillerColumns = Array.from({ length: 12 }, (_, index) => ({
      name: `普通字段${index}`,
      dataType: 'string',
      displayName: `普通字段${index}`,
      semanticType: 'unknown',
      businessRole: 'unknown',
      businessMeanings: [],
      confidence: 0.1,
      confirmedByUser: false,
    }));

    const markdown = renderCompanyDataContextMarkdown({
      ...pack(),
      datasets: [
        {
          ...base,
          keyFields: ['订单编号'],
          lowConfidenceFields: ['平台手续费'],
          columns: [
            ...fillerColumns,
            {
              name: '订单编号',
              dataType: 'string',
              displayName: '订单编号',
              semanticType: 'identifier',
              businessRole: 'identifier',
              businessMeanings: ['order_id'],
              confidence: 0.91,
              confirmedByUser: true,
            },
            {
              name: '付款日期',
              dataType: 'date',
              displayName: '付款日期',
              semanticType: 'date',
              businessRole: 'time',
              businessMeanings: ['date'],
              confidence: 0.88,
              confirmedByUser: true,
            },
            {
              name: '实收金额',
              dataType: 'decimal',
              displayName: '实收金额',
              semanticType: 'amount',
              businessRole: 'amount',
              businessMeanings: ['revenue'],
              confidence: 0.84,
              confirmedByUser: false,
            },
            {
              name: '店铺名称',
              dataType: 'string',
              displayName: '店铺名称',
              semanticType: 'dimension',
              businessRole: 'name',
              businessMeanings: ['shop'],
              confidence: 0.83,
              confirmedByUser: false,
            },
            {
              name: '平台手续费',
              dataType: 'decimal',
              displayName: '平台手续费',
              semanticType: 'amount',
              businessRole: 'amount',
              businessMeanings: ['fee'],
              confidence: 0.42,
              confirmedByUser: false,
            },
          ],
        },
      ],
    });

    expect(markdown).toContain('订单编号 -> 订单编号');
    expect(markdown).toContain('付款日期 -> 付款日期');
    expect(markdown).toContain('实收金额 -> 实收金额');
    expect(markdown).toContain('店铺名称 -> 店铺名称');
    expect(markdown).toContain('平台手续费 -> 平台手续费');
    expect(markdown).not.toContain('普通字段11 -> 普通字段11');
  });

  it('数据集超过展示上限时声明总数与穷举要求', () => {
    const base = pack().datasets[0];
    const datasets = Array.from({ length: 23 }, (_, i) => ({
      ...base,
      datasetId: `dataset-${i}`,
      datasetName: `数据集${i}`,
    }));
    const markdown = renderCompanyDataContextMarkdown({ ...pack(), datasets });

    expect(markdown).toContain('共 23 个已发布数据集');
    expect(markdown).toContain('仅展示');
    expect(markdown).toContain('穷举');
  });

  it('渲染数据集的可信口径与无口径声明', () => {
    const withCogs = makeDataset('trade', {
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
    });
    const noCogs = makeDataset('tb', {
      metrics: [
        {
          metricCode: 'revenue',
          field: '买家实付金额',
          agg: 'SUM',
          rowFilter: null,
          dateField: 'biz_date',
          status: 'manual_confirmed',
        },
      ],
    });
    const unbound = makeDataset('misc', { metrics: [] });
    const md = renderCompanyDataContextMarkdown(makePack({ datasets: [withCogs, noCogs, unbound] }));

    expect(md).toContain('可信口径');
    expect(md).toContain("cogs = SUM(tax_sale_amount) WHERE order_type = '供货'");
    expect(md).toContain('revenue = SUM(买家实付金额)');
    expect(md).toContain('无（该数据集未绑定任何指标口径，禁止据字段名猜测金额/成本）');
  });

  it('renders informational date semantics and status filter with source labels', () => {
    const dataset = makeDataset('pdd-orders', {
      datasetName: '搜卡数娱拼多多订单',
      metrics: [
        {
          metricCode: 'revenue',
          field: '用户实付金额(元)',
          agg: 'SUM',
          rowFilter: null,
          dateField: 'biz_date',
          status: 'platform_template',
        },
      ],
      dateSemantics: {
        boundaryField: '订单成交时间',
        settlementLag: 'T+14',
        note: '取数按订单成交时间归属；结算约 T+14',
      },
      statusFilter: { field: '订单状态', invalid: ['交易关闭'], valid: [], note: '' },
    });
    const markdown = renderCompanyDataContextMarkdown(makePack({ datasets: [dataset] }));

    expect(markdown).toContain('revenue = SUM(用户实付金额(元))');
    expect(markdown).toContain('平台默认口径'); // 不再裸露 platform_template
    expect(markdown).toContain('账期口径: 按 订单成交时间 归属');
    expect(markdown).toContain('结算约 T+14');
    expect(markdown).toContain('有效行提示: 订单状态 剔除 交易关闭');
    expect(markdown).not.toContain('platform_template');
  });

  it('renders status filter note fallback when invalid list is empty (douyin case)', () => {
    const dataset = makeDataset('douyin-orders', {
      datasetName: '抖音小店订单',
      metrics: [
        {
          metricCode: 'revenue',
          field: '商家收入',
          agg: 'SUM',
          rowFilter: null,
          dateField: 'biz_date',
          status: 'manual_confirmed',
        },
      ],
      statusFilter: {
        field: '订单状态',
        invalid: [],
        valid: [],
        note: '完结状态因商品类型而异（电子卡=已使用，实物=已完成），不能用统一状态值判断',
      },
    });
    const markdown = renderCompanyDataContextMarkdown(makePack({ datasets: [dataset] }));

    expect(markdown).toContain(
      '有效行提示: 订单状态：完结状态因商品类型而异（电子卡=已使用，实物=已完成），不能用统一状态值判断',
    );
  });

  it('renders date semantics note fallback when boundary field and settlement lag are absent', () => {
    const dataset = makeDataset('douyin-orders-2', {
      dateSemantics: {
        boundaryField: null,
        settlementLag: null,
        note: '账期口径因商品类型而异，暂未统一归属字段',
      },
    });
    const markdown = renderCompanyDataContextMarkdown(makePack({ datasets: [dataset] }));

    expect(markdown).toContain('账期口径: 账期口径因商品类型而异，暂未统一归属字段');
  });

  it('labels manual_updated metric source distinctly from manual_confirmed', () => {
    const dataset = makeDataset('tb-updated', {
      metrics: [
        {
          metricCode: 'revenue',
          field: '买家实付金额',
          agg: 'SUM',
          rowFilter: null,
          dateField: 'biz_date',
          status: 'manual_updated',
        },
      ],
    });
    const markdown = renderCompanyDataContextMarkdown(makePack({ datasets: [dataset] }));

    expect(markdown).toContain('已人工修改');
    expect(markdown).not.toContain('manual_updated');
  });
});
