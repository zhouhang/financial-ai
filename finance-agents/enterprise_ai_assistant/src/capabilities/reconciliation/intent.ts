import type { CapabilityMatch } from '../types.js';
import type { ReconDateRange } from './dataAgentClient.js';

export interface ReconciliationIntentMetadata extends Record<string, unknown> {
  dateRange?: ReconDateRange;
}

export type ReconciliationIntentMatch = CapabilityMatch<ReconciliationIntentMetadata> & {
  dateRange?: ReconDateRange;
};

export function classifyReconciliationIntent(input: {
  question: string;
  now: Date;
}): ReconciliationIntentMatch {
  const question = input.question.trim();
  const normalized = question.replace(/\s+/g, '');
  if (!normalized || isInformationalQuestion(normalized)) {
    return { matched: false, confidence: 0, reason: 'not_execution_style' };
  }

  const hasReconAction = /(对账|核对|勾稽|比对|匹配|对一下)/.test(normalized);
  if (!hasReconAction) {
    return { matched: false, confidence: 0, reason: 'missing_reconciliation_action' };
  }

  const hasOrderSide = /(订单|交易|销售|流水)/.test(normalized);
  const hasBillSide = /(账单|账面|收支|结算|回款|财务|资金)/.test(normalized);
  const hasExecutionCue = hasStrongExecutionCue(normalized);
  const dateRange = extractReconciliationDateRange({ question: normalized, now: input.now });

  let confidence = 0.45;
  if (hasOrderSide && hasBillSide) confidence += 0.25;
  if (hasExecutionCue) confidence += 0.1;
  if (dateRange) confidence += 0.15;
  if (/(店铺|平台|渠道|拼多多|抖音|淘宝|天猫|京东|万游|博宽)/.test(normalized)) {
    confidence += 0.1;
  }

  const matched = hasExecutionCue && confidence >= 0.7 && (hasOrderSide || hasBillSide);
  return {
    matched,
    confidence: Number(Math.min(confidence, 0.95).toFixed(2)),
    reason: matched ? 'execution_reconciliation' : 'low_confidence',
    dateRange,
    metadata: dateRange ? { dateRange } : {},
  };
}

export function extractReconciliationDateRange(input: {
  question: string;
  now: Date;
}): ReconDateRange | undefined {
  const question = input.question;
  const year = input.now.getFullYear();

  const explicitIsoRange =
    /(?<!\d)(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s*(?:到|至|~|—)\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d)/
      .exec(question);
  if (explicitIsoRange) {
    const start = makeDate(
      Number(explicitIsoRange[1]),
      Number(explicitIsoRange[2]),
      Number(explicitIsoRange[3]),
    );
    const end = makeDate(
      Number(explicitIsoRange[4]),
      Number(explicitIsoRange[5]),
      Number(explicitIsoRange[6]),
    );
    return inclusiveRange(start, end);
  }

  const fullRange =
    /(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]?\s*(?:到|至|~|—|-)\s*(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]?/
      .exec(question);
  if (fullRange) {
    const startYear = numberOrDefault(fullRange[1], year);
    const start = makeDate(startYear, Number(fullRange[2]), Number(fullRange[3]));
    let endYear = numberOrDefault(fullRange[4], startYear);
    let end = makeDate(endYear, Number(fullRange[5]), Number(fullRange[6]));
    if (start && end && !fullRange[4] && end < start) {
      endYear += 1;
      end = makeDate(endYear, Number(fullRange[5]), Number(fullRange[6]));
    }
    return inclusiveRange(start, end);
  }

  const slashMonthDayRange =
    /(?<![\d/])(\d{1,2})\s*\/\s*(\d{1,2})\s*(?:到|至|~|—|-)\s*(\d{1,2})\s*\/\s*(\d{1,2})(?!\d)/
      .exec(question);
  if (slashMonthDayRange) {
    const start = makeDate(year, Number(slashMonthDayRange[1]), Number(slashMonthDayRange[2]));
    let endYear = year;
    let end = makeDate(endYear, Number(slashMonthDayRange[3]), Number(slashMonthDayRange[4]));
    if (start && end && end < start) {
      endYear += 1;
      end = makeDate(endYear, Number(slashMonthDayRange[3]), Number(slashMonthDayRange[4]));
    }
    return inclusiveRange(start, end);
  }

  const fullDate = /(\d{4})年(\d{1,2})月(\d{1,2})[日号]?/.exec(question);
  if (fullDate) {
    return singleDay(Number(fullDate[1]), Number(fullDate[2]), Number(fullDate[3]));
  }

  const isoDate = /(?<!\d)(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d)/.exec(question);
  if (isoDate) {
    return singleDay(Number(isoDate[1]), Number(isoDate[2]), Number(isoDate[3]));
  }

  const monthDay = /(?<!\d)(\d{1,2})\s*[-/]\s*(\d{1,2})(?!\d)/.exec(question);
  if (monthDay) {
    return singleDay(year, Number(monthDay[1]), Number(monthDay[2]));
  }

  const chineseMonthDay = /(?<!\d)(\d{1,2})月(\d{1,2})[日号]?/.exec(question);
  if (chineseMonthDay) {
    return singleDay(year, Number(chineseMonthDay[1]), Number(chineseMonthDay[2]));
  }

  const monthRange = /(?<!\d)(\d{1,2})月\s*(?:到|至|~|—|-)\s*(\d{1,2})月/.exec(question);
  if (monthRange) {
    const startMonth = Number(monthRange[1]);
    const endMonth = Number(monthRange[2]);
    const start = makeMonthStart(year, startMonth);
    const endExclusive = makeMonthStart(
      year + (endMonth < startMonth ? 1 : 0),
      endMonth + 1,
    );
    if (start && endExclusive) {
      return { start, endExclusive };
    }
  }

  const monthOnly = /(?<!\d)(\d{1,2})月(?!\d|[日号])/.exec(question);
  if (monthOnly) {
    const month = Number(monthOnly[1]);
    const start = makeMonthStart(year, month);
    const endExclusive = makeMonthStart(year, month + 1);
    if (start && endExclusive) {
      return { start, endExclusive };
    }
  }

  return undefined;
}

function isInformationalQuestion(normalized: string): boolean {
  const hasInfoPhrase =
    /(有什么|优缺点|怎么收费|收费|多少钱|多少|价格|能力|介绍|支持哪些|如何|怎么|为什么|是否|可以吗|有没有|结果|怎么样|\?|\？)/
      .test(normalized);
  if (/^请问/.test(normalized) && hasInfoPhrase) {
    return true;
  }
  const hasExecutionCue = hasStrongExecutionCue(normalized);
  return hasInfoPhrase && !hasExecutionCue;
}

function hasStrongExecutionCue(normalized: string): boolean {
  const withoutPolitePrefix = normalized.replace(
    /^(?:请帮我|请你|麻烦你|麻烦|请|帮我|给我|替我)/,
    '',
  );
  return /^(?:将|把|执行|跑|做|发起|开始|进行(?:核对|对账|比对|勾稽)|核对|对账|对一下)/
    .test(withoutPolitePrefix)
    || /(?:执行|跑|发起|开始|进行(?:核对|对账|比对|勾稽))/.test(normalized);
}

function inclusiveRange(
  start: string | undefined,
  endInclusive: string | undefined,
): ReconDateRange | undefined {
  if (!start || !endInclusive) {
    return undefined;
  }
  const endExclusive = addDays(endInclusive, 1);
  if (endExclusive <= start) {
    return undefined;
  }
  return { start, endExclusive };
}

function singleDay(year: number, month: number, day: number): ReconDateRange | undefined {
  const start = makeDate(year, month, day);
  if (!start) {
    return undefined;
  }
  return {
    start,
    endExclusive: addDays(start, 1),
  };
}

function makeDate(year: number, month: number, day: number): string | undefined {
  const date = new Date(Date.UTC(year, month - 1, day));
  if (
    date.getUTCFullYear() !== year
    || date.getUTCMonth() !== month - 1
    || date.getUTCDate() !== day
  ) {
    return undefined;
  }
  return formatDate(date);
}

function makeMonthStart(year: number, month: number): string | undefined {
  if (month < 1 || month > 13) {
    return undefined;
  }
  return formatDate(new Date(Date.UTC(year, month - 1, 1)));
}

function addDays(dateText: string, days: number): string {
  const date = new Date(`${dateText}T00:00:00.000Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return formatDate(date);
}

function formatDate(date: Date): string {
  const year = date.getUTCFullYear();
  const month = String(date.getUTCMonth() + 1).padStart(2, '0');
  const day = String(date.getUTCDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function numberOrDefault(value: string | undefined, fallback: number): number {
  return value ? Number(value) : fallback;
}
