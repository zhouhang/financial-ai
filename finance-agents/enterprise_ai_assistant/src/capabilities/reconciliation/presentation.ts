import type { ReconDateRange } from './dataAgentClient.js';

export function formatReadinessFailure(input: {
  missingSides?: string[];
  missingDateRange?: ReconDateRange;
  reason?: string;
}): string {
  const missing = (input.missingSides || []).map(formatSideName);
  const parts = ['最终答案：本次对账暂不能执行。'];
  if (missing.length) {
    parts.push(`缺少数据侧：${missing.join('、')}。`);
  }
  if (input.missingDateRange) {
    parts.push(`缺少日期范围内的数据：${formatDateRange(input.missingDateRange)}。`);
  }
  if (input.reason?.trim()) {
    parts.push(`原因：${sanitizeReason(input.reason)}。`);
  }
  parts.push('下一步：请补齐上述数据或提供明确日期后再发起对账。');
  return parts.join('\n');
}

export function formatRunSummary(input: {
  schemeName: string;
  dateRange: ReconDateRange;
  dataCutoff?: string;
  diffAmount: string | number;
  anomalyCount: number;
  nextAction: string;
}): string {
  return [
    '最终答案：对账完成。',
    `方案名称：${input.schemeName}`,
    `日期范围：${formatDateRange(input.dateRange)}`,
    `数据截止：${input.dataCutoff?.trim() || '未提供'}`,
    `差异金额：${input.diffAmount}`,
    `异常笔数：${input.anomalyCount}`,
    `下一步：${input.nextAction}`,
  ].join('\n');
}

function formatSideName(side: string): string {
  const normalized = side.trim().toLowerCase();
  const names: Record<string, string> = {
    order: '订单',
    orders: '订单',
    bill: '账单',
    bills: '账单',
    ledger: '账面',
    payment: '收支',
    payments: '收支',
  };
  return names[normalized] || side.trim();
}

function sanitizeReason(reason: string): string {
  return reason
    .trim()
    .replace(/run_plan|run plan/gi, '执行配置')
    .replace(/queue/gi, '任务调度')
    .replace(/internal/gi, '系统处理')
    .replace(/暂无采集记录，请先采集数据/g, '暂无可用数据')
    .replace(/暂无采集记录/g, '暂无可用数据')
    .replace(/请先采集数据/g, '请先补齐数据')
    .replace(/数据采集/g, '数据准备')
    .replace(/自动采集/g, '数据准备')
    .replace(/采集数据/g, '补齐数据')
    .replace(/采集记录/g, '数据记录')
    .replace(/采集/g, '准备')
    .replace(/或等待数据准备成功后重试/g, '请补齐数据后重试');
}

function formatDateRange(dateRange: ReconDateRange): string {
  return `${dateRange.start} 至 ${addDays(dateRange.endExclusive, -1)}`;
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
