import type { EnterpriseAiStreamEvent } from './types';
import type { Message, MessageTrace } from '../types';
import { formatEnterpriseAiProgressDetail, formatEnterpriseAiProgressText } from './presentation';

interface EnterpriseAiTracePayload {
  id: string;
  run_id?: string;
  trace_type: string;
  title: string;
  detail?: string;
  status: string;
  tool_name?: string;
  metadata?: Record<string, unknown>;
  created_at: string;
}

export interface EnterpriseAiProgressUpdate {
  label: string;
  detail: string;
  specific: boolean;
}

export function enterpriseAiTraceEventToMessage(event: EnterpriseAiStreamEvent): Message | null {
  if (event.type !== 'trace' || !event.trace_type || !event.title) {
    return null;
  }
  if (event.trace_type !== 'stage') {
    return null;
  }

  return traceToMessage({
    id: event.trace_id || fallbackTraceId(event),
    run_id: event.run_id,
    trace_type: event.trace_type,
    title: event.title,
    detail: event.detail || '',
    status: event.status || 'info',
    tool_name: event.tool_name || '',
    metadata: event.payload,
    created_at: new Date().toISOString(),
  });
}

export function enterpriseAiTraceEventToProgressUpdate(
  event: EnterpriseAiStreamEvent,
): EnterpriseAiProgressUpdate | null {
  if (event.type !== 'trace') {
    return null;
  }

  if (event.trace_type === 'tool_result' && event.status === 'completed') {
    return operationFromToolResult(event.detail || '');
  }

  if (event.trace_type !== 'tool_call') {
    return null;
  }

  const operation = operationFromTrace({
    title: event.title || '',
    detail: event.detail || '',
    toolName: event.tool_name || '',
  });
  if (!operation) {
    return null;
  }

  return operation;
}

export function appendOrUpdateEnterpriseAiTraceMessage(
  messages: Message[],
  traceMessage: Message | null,
): Message[] {
  if (!traceMessage?.trace) {
    return messages;
  }

  const existingIndex = messages.findIndex((message) => message.id === traceMessage.id);
  if (existingIndex >= 0) {
    const updated = [...messages];
    updated[existingIndex] = {
      ...updated[existingIndex],
      ...traceMessage,
      timestamp: updated[existingIndex].timestamp,
    };
    return normalizeEnterpriseAiTraceStatuses(updated);
  }

  return normalizeEnterpriseAiTraceStatuses([...messages, traceMessage]);
}

export function finalizeEnterpriseAiTraceMessages(messages: Message[]): Message[] {
  return normalizeEnterpriseAiTraceStatuses(messages, { finalize: true });
}

function traceToMessage(trace: EnterpriseAiTracePayload): Message {
  const userFacingTrace = userFacingTraceContent(trace);
  const messageTrace: MessageTrace = {
    traceId: trace.id,
    runId: trace.run_id,
    traceType: trace.trace_type,
    title: userFacingTrace.title,
    detail: userFacingTrace.detail,
    status: traceStatusForMessage(trace),
    toolName: trace.tool_name || undefined,
    metadata: trace.metadata,
  };

  return {
    id: `trace-${trace.id}`,
    role: 'system',
    content: userFacingTrace.detail || userFacingTrace.title,
    timestamp: new Date(trace.created_at || Date.now()),
    trace: messageTrace,
  };
}

function userFacingTraceContent(trace: EnterpriseAiTracePayload): { title: string; detail: string } {
  if (trace.trace_type === 'stage') {
    const title = userFacingStageText(trace);
    return {
      title,
      detail: title,
    };
  }

  if (trace.trace_type === 'tool_call' || trace.trace_type === 'tool_progress') {
    const action = businessActionForTool(trace);
    return {
      title: action,
      detail: businessDetailForToolCall(action),
    };
  }

  if (trace.trace_type === 'tool_result') {
    return userFacingToolResultContent(trace);
  }

  if (trace.trace_type === 'execution_summary') {
    return {
      title: '整理分析进展',
      detail: formatEnterpriseAiProgressDetail(userFacingFreeText(trace.detail || trace.title)) ||
        '已完成当前分析步骤，继续推进。',
    };
  }

  if (trace.trace_type === 'error') {
    return {
      title: '处理遇到问题',
      detail: '当前步骤没有顺利完成，助手会基于已有信息继续处理或在结论中说明限制。',
    };
  }

  return {
    title: userFacingFreeText(trace.title) || '分析步骤',
    detail: formatEnterpriseAiProgressDetail(userFacingFreeText(trace.detail || trace.title)) ||
      '处理当前分析步骤。',
  };
}

function userFacingStageText(trace: EnterpriseAiTracePayload): string {
  const stage = typeof trace.metadata?.stage === 'string' ? trace.metadata.stage : '';
  const stageText: Record<string, string> = {
    understanding: '理解业务问题',
    planning: '确认分析口径',
    querying: '查询经营数据',
    coding: '准备指标计算',
    running: '计算并校验数据',
    summarizing: '整理业务结论',
    done: '分析完成',
    error: '分析未完成',
  };

  return stageText[stage] || formatEnterpriseAiProgressText(userFacingFreeText(trace.title)) || '分析业务问题';
}

function userFacingToolResultContent(trace: EnterpriseAiTracePayload): { title: string; detail: string } {
  if (trace.status === 'blocked') {
    return {
      title: '数据权限已限制',
      detail: '这一步没有通过当前数据权限校验，已跳过该范围并继续使用允许的数据分析。',
    };
  }

  if (trace.status === 'failed') {
    return {
      title: '部分数据读取未完成',
      detail: '这一步没有成功读到数据，助手会基于已有信息继续处理或在结论中说明限制。',
    };
  }

  const rowSummary = summarizeResultRows(trace.detail || '');
  return {
    title: '经营数据已返回',
    detail: rowSummary || '已读取到当前问题所需的经营数据，继续分析。',
  };
}

function businessActionForTool(trace: EnterpriseAiTracePayload): string {
  const detail = `${trace.title}\n${trace.detail || ''}\n${trace.tool_name || ''}`.toLowerCase();
  const tool = (trace.tool_name || '').toLowerCase();

  if (
    detail.includes('tools/query') ||
    detail.includes('select ') ||
    detail.includes(' from ') ||
    tool.includes('query')
  ) {
    return '查询经营数据';
  }
  if (
    tool === 'read' ||
    detail.includes('读取') ||
    detail.includes('read') ||
    detail.includes('context') ||
    detail.includes('question')
  ) {
    return '读取业务资料';
  }
  if (
    tool === 'write' ||
    detail.includes('write') ||
    detail.includes('results/') ||
    detail.includes('outputs/') ||
    detail.includes('写入')
  ) {
    return '整理分析结果';
  }
  if (
    tool === 'bash' ||
    detail.includes('python ') ||
    detail.includes('node ') ||
    detail.includes('script') ||
    detail.includes('scripts/')
  ) {
    return '计算关键指标';
  }

  return '推进分析步骤';
}

function operationFromToolResult(detail: string): EnterpriseAiProgressUpdate | null {
  const parsed = parseJsonObject(detail);
  if (!parsed) {
    return null;
  }

  const rows = Array.isArray(parsed.rows) ? parsed.rows : [];
  const rowObjects = rows.filter((row): row is Record<string, unknown> =>
    typeof row === 'object' && row !== null && !Array.isArray(row),
  );
  const datasetNames = unique(rowObjects.flatMap((row) => [
    stringFromUnknown(row.dataset_name),
    stringFromUnknown(row.datasetName),
    stringFromUnknown(row['数据集']),
    stringFromUnknown(row['店铺']),
  ]));
  const columns = Array.isArray(parsed.columns)
    ? parsed.columns.map(stringFromUnknown).filter(Boolean)
    : [];
  const signalColumns = unique(columns.filter((column) => !isLowSignalField(column)));
  const rowCount = numberFromUnknown(parsed.rowCount)
    ?? numberFromUnknown(parsed.row_count)
    ?? rowObjects.length;

  if (datasetNames.length > 0) {
    const subject = datasetNames.slice(0, 2).join('、');
    const metrics = signalColumns.filter((column) => !datasetNames.includes(column)).slice(0, 3).join('、');
    return {
      label: `读取${subject}`,
      detail: metrics
        ? `已读取${subject}的${metrics}${rowCount ? `，共 ${rowCount} 条结果` : ''}。`
        : `已读取${subject}${rowCount ? `，共 ${rowCount} 条结果` : ''}。`,
      specific: true,
    };
  }

  if (signalColumns.length > 0) {
    const subject = signalColumns.slice(0, 3).join('、');
    return {
      label: `读取${subject}`,
      detail: `已读取${subject}${rowCount ? `，共 ${rowCount} 条结果` : ''}。`,
      specific: true,
    };
  }

  return null;
}

function operationFromTrace(input: {
  title: string;
  detail: string;
  toolName: string;
}): EnterpriseAiProgressUpdate | null {
  const text = `${input.title}\n${input.detail}\n${input.toolName}`;
  const lowerText = text.toLowerCase();
  const subject = subjectFromOperationText(text);
  const metric = metricFromOperationText(text);
  const specific = isSpecificOperationSubject(subject) ||
    (Boolean(metric) && !isGenericOperationMetric(metric));
  const readableSubject = specific ? (subject || metric || '') : '';
  const readableMetric = specific ? metric : '';

  if (
    lowerText.includes('tools/query') ||
    lowerText.includes('select ') ||
    lowerText.includes(' from ')
  ) {
    return {
      label: readableSubject ? `查询${readableSubject}` : '查询经营数据',
      detail: detailForOperation('查询', readableSubject, readableMetric),
      specific,
    };
  }

  if (
    lowerText.includes('python ') ||
    lowerText.includes('node ') ||
    lowerText.includes('scripts/') ||
    lowerText.includes('script')
  ) {
    return {
      label: readableSubject ? `计算${readableSubject}` : '计算关键指标',
      detail: detailForOperation('计算', readableSubject, readableMetric),
      specific,
    };
  }

  const normalizedTool = input.toolName.toLowerCase();
  if (normalizedTool === 'read') {
    return {
      label: readableSubject ? `读取${readableSubject}` : '读取业务资料',
      detail: detailForOperation('读取', readableSubject, readableMetric),
      specific,
    };
  }
  if (normalizedTool === 'write') {
    return {
      label: readableSubject ? `整理${readableSubject}` : '整理分析结果',
      detail: detailForOperation('整理', readableSubject, readableMetric),
      specific,
    };
  }

  return null;
}

function isSpecificOperationSubject(subject: string): boolean {
  return Boolean(subject && !['关键指标', '采集经营数据', '数据集清单', '上传文件'].includes(subject));
}

function isGenericOperationMetric(metric: string): boolean {
  return ['订单数', '时间范围'].includes(metric);
}

function subjectFromOperationText(text: string): string {
  const datasetNames = [
    ...extractSqlStringValues(text, /dataset_name\s*=\s*'([^']+)'/gi),
    ...extractSqlInValues(text, /dataset_name\s+in\s*\(([^)]+)\)/gi),
    ...extractSqlStringValues(text, /数据集\s*[=:：]\s*'([^']+)'/gi),
  ];
  if (datasetNames.length > 0) {
    return unique(datasetNames).slice(0, 2).join('、');
  }

  const payloadFields = unique([
    ...extractSqlStringValues(text, /payload\s*->>?\s*'([^']+)'/gi),
    ...extractSqlAliases(text),
  ]).filter((field) => !isLowSignalField(field));
  if (payloadFields.length > 0) {
    return payloadFields.slice(0, 3).join('、');
  }

  const knownTable = knownTableSubject(text);
  if (knownTable) {
    return knownTable;
  }

  const scriptSubject = scriptNameSubject(text);
  if (scriptSubject) {
    return scriptSubject;
  }

  return '';
}

function metricFromOperationText(text: string): string {
  const lowerText = text.toLowerCase();
  const metrics: string[] = [];
  if (/count\s*\(|订单数|订单/.test(lowerText)) metrics.push('订单数');
  if (/sum\s*\(|金额|收入|销售额|gmv|payment|pay_amount|amount/.test(lowerText)) metrics.push('金额');
  if (/biz_date|日期|时间范围|min\s*\(|max\s*\(/.test(lowerText)) metrics.push('时间范围');
  if (/商品|product|sku/.test(lowerText)) metrics.push('商品');
  if (/店铺|shop|store/.test(lowerText)) metrics.push('店铺');
  return unique(metrics).slice(0, 3).join('、');
}

function detailForOperation(verb: string, subject: string, metric: string): string {
  if (subject && metric && subject !== metric) {
    return `${verb}${subject}相关的${metric}。`;
  }
  if (subject) {
    return `${verb}${subject}。`;
  }
  if (metric) {
    return `${verb}${metric}。`;
  }
  return `${verb}本轮问题需要的数据。`;
}

function extractSqlStringValues(text: string, pattern: RegExp): string[] {
  const values: string[] = [];
  for (const match of text.matchAll(pattern)) {
    const value = match[1]?.trim();
    if (value) values.push(value);
  }
  return values;
}

function extractSqlInValues(text: string, pattern: RegExp): string[] {
  const values: string[] = [];
  for (const match of text.matchAll(pattern)) {
    const inner = match[1] || '';
    values.push(...Array.from(inner.matchAll(/'([^']+)'/g)).map((item) => item[1].trim()));
  }
  return values.filter(Boolean);
}

function extractSqlAliases(text: string): string[] {
  return Array.from(text.matchAll(/\bas\s+["']?([\u4e00-\u9fa5A-Za-z][\u4e00-\u9fa5A-Za-z0-9_]{1,20})["']?/gi))
    .map((match) => match[1].trim())
    .filter(Boolean);
}

function isLowSignalField(field: string): boolean {
  return /^(count|sum|min|max|avg|rows?|rowcount|truncated|dataset_name|datasetname)$/i.test(field) ||
    ['数据集'].includes(field);
}

function knownTableSubject(text: string): string {
  const lowerText = text.toLowerCase();
  if (lowerText.includes('browser_collection_records')) return '采集经营数据';
  if (lowerText.includes('data_source_datasets')) return '数据集清单';
  if (lowerText.includes('uploaded_files')) return '上传文件';
  return '';
}

function scriptNameSubject(text: string): string {
  const match = text.match(/scripts\/([A-Za-z0-9_-]+)\.(?:py|js|mjs|ts)/i);
  const scriptName = match?.[1]?.replace(/[-_]+/g, ' ').trim().toLowerCase() || '';
  if (!scriptName) return '';
  if (scriptName.includes('order')) return '订单指标';
  if (scriptName.includes('profit')) return '利润指标';
  if (scriptName.includes('revenue') || scriptName.includes('income')) return '收入指标';
  if (scriptName.includes('product')) return '商品指标';
  if (scriptName.includes('shop') || scriptName.includes('store')) return '店铺指标';
  return '关键指标';
}

function unique(values: string[]): string[] {
  return Array.from(new Set(values.map((value) => value.trim()).filter(Boolean)));
}

function businessDetailForToolCall(action: string): string {
  if (action === '查询经营数据') {
    return '按本轮问题读取当前公司可用经营数据。';
  }
  if (action === '读取业务资料') {
    return '读取本轮分析需要的业务背景和输入资料。';
  }
  if (action === '整理分析结果') {
    return '整理可展示的分析结果和下载文件。';
  }
  if (action === '计算关键指标') {
    return '计算并校验本轮问题相关的关键数字。';
  }
  return '推进当前分析步骤。';
}

function summarizeResultRows(detail: string): string {
  const parsed = parseJsonObject(detail);
  if (!parsed) {
    return '';
  }

  const rowCount = numberFromUnknown(parsed.rowCount)
    ?? numberFromUnknown(parsed.row_count)
    ?? (Array.isArray(parsed.rows) ? parsed.rows.length : undefined)
    ?? (Array.isArray(parsed.data) ? parsed.data.length : undefined);

  if (rowCount === undefined) {
    return '';
  }
  if (rowCount === 0) {
    return '当前查询没有读到匹配数据，继续分析。';
  }
  return `已读取 ${rowCount} 条经营数据，继续分析。`;
}

function parseJsonObject(value: string): Record<string, unknown> | null {
  try {
    const parsed = JSON.parse(value);
    return typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed)
      ? parsed as Record<string, unknown>
      : null;
  } catch {
    return null;
  }
}

function numberFromUnknown(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : undefined;
  }
  return undefined;
}

function stringFromUnknown(value: unknown): string {
  if (typeof value === 'string') {
    return value.trim();
  }
  if (typeof value === 'number' && Number.isFinite(value)) {
    return String(value);
  }
  return '';
}

function userFacingFreeText(text: string): string {
  return text
    .replace(/\bBash\b/gi, '分析工具')
    .replace(/\bSQL\b/gi, '数据查询')
    .replace(/tools\/query\.mjs/gi, '数据查询')
    .replace(/\bnode\b/gi, '分析服务')
    .replace(/\bpython\b/gi, '分析服务')
    .replace(/\bscripts?\//gi, '分析步骤/')
    .replace(/当前公司的只读数据/g, '当前公司的经营数据')
    .replace(/只读数据/g, '经营数据')
    .trim();
}

function fallbackTraceId(event: EnterpriseAiStreamEvent): string {
  const title = (event.title || 'trace').replace(/[^a-zA-Z0-9_-]+/g, '-').slice(0, 40);
  return `${event.trace_type || 'trace'}-${title}-${Date.now().toString(36)}`;
}

function normalizeEnterpriseAiTraceStatuses(
  messages: Message[],
  options: { finalize?: boolean } = {},
): Message[] {
  let normalized = messages;

  const terminalToolResults = new Map<string, MessageTrace['status']>();
  normalized.forEach((message) => {
    const trace = message.trace;
    if (
      trace?.traceType === 'tool_result' &&
      (trace.status === 'completed' || trace.status === 'failed' || trace.status === 'blocked')
    ) {
      const toolUseId = traceToolUseId(trace);
      if (toolUseId) {
        terminalToolResults.set(toolUseId, trace.status);
      }
    }
  });

  normalized.forEach((message, index) => {
    const trace = message.trace;
    if (
      (trace?.traceType === 'tool_call' || trace?.traceType === 'tool_progress') &&
      trace.status === 'running'
    ) {
      const matchedStatus = terminalToolResults.get(traceToolUseId(trace));
      if (matchedStatus) {
        normalized = setTraceStatus(normalized, index, matchedStatus);
      } else if (options.finalize) {
        normalized = setTraceStatus(normalized, index, 'closed');
      }
    }
  });

  return normalized;
}

function setTraceStatus(messages: Message[], index: number, status: MessageTrace['status']): Message[] {
  const message = messages[index];
  if (!message?.trace || message.trace.status === status) {
    return messages;
  }

  const updated = [...messages];
  updated[index] = {
    ...message,
    trace: {
      ...message.trace,
      status,
    },
  };
  return updated;
}

function traceStatusForMessage(trace: EnterpriseAiTracePayload): string {
  if (trace.trace_type === 'stage') {
    return 'info';
  }
  return trace.status || 'info';
}

function traceToolUseId(trace: MessageTrace): string {
  const toolUseId = trace.metadata?.tool_use_id;
  return typeof toolUseId === 'string' ? toolUseId : '';
}
