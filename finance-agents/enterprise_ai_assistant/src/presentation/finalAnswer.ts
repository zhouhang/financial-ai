export type AssistantDeltaKind = 'progress' | 'answer';

export interface AssistantDeltaClassification {
  kind: AssistantDeltaKind;
  text: string;
}

export function buildPersistedFinalAnswer(
  fullAssistantText: string,
  collectedAnswerText = '',
): string {
  const finalAnswerText = extractFinalAnswerText(fullAssistantText);
  const candidate = finalAnswerText || collectedAnswerText || fullAssistantText;
  return sanitizeEnterpriseAiAnswerText(candidate);
}

export function classifyAssistantDeltaForFinalAnswer(text: string): AssistantDeltaClassification | null {
  const safeText = sanitizeEnterpriseAiAnswerText(text);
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

  if (/^(好，|好的，|我先|我会|让我|接下来|下一步|现在|先|为了|我正在|正在)/.test(safeText)) {
    return { kind: 'progress', text: safeText };
  }

  return { kind: 'answer', text: safeText };
}

function extractFinalAnswerText(content: string): string {
  const markerRegex = /(?:最终答案|最终结论|结论)\s*[：:]\s*/g;
  let lastMatch: RegExpExecArray | null = null;
  let match: RegExpExecArray | null;
  while ((match = markerRegex.exec(content)) !== null) {
    lastMatch = match;
  }
  if (!lastMatch) return '';
  return content.slice(lastMatch.index + lastMatch[0].length).trim();
}

export function sanitizeEnterpriseAiAnswerText(text: string): string {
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
      ['视图', 'view', 'schema', '数据表', '表名', '内部表', '字段名', 'field'].includes(header),
    )
    .map(({ index }) => index);

  if (removeIndexes.length === 0 || removeIndexes.length >= headers.length) {
    return tableLines;
  }

  return rows.map((row) => formatMarkdownTableRow(row.filter((_, index) => !removeIndexes.includes(index))));
}

function splitMarkdownTableRow(line: string): string[] {
  const trimmed = line.trim();
  return trimmed
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((cell) => cell.trim());
}

function formatMarkdownTableRow(cells: string[]): string {
  return `| ${cells.join(' | ')} |`;
}

function isMarkdownSeparatorRow(row: string[] | undefined): boolean {
  return Boolean(row?.length && row.every((cell) => /^:?-{3,}:?$/.test(cell.trim())));
}

function isInternalMetadataPairRow(row: string[] | undefined): boolean {
  if (!row || row.length !== 2) return false;

  const label = row[0].replace(/\*\*/g, '').trim().toLowerCase();
  const value = row[1].replace(/\*\*/g, '').trim().toLowerCase();
  return ['视图', 'view', 'schema', '数据表', '表名', '内部表', '字段名', 'field'].includes(label) &&
    /enterprise_ai|schema|\.|_|table|view/.test(value);
}

function stripMarkdownEmphasis(content: string): string {
  return content.replace(/\*\*([^*\n]+)\*\*/g, '$1');
}
