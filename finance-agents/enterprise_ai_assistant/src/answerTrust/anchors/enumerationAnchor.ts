import type { EnumerationDatasetFact, EnumerationFacts } from '../types.js';

// 数据集名多为「<店铺名>-店铺订单」「<店铺名>拼多多订单」等；取「订单/店铺订单/账单」
// 之前的核心店铺名做子串匹配，避免后缀噪声导致误判为遗漏。
function coreShopName(datasetName: string): string {
  return datasetName
    .replace(/[-—]?店铺订单$/, '')
    .replace(/(拼多多|淘宝|京东|抖音)?(订单|账单|收支明细)$/, '')
    .trim();
}

// 只有含中文的店铺名才参与遗漏判定：枚举 SQL 会带出中台交易明细等纯英文/slug 命名的
// 非店铺数据集，店铺排名类回答不会按其表名点名，纳入会造成假的「遗漏」更正。
const HAS_CJK = /[一-鿿]/;

export function findMissingDatasets(input: {
  answer: string;
  facts: EnumerationFacts;
}): EnumerationDatasetFact[] {
  const answer = input.answer || '';
  return input.facts.datasets.filter((d) => {
    if (d.rowCount <= 0) return false;
    const core = coreShopName(d.datasetName);
    if (!core || !HAS_CJK.test(core)) return false;
    return !answer.includes(core);
  });
}
