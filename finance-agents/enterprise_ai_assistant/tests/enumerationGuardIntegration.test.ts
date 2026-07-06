import { describe, it, expect } from 'vitest';
import { buildEnumerationFacts } from '../src/answerTrust/factsPreamble.js';
import { findMissingDatasets } from '../src/answerTrust/anchors/enumerationAnchor.js';

describe('枚举守卫集成（复刻 2026-07-04 漏店铺故障）', () => {
  it('20 数据集、答案仅覆盖 18 个 → 检出 2 个遗漏', async () => {
    const rows = Array.from({ length: 20 }, (_, i) => ({
      dataset_id: `d${i}`,
      dataset_name: i === 5 ? '博宽游戏拼多多订单' : i === 6 ? '博宽数卡充值拼多多订单' : `店铺${i}订单`,
      row_count: String(100 + i),
      max_biz_date: '2026-07-04',
      revenue_sum: null,
    }));
    const facts = await buildEnumerationFacts({
      companyId: 'c1',
      dateRange: { start: '2026-07-04', endExclusive: '2026-07-05' },
      queryGateway: { runReadonlyQuery: async () => ({ rows, rowCount: rows.length }) },
      timeoutMs: 5000,
    });
    // 答案覆盖除「博宽游戏」「博宽数卡充值」外的 18 个
    const answer = facts!.datasets
      .filter((d) => !d.datasetName.startsWith('博宽游戏') && !d.datasetName.startsWith('博宽数卡充值'))
      .map((d) => d.datasetName)
      .join('、');
    const missing = findMissingDatasets({ answer, facts: facts! });
    expect(missing.map((d) => d.datasetName).sort()).toEqual(
      ['博宽数卡充值拼多多订单', '博宽游戏拼多多订单'].sort(),
    );
  });
});
