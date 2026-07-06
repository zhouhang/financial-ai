import { describe, it, expect } from 'vitest';
import { buildEnumerationFacts, renderEnumerationFactsMarkdown } from '../src/answerTrust/factsPreamble.js';

const fakeGateway = (rows: Record<string, unknown>[]) => ({
  runReadonlyQuery: async () => ({ rows, rowCount: rows.length }),
});

describe('buildEnumerationFacts', () => {
  it('聚合每个数据集的行数/最新业务日期/收入，并标出过期数据集', async () => {
    const facts = await buildEnumerationFacts({
      companyId: 'c1',
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
      queryGateway: fakeGateway([
        { dataset_id: 'd1', dataset_name: 'A店订单', row_count: '100', max_biz_date: '2026-07-04', revenue_sum: '1000' },
        { dataset_id: 'd2', dataset_name: 'B店订单', row_count: '5', max_biz_date: '2026-07-03', revenue_sum: '50' },
      ]),
      timeoutMs: 5000,
    });
    expect(facts?.totalDatasetCount).toBe(2);
    expect(facts?.datasets).toHaveLength(2);
    expect(facts?.staleDatasets.map((d) => d.datasetId)).toEqual(['d2']); // 07-03 < 请求窗口末日 07-04
  });

  it('查询抛错时返回 null，不影响主流程', async () => {
    const facts = await buildEnumerationFacts({
      companyId: 'c1',
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
      queryGateway: { runReadonlyQuery: async () => { throw new Error('timeout'); } },
      timeoutMs: 5000,
    });
    expect(facts).toBeNull();
  });
});

describe('renderEnumerationFactsMarkdown', () => {
  it('渲染完整清单并声明过期缺口', () => {
    const md = renderEnumerationFactsMarkdown({
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
      totalDatasetCount: 2,
      datasets: [
        { datasetId: 'd1', datasetName: 'A店订单', rowCount: 100, maxBizDate: '2026-07-04', revenueSum: 1000 },
        { datasetId: 'd2', datasetName: 'B店订单', rowCount: 5, maxBizDate: '2026-07-03', revenueSum: 50 },
      ],
      staleDatasets: [
        { datasetId: 'd2', datasetName: 'B店订单', rowCount: 5, maxBizDate: '2026-07-03', revenueSum: 50 },
      ],
    });
    expect(md).toContain('共 2 个数据集有数据');
    expect(md).toContain('A店订单');
    expect(md).toContain('B店订单');
    expect(md).toContain('数据止于 2026-07-03');
  });
});
