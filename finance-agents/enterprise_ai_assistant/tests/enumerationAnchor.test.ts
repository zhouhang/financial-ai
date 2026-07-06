import { describe, it, expect } from 'vitest';
import { findMissingDatasets } from '../src/answerTrust/anchors/enumerationAnchor.js';
import type { EnumerationFacts } from '../src/answerTrust/types.js';

const facts: EnumerationFacts = {
  dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
  totalDatasetCount: 3,
  staleDatasets: [],
  datasets: [
    { datasetId: 'd1', datasetName: '博宽服务专营店-店铺订单', rowCount: 13225, maxBizDate: '2026-07-04', revenueSum: null },
    { datasetId: 'd2', datasetName: '博宽游戏拼多多订单', rowCount: 324, maxBizDate: '2026-07-04', revenueSum: null },
    { datasetId: 'd3', datasetName: '博宽数卡充值拼多多订单', rowCount: 80, maxBizDate: '2026-07-04', revenueSum: null },
  ],
};

describe('findMissingDatasets', () => {
  it('答案漏掉的有数据数据集会被列出', () => {
    const answer = '收入排名：1. 博宽服务专营店 ... 2. 博宽网游 ...'; // 漏了游戏、数卡充值
    const missing = findMissingDatasets({ answer, facts });
    expect(missing.map((d) => d.datasetId).sort()).toEqual(['d2', 'd3']);
  });

  it('答案覆盖全部时返回空', () => {
    const answer = '博宽服务专营店 / 博宽游戏 / 博宽数卡充值 都统计在内';
    expect(findMissingDatasets({ answer, facts })).toHaveLength(0);
  });

  it('非店铺数据集(中台表/纯 ascii slug)不参与遗漏判定', () => {
    // 枚举 SQL 会带出中台交易明细表(如 public.ods_yxst_trd_order_di_o)等非店铺数据集，
    // 店铺排名类回答不会按其英文表名点名，不能因此误报「遗漏」。
    const factsWithBackend: EnumerationFacts = {
      ...facts,
      datasets: [
        ...facts.datasets,
        { datasetId: 'bk', datasetName: 'public.ods_yxst_trd_order_di_o', rowCount: 50534, maxBizDate: '2026-07-04', revenueSum: null },
      ],
    };
    const answer = '博宽服务专营店 / 博宽游戏 / 博宽数卡充值';
    expect(findMissingDatasets({ answer, facts: factsWithBackend }).map((d) => d.datasetId)).toEqual([]);
  });
});
