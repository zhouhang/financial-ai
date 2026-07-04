import type { EnterpriseAiStage } from './types';

export const ENTERPRISE_AI_STAGE_TEXT: Record<EnterpriseAiStage, string> = {
  understanding: '正在理解问题和时间范围',
  planning: '正在确定分析步骤',
  querying: '正在读取经营数据',
  coding: '正在准备计算',
  running: '正在执行计算并校验关键数字',
  summarizing: '正在整理结论、口径和数据缺口',
  done: '分析完成',
  error: '分析失败',
};

export const ENTERPRISE_AI_STAGE_LABELS: Record<EnterpriseAiStage, string> = {
  understanding: '理解问题',
  planning: '确定分析步骤',
  querying: '读取数据',
  coding: '准备计算',
  running: '执行计算',
  summarizing: '整理结论',
  done: '完成',
  error: '失败',
};

export function getEnterpriseAiStageText(stage: EnterpriseAiStage, fallback?: string): string {
  return fallback?.trim() || ENTERPRISE_AI_STAGE_TEXT[stage] || '正在分析';
}

export function formatEnterpriseAiNodeLabel(text: string): string {
  return text.trim().replace(/^正在/, '') || '分析';
}

export type EnterpriseAiDeltaKind = 'progress' | 'answer';

export interface EnterpriseAiDeltaClassification {
  kind: EnterpriseAiDeltaKind;
  text: string;
}

export function classifyEnterpriseAiDelta(text: string): EnterpriseAiDeltaClassification | null {
  const safeText = sanitizeEnterpriseAiText(text);
  if (!safeText) return null;

  const markerMatch = safeText.match(/^\s*(过程|进度|执行过程|分析过程|最终答案|最终结论|结论)\s*[：:]\s*([\s\S]*)$/);
  if (markerMatch) {
    const marker = markerMatch[1];
    const content = markerMatch[2].trim();
    if (!content) return null;
    return {
      kind: marker.includes('最终') || marker === '结论' ? 'answer' : 'progress',
      text: content,
    };
  }

  if (/^(好，|好的，|我先|我会|让我|接下来|下一步|现在|先|为了|我正在)/.test(safeText)) {
    return { kind: 'progress', text: safeText };
  }

  return { kind: 'answer', text: safeText };
}

export function sanitizeEnterpriseAiText(text: string): string {
  const sanitized = stripMarkdownEmphasis(
    stripInternalMarkdownTableColumns(text)
      .replace(/Claude/gi, '助手服务')
      .replace(/DeepSeek/gi, '助手服务')
      .replace(/\bSDK\b/gi, '服务')
      .replace(/\bSQL\b/gi, '数据查询')
      .replace(/\bBash\b/gi, '计算工具')
      .replace(/\bscript\b/gi, '计算步骤')
      .replace(/脚本/g, '计算步骤')
      .replace(/先读取执行环境。?/g, '先确认可用数据范围。')
      .replace(/读取执行环境/g, '确认可用数据范围')
      .replace(/^.*results\/[^\n\r]*$/gim, '')
      .replace(/\n{3,}/g, '\n\n'),
  );

  const internalDetailPatterns = [
    /enterprise_ai/i,
    /\bscripts?\//i,
    /tools\/query\.mjs/i,
    /\bcontext\.md\b/i,
    /\bquestion\.md\b/i,
    /\bschema\b/i,
    /\b[a-z]+_[a-z0-9_]+\b/i,
    /数据表/,
    /采集任务/,
    /环境文件/,
    /上下文文件/,
  ];

  return sanitized
    .split(/\r?\n/)
    .filter((line) => !internalDetailPatterns.some((pattern) => pattern.test(line)))
    .join('\n')
    .trim();
}

function stripInternalMarkdownTableColumns(content: string): string {
  const lines = content.split(/\r?\n/);
  const nextLines: string[] = [];
  let index = 0;

  while (index < lines.length) {
    if (isMarkdownTableStart(lines, index)) {
      const tableLines: string[] = [];
      while (index < lines.length && lines[index].trim().startsWith('|')) {
        tableLines.push(lines[index]);
        index += 1;
      }
      nextLines.push(...stripInternalColumnsFromTable(tableLines));
      continue;
    }

    nextLines.push(lines[index]);
    index += 1;
  }

  return nextLines.join('\n');
}

function isMarkdownTableStart(lines: string[], index: number): boolean {
  return Boolean(
    lines[index]?.trim().startsWith('|') &&
    lines[index + 1]?.trim().startsWith('|') &&
    /[-:|]/.test(lines[index + 1]),
  );
}

function stripInternalColumnsFromTable(tableLines: string[]): string[] {
  let rows = tableLines.map(splitMarkdownTableRow);
  if (rows.length >= 2 && isInternalMetadataPairRow(rows[0]) && isMarkdownSeparatorRow(rows[1])) {
    rows = rows.slice(2);
  }
  if (rows.length === 0) {
    return [];
  }

  const headers = rows[0] || [];
  const removeIndexes = headers
    .map((header, index) => ({ header: header.trim().toLowerCase(), index }))
    .filter(({ header }) =>
      ['视图', 'view', 'schema', '数据表', '表名', '内部表', '字段名', 'field'].includes(header)
    )
    .map(({ index }) => index);

  if (removeIndexes.length === 0) {
    return rows.map(formatMarkdownTableRow);
  }

  const removeSet = new Set(removeIndexes);
  return rows.map((row) => {
    const cells = row.filter((_, cellIndex) => !removeSet.has(cellIndex));
    return formatMarkdownTableRow(cells);
  });
}

function splitMarkdownTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim());
}

function isMarkdownSeparatorRow(row: string[] | undefined): boolean {
  return Boolean(row?.length && row.every((cell) => /^:?-{3,}:?$/.test(cell.trim())));
}

function isInternalMetadataPairRow(row: string[] | undefined): boolean {
  if (!row || row.length !== 2) return false;

  const label = stripMarkdownCellFormatting(row[0]).trim().toLowerCase();
  const value = stripMarkdownCellFormatting(row[1]).trim().toLowerCase();
  return ['视图', 'view', 'schema', '数据表', '表名', '内部表', '字段名', 'field'].includes(label) &&
    /enterprise_ai|schema|\.|_|table|view/.test(value);
}

function formatMarkdownTableRow(row: string[]): string {
  if (isMarkdownSeparatorRow(row)) {
    return `| ${row.map(() => '---').join(' | ')} |`;
  }
  return `| ${row.map(stripMarkdownCellFormatting).join(' | ')} |`;
}

function stripMarkdownCellFormatting(cell: string): string {
  return stripMarkdownEmphasis(cell).trim();
}

function stripMarkdownEmphasis(value: string): string {
  return value
    .replace(/\*\*([\s\S]*?)\*\*/g, '$1')
    .replace(/__([\s\S]*?)__/g, '$1');
}
