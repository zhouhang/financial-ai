import { describe, it, expect } from 'vitest';
import { classifyEnumerationIntent } from '../src/answerTrust/enumerationIntent.js';

describe('classifyEnumerationIntent', () => {
  it('识别排名类问题', () => {
    expect(classifyEnumerationIntent('昨天哪个店铺收入最高，成本多少')).toEqual({
      isEnumeration: true,
      kind: 'ranking',
    });
  });
  it('识别聚合类问题', () => {
    expect(classifyEnumerationIntent('上月各店铺一共卖了多少')).toEqual({
      isEnumeration: true,
      kind: 'aggregation',
    });
  });
  it('普通明细查询不触发', () => {
    expect(classifyEnumerationIntent('订单号 123 的付款时间')).toEqual({
      isEnumeration: false,
      kind: 'none',
    });
  });
});
