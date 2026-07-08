import type { CompanyDataContextPack } from '../context/companyDataContextTypes.js';
import type { AnalysisScope, DateBasis } from './types.js';

export function extractAnalysisScope(input: {
  question: string;
  companyDataContext: CompanyDataContextPack | null;
  now?: Date;
}): AnalysisScope {
  const now = input.now || new Date();
  const dateRange = extractExplicitDateRange(input.question, now);
  const scopeConfidence = dateRange ? 'explicit' : 'unbounded';
  const dateBasis = extractDateBasis(input.question);
  const shopName = extractShopName(input.question);
  const notes: string[] = [];

  if (!dateRange) {
    notes.push('未识别到明确时间范围；如需要自动交叉校验，锚点规划会在选中两侧数据集后尝试使用两侧日期交集。');
  }
  if (dateBasis === 'order') {
    notes.push('用户明确要求下单时间口径。');
  }

  return {
    dateRange,
    dateBasis,
    scopeConfidence,
    shopFilter: shopName ? { shopName, confidence: 'explicit' } : null,
    notes,
  };
}

const SHANGHAI_OFFSET_MS = 8 * 3600 * 1000;

function shanghaiParts(now: Date): { year: number; month: number } {
  const shifted = new Date(now.getTime() + SHANGHAI_OFFSET_MS);
  return { year: shifted.getUTCFullYear(), month: shifted.getUTCMonth() };
}

function extractExplicitDateRange(question: string, now: Date): AnalysisScope['dateRange'] {
  const today = shanghaiParts(now);

  // 相对日期优先处理（昨天、前天、今天、明天）
  const relativeMatch = question.match(/昨天|前天|今天|明天/);
  if (relativeMatch) {
    const shifted = new Date(now.getTime() + SHANGHAI_OFFSET_MS);
    const dayOffset: Record<string, number> = {
      '昨天': -1,
      '前天': -2,
      '今天': 0,
      '明天': 1,
    };
    const offset = dayOffset[relativeMatch[0]] ?? 0;
    const targetDate = new Date(shifted);
    targetDate.setUTCDate(targetDate.getUTCDate() + offset);
    const dateStr = formatDate(targetDate);
    return {
      start: dateStr,
      endExclusive: addDays(dateStr, 1),
    };
  }

  if (/本月|这个月/.test(question)) {
    return monthRange(today.year, today.month);
  }
  if (/上月|上个月/.test(question)) {
    return monthRange(today.year, today.month - 1);
  }
  // Explicit "YYYY年M月" must win over the bare "M月" branch below, which infers
  // the year from "today" and would silently misread e.g. 2025年6月 as this year.
  const yearMonthMatch = question.match(/(\d{4})\s*年\s*(\d{1,2})\s*月(?!\d)/);
  if (yearMonthMatch) {
    const year = Number(yearMonthMatch[1]);
    const monthNumber = Number(yearMonthMatch[2]);
    if (monthNumber >= 1 && monthNumber <= 12) {
      return monthRange(year, monthNumber - 1);
    }
  }
  const monthMatch = question.match(/(?<!\d)(\d{1,2})\s*月(?!\d)/);
  if (monthMatch) {
    const monthNumber = Number(monthMatch[1]);
    if (monthNumber >= 1 && monthNumber <= 12) {
      const year = monthNumber - 1 > today.month ? today.year - 1 : today.year;
      return monthRange(year, monthNumber - 1);
    }
  }
  const dayRange = question.match(/(\d{4}-\d{2}-\d{2})\s*(?:到|至|-)\s*(\d{4}-\d{2}-\d{2})/);
  if (dayRange) {
    return {
      start: dayRange[1],
      endExclusive: addDays(dayRange[2], 1),
    };
  }
  const shorthandMonthDayMatch = question.match(/(?<![\d-])(\d{1,2})\s*[-/]\s*(\d{1,2})(?!\s*月|\d)/);
  if (shorthandMonthDayMatch) {
    const monthNumber = Number(shorthandMonthDayMatch[1]);
    const dayNumber = Number(shorthandMonthDayMatch[2]);
    const year = monthNumber - 1 > today.month ? today.year - 1 : today.year;
    return monthDayRange(year, monthNumber, dayNumber);
  }
  return null;
}

function extractDateBasis(question: string): DateBasis {
  if (/下单时间|订单创建时间|创建时间|order\s*time/i.test(question)) {
    return 'order';
  }
  return 'settlement';
}

const SHOP_NAME_LEADING_NOISE = /^(?:请问|帮我|看下|看看|查下|查查|查一下|统计|核对|对比|一下|那个|我们|我家|的)+/;
const SHOP_NAME_LEADING_DATE_RANGE =
  /^\d{4}-\d{2}-\d{2}\s*(?:到|至|-)\s*\d{4}-\d{2}-\d{2}/;
const SHOP_NAME_LEADING_PERIOD = /^(?:本月|这个月|上月|上个月|(?:\d{4}\s*年\s*)?\d{1,2}\s*月)/;

function extractShopName(question: string): string {
  const match = question.match(/([\p{Script=Han}A-Za-z0-9（）()·_-]{2,40}(?:旗舰店|专营店|专卖店|官方店|小店))/u);
  if (!match) return '';
  return stripShopNamePrefix(match[1]);
}

function stripShopNamePrefix(value: string): string {
  let current = value.trim();
  while (current) {
    const next = current
      .replace(SHOP_NAME_LEADING_DATE_RANGE, '')
      .replace(SHOP_NAME_LEADING_PERIOD, '')
      .replace(SHOP_NAME_LEADING_NOISE, '')
      .trim();
    if (next === current) break;
    current = next;
  }
  return current;
}

function monthRange(year: number, zeroBasedMonth: number): AnalysisScope['dateRange'] {
  const start = new Date(Date.UTC(year, zeroBasedMonth, 1));
  const end = new Date(Date.UTC(year, zeroBasedMonth + 1, 1));
  return {
    start: formatDate(start),
    endExclusive: formatDate(end),
  };
}

function monthDayRange(year: number, monthNumber: number, dayNumber: number): AnalysisScope['dateRange'] {
  if (monthNumber < 1 || monthNumber > 12 || dayNumber < 1 || dayNumber > 31) {
    return null;
  }
  const start = new Date(Date.UTC(year, monthNumber - 1, dayNumber));
  if (
    start.getUTCFullYear() !== year ||
    start.getUTCMonth() !== monthNumber - 1 ||
    start.getUTCDate() !== dayNumber
  ) {
    return null;
  }
  const dateStr = formatDate(start);
  return {
    start: dateStr,
    endExclusive: addDays(dateStr, 1),
  };
}

function addDays(date: string, days: number): string {
  const value = new Date(`${date}T00:00:00.000Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return formatDate(value);
}

function formatDate(date: Date): string {
  return date.toISOString().slice(0, 10);
}
