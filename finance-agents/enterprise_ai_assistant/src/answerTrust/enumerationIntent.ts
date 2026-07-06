export interface EnumerationIntent {
  isEnumeration: boolean;
  kind: 'ranking' | 'aggregation' | 'none';
}

const RANKING_PATTERNS = [/哪(个|家|些)/, /最(高|多|大|低|少)/, /排名/, /排行/, /top\s*\d+/i, /前\s*\d+\s*(名|家)/];
const AGGREGATION_PATTERNS = [/各(个)?(店铺|店|渠道|平台)/, /所有(店铺|店|渠道)/, /一共/, /总(收入|成本|金额|销售|销量|额)/, /合计/, /汇总/];

export function classifyEnumerationIntent(question: string): EnumerationIntent {
  const text = question || '';
  if (RANKING_PATTERNS.some((re) => re.test(text))) {
    return { isEnumeration: true, kind: 'ranking' };
  }
  if (AGGREGATION_PATTERNS.some((re) => re.test(text))) {
    return { isEnumeration: true, kind: 'aggregation' };
  }
  return { isEnumeration: false, kind: 'none' };
}
