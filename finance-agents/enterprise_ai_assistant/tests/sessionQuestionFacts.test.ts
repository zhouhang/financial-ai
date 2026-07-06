import { describe, it, expect, vi } from 'vitest';
import { buildEnumerationPreamble } from '../src/runtime/sessionStore.js';

describe('buildEnumerationPreamble', () => {
  it('排名类问题触发 gateway 枚举并返回 markdown', async () => {
    const runReadonlyQuery = vi.fn(async () => ({
      rows: [{ dataset_id: 'd1', dataset_name: 'A店订单', row_count: '100', max_biz_date: '2026-07-04', revenue_sum: null }],
      rowCount: 1,
    }));
    const md = await buildEnumerationPreamble({
      companyId: 'c1',
      question: '2026-07-04 哪个店铺收入最高',
      queryGateway: { runReadonlyQuery },
      timeoutMs: 5000,
    });
    expect(runReadonlyQuery).toHaveBeenCalledOnce();
    expect(md).toContain('共 1 个数据集有数据');
  });

  it('明细类问题不触发 gateway', async () => {
    const runReadonlyQuery = vi.fn();
    const md = await buildEnumerationPreamble({
      companyId: 'c1',
      question: '订单号 123 的付款时间',
      queryGateway: { runReadonlyQuery },
      timeoutMs: 5000,
    });
    expect(runReadonlyQuery).not.toHaveBeenCalled();
    expect(md).toBeNull();
  });
});
