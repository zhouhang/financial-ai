import { describe, expect, it } from 'vitest';

import { extractAnalysisScope } from '../src/answerTrust/scopeExtractor.js';
import type { CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';

const pack: CompanyDataContextPack = {
  packType: 'company_data_context',
  companyId: 'company-1',
  generatedAt: '2026-07-03T00:00:00.000Z',
  sourceHash: 'hash-1',
  datasets: [
    {
      datasetId: 'orders',
      datasetCode: 'orders',
      datasetName: '订单明细',
      businessName: '订单明细',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'sold_orders',
      grain: 'order',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '',
      columns: [],
      keyFields: [],
      lowConfidenceFields: [],
      stats: {
        rowCount: 10,
        activeCount: 10,
        bizDateCount: 90,
        dateRange: ['2026-04-01', '2026-06-30'],
        dataCutoff: '2026-07-01',
      },
      usage: {
        usedByReconCount: 0,
        usedByProcCount: 0,
        usedByGenericCount: 0,
        usedByExecutionCount: 0,
      },
    },
    {
      datasetId: 'bills',
      datasetCode: 'bills',
      datasetName: '收支明细',
      businessName: '收支明细',
      businessDescription: '',
      businessDomain: 'ecommerce',
      businessObjectType: 'settlement_bill',
      grain: 'bill_line',
      publishStatus: 'published',
      healthStatus: 'healthy',
      searchText: '',
      columns: [],
      keyFields: [],
      lowConfidenceFields: [],
      stats: {
        rowCount: 10,
        activeCount: 10,
        bizDateCount: 30,
        dateRange: ['2026-06-01', '2026-06-30'],
        dataCutoff: '2026-07-01',
      },
      usage: {
        usedByReconCount: 0,
        usedByProcCount: 0,
        usedByGenericCount: 0,
        usedByExecutionCount: 0,
      },
    },
  ],
  availableAnalysis: ['收入分析'],
  dataGaps: [],
  queryExamples: [],
};

describe('extractAnalysisScope', () => {
  it('extracts explicit month as a closed-open date window', () => {
    const scope = extractAnalysisScope({
      question: '6月订单和收支明细差异多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    });

    expect(scope.dateRange).toEqual({ start: '2026-06-01', endExclusive: '2026-07-01' });
    expect(scope.scopeConfidence).toBe('explicit');
  });

  it('extracts 上月 and explicit day ranges as closed-open windows', () => {
    expect(extractAnalysisScope({
      question: '上个月收入多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).dateRange).toEqual({ start: '2026-06-01', endExclusive: '2026-07-01' });

    expect(extractAnalysisScope({
      question: '2026-06-01到2026-06-30收入多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).dateRange).toEqual({ start: '2026-06-01', endExclusive: '2026-07-01' });
  });

  it('extracts ecommerce shorthand month-day dates like 6-8 as one day windows', () => {
    expect(extractAnalysisScope({
      question: '把万游6-8的订单数据和账面数据进行核对',
      companyDataContext: pack,
      now: new Date('2026-07-07T12:00:00+08:00'),
    }).dateRange).toEqual({ start: '2026-06-08', endExclusive: '2026-06-09' });
  });

  it('leaves scope unbounded when no date is explicit; anchor planner will resolve selected dataset intersection', () => {
    const scope = extractAnalysisScope({
      question: '订单和收支明细差异多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    });

    expect(scope.dateRange).toBeNull();
    expect(scope.scopeConfidence).toBe('unbounded');
  });

  it('extracts an explicit shop name when the question contains one', () => {
    const scope = extractAnalysisScope({
      question: '博宽服务专营店6月收入多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    });

    expect(scope.shopFilter).toEqual({ shopName: '博宽服务专营店', confidence: 'explicit' });
  });

  it('uses order date basis only when explicitly requested', () => {
    expect(extractAnalysisScope({
      question: '按下单时间看6月收入',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).dateBasis).toBe('order');
  });

  it('resolves a bare month later than the current month to last year', () => {
    const scope = extractAnalysisScope({
      question: '12月收入多少',
      companyDataContext: pack,
      now: new Date('2026-01-05T12:00:00+08:00'),
    });

    expect(scope.dateRange).toEqual({ start: '2025-12-01', endExclusive: '2026-01-01' });
  });

  it('honors an explicit year in "YYYY年M月" instead of inferring from today', () => {
    // Bare "6月" would infer the current year (2026); the explicit year must win.
    expect(extractAnalysisScope({
      question: '核对2025年6月万游店铺的订单与收支明细差异',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).dateRange).toEqual({ start: '2025-06-01', endExclusive: '2025-07-01' });

    expect(extractAnalysisScope({
      question: '核对2026年6月万游的差异',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).dateRange).toEqual({ start: '2026-06-01', endExclusive: '2026-07-01' });
  });

  it('computes 本月 in Asia/Shanghai even when the process runs in UTC', () => {
    const scope = extractAnalysisScope({
      question: '本月收入多少',
      companyDataContext: pack,
      now: new Date('2026-06-30T16:30:00.000Z'),
    });

    expect(scope.dateRange).toEqual({ start: '2026-07-01', endExclusive: '2026-08-01' });
  });

  it('strips leading colloquial noise from shop names and ignores bare 店 suffix', () => {
    const scoped = extractAnalysisScope({
      question: '帮我看下博宽服务专营店6月收入',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    });
    expect(scoped.shopFilter).toEqual({ shopName: '博宽服务专营店', confidence: 'explicit' });

    expect(extractAnalysisScope({
      question: '看下博宽店收入',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).shopFilter).toBeNull();
  });

  it('does not include leading date text in shop filters', () => {
    expect(extractAnalysisScope({
      question: '6月博宽服务专营店收入多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).shopFilter).toEqual({ shopName: '博宽服务专营店', confidence: 'explicit' });

    expect(extractAnalysisScope({
      question: '2026-06-01到2026-06-30博宽服务专营店收入多少',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).shopFilter).toEqual({ shopName: '博宽服务专营店', confidence: 'explicit' });

    expect(extractAnalysisScope({
      question: '核对2026年6月创想服务专营店的店铺订单和收支明细差异',
      companyDataContext: pack,
      now: new Date('2026-07-03T12:00:00+08:00'),
    }).shopFilter).toEqual({ shopName: '创想服务专营店', confidence: 'explicit' });
  });
});
