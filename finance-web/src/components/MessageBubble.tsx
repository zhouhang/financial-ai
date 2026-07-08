import { useEffect, useState, useMemo, useId, type FormEvent } from 'react';
import {
  Bot,
  ChevronDown,
  ChevronRight,
  CheckCircle2,
  Database,
  FileCode2,
  FileText,
  FileSpreadsheet,
  Loader2,
  Pencil,
  Terminal,
  User,
  Wrench,
  AlertTriangle,
  type LucideIcon,
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import type { Message, MessageAttachment } from '../types';
import { ResponsiveTable, type TableColumn } from './ResponsiveTable';
import { useTablePreferences } from '../hooks/useTablePreferences';
import { sanitizeEnterpriseAiText } from '../enterprise-ai/presentation';

interface MessageBubbleProps {
  message: Message;
  onFormSubmit?: (formData: Record<string, unknown>) => void;
  /** 是否正在流式输出（显示闪烁光标） */
  isStreaming?: boolean;
}

function formatTime(date: Date): string {
  return date.toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatElapsedSeconds(seconds: number): string {
  const safeSeconds = Math.max(0, Math.floor(seconds));
  if (safeSeconds < 60) {
    return `${safeSeconds}秒`;
  }
  const minutes = Math.floor(safeSeconds / 60);
  const remainingSeconds = safeSeconds % 60;
  return `${minutes}分${String(remainingSeconds).padStart(2, '0')}秒`;
}

function useElapsedSeconds(startedAt: Date): number {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return Math.max(0, Math.floor((now - startedAt.getTime()) / 1000));
}

/** 移除 SAVE_RULE 内部标记，不展示给用户 */
function stripSaveRuleTag(content: string): string {
  return content
    .replace(/\[SAVE_RULE:[^\]]+\]\s*/g, '')
    .trim();
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}

/** 文件附件卡片 */
function FileAttachmentCard({ attachment }: { attachment: MessageAttachment }) {
  const card = (
    <div className="flex items-center gap-3 bg-white rounded-xl px-3.5 py-2.5 border border-gray-200 shadow-sm max-w-xs">
      <div className="w-9 h-9 rounded-lg bg-blue-50 flex items-center justify-center shrink-0">
        <FileSpreadsheet className="w-4.5 h-4.5 text-blue-500" />
      </div>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-gray-800 truncate">{attachment.name}</p>
        <p className="text-xs text-gray-500">{formatFileSize(attachment.size)}</p>
      </div>
    </div>
  );

  if (!attachment.path) {
    return card;
  }

  return (
    <a
      href={attachment.path}
      target="_blank"
      rel="noopener noreferrer"
      className="block hover:opacity-90"
    >
      {card}
    </a>
  );
}

/** System action 消息（READ / WRITE / TOOL） */
function SystemActionMessage({ message }: { message: Message }) {
  const [expanded, setExpanded] = useState(false);

  const iconMap: Record<string, typeof FileText> = {
    read: FileText,
    write: Pencil,
  };
  const Icon = iconMap[message.action || ''] || FileText;

  const labelMap: Record<string, string> = {
    read: 'READ',
    write: 'WRITE',
    tool: 'TOOL',
    info: 'INFO',
  };
  const label = labelMap[message.action || ''] || 'INFO';

  // 根据 action 类型决定颜色主题
  const isWrite = message.action === 'write';
  const iconBgColor = isWrite ? 'bg-blue-50' : 'bg-primary-50';
  const iconColor = isWrite ? 'text-blue-600' : 'text-primary';
  const labelColor = isWrite ? 'text-blue-600' : 'text-primary-dark';

  const statusColor = message.actionDone
    ? 'text-success bg-success/10'
    : 'text-warning bg-warning/10';
  const statusText = message.actionDone ? '已完成' : '进行中';

  return (
    <div className="flex justify-center animate-fade-in-up">
      <div className="bg-white rounded-xl border border-border px-4 py-3 max-w-lg w-full shadow-sm">
        <button
          onClick={() => setExpanded(!expanded)}
          className="flex items-center justify-between w-full gap-3 cursor-pointer"
        >
          <div className="flex items-center gap-2.5">
            <div className={`w-7 h-7 rounded-lg ${iconBgColor} flex items-center justify-center`}>
              <Icon className={`w-3.5 h-3.5 ${iconColor}`} />
            </div>
            <div className="text-left">
              <span className={`text-xs font-semibold ${labelColor} mr-2`}>
                {label}
              </span>
              <span className={`text-xs px-1.5 py-0.5 rounded-full font-medium ${statusColor}`}>
                {statusText}
              </span>
            </div>
          </div>
          {expanded ? (
            <ChevronDown className="w-4 h-4 text-text-muted" />
          ) : (
            <ChevronRight className="w-4 h-4 text-text-muted" />
          )}
        </button>
        {message.actionDetail && (
          <p className="text-xs text-text-secondary mt-1.5 ml-9.5 truncate">
            {message.actionDetail}
          </p>
        )}
        {expanded && message.content && (
          <div className="mt-3 ml-9.5 p-3 bg-surface-secondary rounded-lg text-xs text-text-secondary leading-relaxed border border-border/50">
            {message.content}
          </div>
        )}
      </div>
    </div>
  );
}

function TraceMessage({ message }: { message: Message }) {
  const [expanded, setExpanded] = useState(false);
  const trace = message.trace;
  if (!trace) return null;

  const Icon = iconForTrace(trace.traceType, trace.toolName);
  const showStatus = trace.traceType !== 'stage';
  const StatusIcon = showStatus ? iconForTraceStatus(trace.status) : null;
  const statusText = showStatus ? labelForTraceStatus(trace.status) : '';
  const detail = trace.detail || message.content;
  const isRunning = trace.status === 'running';
  const isFailed = trace.status === 'failed';
  const isBlocked = trace.status === 'blocked';
  const isClosed = trace.status === 'closed';
  const tone = isFailed
    ? 'border-red-200 bg-red-50/70 text-red-700'
    : isBlocked
      ? 'border-amber-200 bg-amber-50/80 text-amber-700'
      : isRunning
        ? 'border-blue-200 bg-blue-50/70 text-blue-700'
        : isClosed
          ? 'border-slate-200 bg-slate-50 text-slate-600'
          : 'border-emerald-200 bg-emerald-50/70 text-emerald-700';

  return (
    <div className="flex items-start gap-3 animate-fade-in-up">
      <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-blue-100 to-blue-200 flex items-center justify-center shrink-0 mt-0.5">
        <Bot className="w-4.5 h-4.5 text-blue-600" />
      </div>
      <div className="w-full max-w-2xl rounded-lg border border-border bg-white px-3 py-2 shadow-sm">
        <button
          type="button"
          onClick={() => setExpanded(!expanded)}
          className="flex w-full items-center gap-2 text-left"
        >
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-surface-secondary">
            <Icon className="h-3.5 w-3.5 text-text-secondary" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="truncate text-sm font-medium text-text-primary">
                {trace.title}
              </span>
              {showStatus && StatusIcon && (
                <span className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[11px] font-medium ${tone}`}>
                  <StatusIcon className={`h-3 w-3 ${isRunning ? 'animate-spin' : ''}`} />
                  {statusText}
                </span>
              )}
            </div>
            {detail && !expanded && (
              <p className="mt-1 truncate text-xs text-text-secondary">
                {detail}
              </p>
            )}
          </div>
          {expanded ? (
            <ChevronDown className="h-4 w-4 shrink-0 text-text-muted" />
          ) : (
            <ChevronRight className="h-4 w-4 shrink-0 text-text-muted" />
          )}
        </button>
        {expanded && detail && (
          <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md bg-surface-secondary p-3 text-xs leading-relaxed text-text-secondary">
            {detail}
          </pre>
        )}
      </div>
    </div>
  );
}

function iconForTrace(traceType: string, toolName?: string): LucideIcon {
  const normalizedTool = (toolName || '').toLowerCase();
  if (normalizedTool === 'bash') return Terminal;
  if (normalizedTool === 'read') return FileText;
  if (normalizedTool === 'write') return Pencil;
  if (traceType === 'stage') return Bot;
  if (traceType === 'tool_call') return Wrench;
  if (traceType === 'tool_result') return Database;
  if (traceType === 'tool_progress') return Loader2;
  if (traceType === 'error') return AlertTriangle;
  return FileCode2;
}

function iconForTraceStatus(status: string): LucideIcon {
  if (status === 'running') return Loader2;
  if (status === 'failed') return AlertTriangle;
  if (status === 'blocked') return AlertTriangle;
  return CheckCircle2;
}

function labelForTraceStatus(status: string): string {
  if (status === 'running') return '进行中';
  if (status === 'completed') return '已完成';
  if (status === 'blocked') return 'blocked';
  if (status === 'failed') return '失败';
  if (status === 'closed') return 'closed';
  return '记录';
}

const SPINNER_REGEX = /\{\{?SPINNER\}\}?/;

interface ParsedTable {
  headers: string[];
  rows: string[][];
  isColumnTable?: boolean;
}

interface SafeAuthField {
  name: string;
  id: string;
  type: string;
  label: string;
  placeholder: string;
  defaultValue: string;
  required: boolean;
  hidden: boolean;
}

interface SafeAuthFormModel {
  id: string;
  title: string;
  fields: SafeAuthField[];
  submitLabel: string;
}

function parseMarkdownTable(content: string): ParsedTable | null {
  const lines = content.trim().split('\n');
  if (lines.length < 2) return null;

  const headerLine = lines[0];
  const separatorLine = lines[1];

  if (!separatorLine.includes('|') || !separatorLine.includes('-')) return null;

  const headers = headerLine
    .split('|')
    .slice(1, -1)
    .map((h) => h.trim());

  const rows: string[][] = [];
  for (let i = 2; i < lines.length; i++) {
    const row = lines[i]
      .split('|')
      .slice(1, -1)
      .map((cell) => cell.trim());
    if (row.some((c) => c !== '')) {
      rows.push(row);
    }
  }

  if (headers.length === 0) return null;

  const isColumnTable = headers.length === 1 && headers[0] === '列名';

  return { headers, rows, isColumnTable };
}

function extractFileColumnTables(content: string): {
  columnTables: { filename: string; columns: string[]; rowCount?: number; sampleRows?: string[][] }[];
  before: string;
  after: string;
} {
  const results: { filename: string; columns: string[]; rowCount?: number; sampleRows?: string[][] }[] = [];
  const analysisCompleteIndex = content.indexOf('文件展示如下');
  const searchStart = analysisCompleteIndex >= 0 ? analysisCompleteIndex : 0;
  const searchContent = content.slice(searchStart);

  // 支持两种格式：简单 (985行) 和复杂 (财务 85%) 976行
  const tableBlockRegex = /\*\*([^*]+)\*\*\s*(?:\((\d+)行\)|\([^)]*\)\s*(\d+)行)\s*\n(\|[^\n]+\|\n\|[-:\s|]+\|\n(?:\|[^\n]+\|\n?)*)/g;
  let lastTableEnd = 0;
  let firstFileIndex = searchStart;
  let match;

  while ((match = tableBlockRegex.exec(searchContent)) !== null) {
    const filename = match[1].trim();
    const rowCount = parseInt(match[2] || match[3], 10) || 0;
    if (filename.includes('文件分析')) continue;

    const tableContent = match[4];
    const parsed = parseMarkdownTable(tableContent);

    if (parsed && parsed.headers.length > 0) {
      const columns = parsed.headers.filter((c) => c && !c.startsWith('…'));
      const sampleRows = parsed.rows;
      if (columns.length > 0) {
        if (results.length === 0) firstFileIndex = searchStart + match.index;
        results.push({ filename, columns, rowCount, sampleRows });
        lastTableEnd = searchStart + match.index + match[0].length;
      }
    }
  }

  if (results.length >= 1) {
    return {
      columnTables: results,
      before: content.slice(0, firstFileIndex),
      after: lastTableEnd > 0 ? content.slice(lastTableEnd) : '',
    };
  }

  return { columnTables: [], before: content, after: '' };
}

function mergeColumnTables(tables: { filename: string; columns: string[] }[]): ParsedTable | null {
  if (tables.length === 0) return null;

  const maxRows = Math.max(...tables.map(t => t.columns.length));
  
  const headers = tables.map(t => t.filename);
  const rows: string[][] = [];

  for (let i = 0; i < maxRows; i++) {
    const row = tables.map(t => t.columns[i] || '');
    rows.push(row);
  }

  return { headers, rows, isColumnTable: true };
}
void mergeColumnTables;

function HorizontalColumnTable({
  filename,
  columns,
  rowCount,
  sampleRows,
}: {
  filename: string;
  columns: string[];
  rowCount?: number;
  sampleRows?: string[][];
}) {
  const displayName = rowCount != null && rowCount > 0 ? `${filename} (${rowCount} 行)` : filename;
  return (
    <div className="my-3">
      <div className="text-sm font-medium text-gray-700 mb-1">{displayName}</div>
      <div className="border border-gray-200 rounded-lg overflow-x-auto bg-white" style={{ WebkitOverflowScrolling: 'touch' }}>
        <table className="text-sm min-w-max">
          <thead>
            <tr className="bg-gray-50">
              {columns.map((col, i) => (
                <th key={i} className="px-3 py-2 text-left font-medium text-gray-600 whitespace-nowrap border-r border-gray-200 last:border-r-0">
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          {sampleRows && sampleRows.length > 0 && (
            <tbody>
              {sampleRows.map((row, ri) => (
                <tr key={ri}>
                  {columns.map((_, i) => (
                    <td key={i} className="px-3 py-2 text-gray-800 whitespace-nowrap border-r border-gray-100 last:border-r-0">
                      {row[i] ?? ''}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          )}
        </table>
      </div>
    </div>
  );
}

function extractTablesFromMarkdown(content: string): { table: ParsedTable; before: string; after: string }[] {
  const results: { table: ParsedTable; before: string; after: string }[] = [];
  const tableRegex = /\|[^\n]+\|[^\n]*\n\|[-:\s|]+\|\n((?:\|[^\n]+\|\n?)+)/g;
  
  let lastIndex = 0;
  let match;
  
  while ((match = tableRegex.exec(content)) !== null) {
    const tableContent = match[0];
    const parsed = parseMarkdownTable(tableContent);
    
    if (parsed) {
      results.push({
        table: parsed,
        before: content.slice(lastIndex, match.index),
        after: '',
      });
      lastIndex = match.index + tableContent.length;
    }
  }
  
  if (results.length > 0) {
    results[results.length - 1].after = content.slice(lastIndex);
  }
  
  return results;
}

function TableRenderer({
  table,
  beforeContent,
  hideTableToolbar = false,
}: {
  table: ParsedTable;
  beforeContent?: string;
  hideTableToolbar?: boolean;
}) {
  const reactId = useId();
  const tableId = `msg-table-${reactId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const { preferences, isLoaded, setViewMode, toggleColumnVisibility, setColumnWidth } = useTablePreferences(tableId);

  if (table.isColumnTable && table.headers[0] === '列名' && table.rows.length > 0) {
    const columns = table.rows.map((r) => r[0] || '').filter(Boolean);
    const filenameMatch = beforeContent?.match(/\*\*([^*]+)\*\*\s*(?:\((\d+)行\)|\([^)]*\)\s*(\d+)行)/);
    const filename = filenameMatch?.[1]?.trim() || '文件';
    const rowCount = parseInt(filenameMatch?.[2] || filenameMatch?.[3] || '0', 10) || 0;
    return (
      <HorizontalColumnTable
        filename={filename}
        columns={columns}
        rowCount={rowCount || undefined}
        sampleRows={[]}
      />
    );
  }

  const columns: TableColumn[] = table.headers.map((header, index) => ({
    key: `col-${index}`,
    label: header,
    width: index === 0 ? 200 : 120,
    minWidth: 60,
    essential: index === 0,
  }));

  const data = table.rows.map((row) => {
    const rowData: Record<string, unknown> = {};
    row.forEach((cell, index) => {
      rowData[`col-${index}`] = cell;
    });
    return rowData;
  });

  if (!isLoaded) {
    return <div className="animate-pulse h-32 bg-gray-100 rounded"></div>;
  }

  const isExceptionTable = table.headers.includes('异常订单号') && table.headers.includes('异常原因');
  const isColumnRequirementsTable = beforeContent?.includes('列名要求') || beforeContent?.includes('列名未能与');
  const isReconSummaryTable =
    table.headers.length === 3 &&
    table.headers[0] === '类型' &&
    table.headers[1] === '数量' &&
    table.headers[2] === '说明' &&
    !!beforeContent?.includes('结果统计');
  const hideToolbar =
    hideTableToolbar || isExceptionTable || isColumnRequirementsTable || isReconSummaryTable;

  return (
    <div className="my-2">
      <ResponsiveTable
        data={data}
        columns={columns}
        viewMode={preferences.viewMode}
        columnVisibility={preferences.columnVisibility}
        columnWidths={preferences.columnWidths}
        filenameTruncationLength={preferences.filenameTruncationLength}
        onViewModeChange={setViewMode}
        onColumnVisibilityChange={toggleColumnVisibility}
        onColumnWidthChange={setColumnWidth}
        showViewMode={!hideToolbar}
        showToolbar={!hideToolbar}
      />
    </div>
  );
}

function preprocessBulletList(content: string): string {
  let normalized = content.replace(/^• (.+)$/gm, '- $1');
  // 兼容后端/中间层把换行压平成空格的场景，尽量恢复 Markdown 结构
  normalized = normalized
    .replace(/\\n/g, '\n')
    .replace(/([^\n])\s+(#{2,6}\s)/g, '$1\n\n$2')
    .replace(/([^\n])\s+(-\s+`[^`]+`)/g, '$1\n$2');
  return normalized;
}

function parseHtmlTable(html: string): ParsedTable | null {
  if (typeof DOMParser === 'undefined') return null;
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const table = doc.querySelector('table');
  if (!table) return null;
  table.querySelectorAll('script,style').forEach((node) => node.remove());

  const rawRows = Array.from(table.querySelectorAll('tr'))
    .map((row) => Array.from(row.querySelectorAll('th,td')).map((cell) => cell.textContent?.trim() || ''))
    .filter((row) => row.some((cell) => cell));
  if (rawRows.length === 0) return null;

  const firstRow = table.querySelector('tr');
  const firstRowHasHeaderCells = Boolean(firstRow?.querySelector('th'));
  const headers = rawRows[0];
  const rows = firstRowHasHeaderCells ? rawRows.slice(1) : rawRows.slice(1);
  if (headers.length === 0) return null;
  return { headers, rows };
}

function textFromHtml(html: string): string {
  if (typeof DOMParser === 'undefined') {
    return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
  }
  const doc = new DOMParser().parseFromString(html, 'text/html');
  return doc.body.textContent?.replace(/\s+/g, ' ').trim() || '';
}

/** 将内容按 HTML 表格拆分为 [文本, 表格, 文本, ...]，确保非表格文字走 Markdown 渲染 */
function splitByHtmlTables(content: string): ({ type: 'markdown'; text: string } | { type: 'table'; table: ParsedTable })[] {
  const tableRegex = /<table[\s\S]*?<\/table>/gi;
  const parts: ({ type: 'markdown'; text: string } | { type: 'table'; table: ParsedTable })[] = [];
  let lastIndex = 0;
  let match;
  while ((match = tableRegex.exec(content)) !== null) {
    if (match.index > lastIndex) {
      parts.push({ type: 'markdown', text: content.slice(lastIndex, match.index) });
    }
    const parsed = parseHtmlTable(match[0]);
    if (parsed) {
      parts.push({ type: 'table', table: parsed });
    } else {
      parts.push({ type: 'markdown', text: textFromHtml(match[0]) });
    }
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < content.length) {
    parts.push({ type: 'markdown', text: content.slice(lastIndex) });
  }
  return parts;
}

/** 渲染带有表格支持的内容 */
function ContentWithTables({
  content,
  hideTableToolbar = false,
}: {
  content: string;
  hideTableToolbar?: boolean;
}) {
  const markdownBlockClass =
    '[&_ul]:list-disc [&_ul]:list-inside [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:list-inside [&_ol]:pl-5 [&_*]:my-0.5';
  const processedContent = useMemo(() => preprocessBulletList(content), [content]);
  const { columnTables, before, after } = useMemo(() => extractFileColumnTables(processedContent), [processedContent]);
  const regularTables = useMemo(() => extractTablesFromMarkdown(processedContent), [processedContent]);

  if (columnTables.length >= 1) {
    return (
      <>
        {before && (
          <div className={markdownBlockClass}>
            <ReactMarkdown>{before}</ReactMarkdown>
          </div>
        )}
        {columnTables.map((table, idx) => (
          <HorizontalColumnTable
            key={idx}
            filename={table.filename}
            columns={table.columns}
            rowCount={table.rowCount}
            sampleRows={table.sampleRows}
          />
        ))}
        {after && (
          <div className={markdownBlockClass}>
            <ReactMarkdown>{after}</ReactMarkdown>
          </div>
        )}
      </>
    );
  }

  if (regularTables.length === 0) {
    const htmlTableParts = splitByHtmlTables(processedContent);
    const hasHtmlTables = htmlTableParts.some((p) => p.type === 'table');
    const markdownComponents = {
      p: ({ children }: { children?: React.ReactNode }) => <p className="my-1">{children}</p>,
      ul: ({ children }: { children?: React.ReactNode }) => <ul className="list-disc pl-5 my-1">{children}</ul>,
      ol: ({ children }: { children?: React.ReactNode }) => <ol className="list-decimal pl-5 my-1">{children}</ol>,
      strong: ({ children }: { children?: React.ReactNode }) => <strong className="font-semibold">{children}</strong>,
      blockquote: ({ children }: { children?: React.ReactNode }) => (
        <blockquote className="pl-4 my-1 text-text-secondary [&+blockquote]:mt-0">{children}</blockquote>
      ),
      code: ({ children }: { children?: React.ReactNode }) => (
        <code className="px-1 py-0.5 rounded bg-gray-100 text-sm">{children}</code>
      ),
      a: ({ href, children }: { href?: string; children?: React.ReactNode }) => (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className="text-blue-600 hover:text-blue-800 underline cursor-pointer"
        >
          {children}
        </a>
      ),
    };

    if (hasHtmlTables && htmlTableParts.length > 0) {
      return (
        <div className={markdownBlockClass}>
          {htmlTableParts.map((part, idx) =>
            part.type === 'markdown' ? (
              part.text.trim() ? (
                <ReactMarkdown key={idx} components={markdownComponents}>
                  {part.text}
                </ReactMarkdown>
              ) : (
                <span key={idx} />
              )
            ) : (
              <TableRenderer key={idx} table={part.table} hideTableToolbar={hideTableToolbar} />
            )
          )}
        </div>
      );
    }

    return (
      <div className={markdownBlockClass}>
        <ReactMarkdown components={markdownComponents}>{processedContent}</ReactMarkdown>
      </div>
    );
  }

  return (
    <>
      {regularTables.map((item: { table: ParsedTable; before: string; after: string }, idx: number) => (
        <div key={idx}>
          {item.before && (
            <div className={markdownBlockClass}>
              <ReactMarkdown
                components={{
                  p: ({ children }) => <p className="my-1">{children}</p>,
                  ul: ({ children }) => <ul className="list-disc pl-5 my-1">{children}</ul>,
                  ol: ({ children }) => <ol className="list-decimal pl-5 my-1">{children}</ol>,
                  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
                  blockquote: ({ children }) => (
                    <blockquote className="pl-4 my-1 text-text-secondary [&+blockquote]:mt-0">
                      {children}
                    </blockquote>
                  ),
                  code: ({ children }) => (
                    <code className="px-1 py-0.5 rounded bg-gray-100 text-sm">{children}</code>
                  ),
                  a: ({ href, children }: { href?: string; children?: React.ReactNode }) => (
                    <a href={href} target="_blank" rel="noopener noreferrer" className="text-blue-600 hover:text-blue-800 underline cursor-pointer">{children}</a>
                  ),
                }}
              >
                {item.before}
              </ReactMarkdown>
            </div>
          )}
          <TableRenderer
            table={item.table}
            beforeContent={item.before}
            hideTableToolbar={hideTableToolbar}
          />
          {item.after && (
            <div className={markdownBlockClass}>
              <ReactMarkdown
                components={{
                  p: ({ children }) => <p className="my-1">{children}</p>,
                  ul: ({ children }) => <ul className="list-disc pl-5 my-1">{children}</ul>,
                  ol: ({ children }) => <ol className="list-decimal pl-5 my-1">{children}</ol>,
                  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
                  blockquote: ({ children }) => (
                    <blockquote className="pl-4 my-1 text-text-secondary [&+blockquote]:mt-0">
                      {children}
                    </blockquote>
                  ),
                  code: ({ children }) => (
                    <code className="px-1 py-0.5 rounded bg-gray-100 text-sm">{children}</code>
                  ),
                  a: ({ href, children }: { href?: string; children?: React.ReactNode }) => (
                    <a href={href} target="_blank" rel="noopener noreferrer" className="text-blue-600 hover:text-blue-800 underline cursor-pointer">{children}</a>
                  ),
                }}
              >
                {item.after}
              </ReactMarkdown>
            </div>
          )}
        </div>
      ))}
    </>
  );
}

/** Markdown 消息内容：支持 SPINNER 占位符与流式光标 */
function MarkdownMessageContent({
  content,
  isStreaming,
  hideTableToolbar = false,
}: {
  content: string;
  isStreaming: boolean;
  hideTableToolbar?: boolean;
}) {
  const parts = content.split(SPINNER_REGEX);
  return (
    <>
      {parts.map((part, i, arr) => (
        <span key={i}>
          <ContentWithTables content={part} hideTableToolbar={hideTableToolbar} />
          {i < arr.length - 1 && (
            <span className="inline-flex gap-1 ml-0.5 align-middle">
              <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
              <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
              <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
            </span>
          )}
        </span>
      ))}
      {isStreaming && (
        <span className="streaming-cursor inline-block w-0.5 h-4 bg-blue-500 ml-0.5 align-middle animate-pulse" />
      )}
    </>
  );
}

function NodeProgressMessage({ message }: { message: Message }) {
  const title = message.nodeLabel ? `AI ${message.nodeLabel}` : 'AI 处理中';
  const detail = message.nodeDetail === undefined ? '' : message.nodeDetail;
  const elapsedSeconds = useElapsedSeconds(message.timestamp);

  return (
    <div className="flex gap-3 animate-fade-in-up">
      <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-blue-100 to-blue-200 flex items-center justify-center shrink-0 mt-0.5">
        <Bot className="w-4.5 h-4.5 text-blue-600" />
      </div>
      <div className="bg-white rounded-2xl rounded-tl-md px-5 py-4 shadow-sm border border-border/50 max-w-2xl">
        <div className="flex items-center gap-2">
          <span className="text-sm text-text-secondary">{title}</span>
          <div className="flex gap-1 ml-1">
            <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
            <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
            <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
          </div>
          <span className="text-xs text-text-muted tabular-nums">
            {formatElapsedSeconds(elapsedSeconds)}
          </span>
        </div>
        {detail && <p className="text-xs text-text-muted mt-1">{detail}</p>}
      </div>
    </div>
  );
}

const ALLOWED_AUTH_INPUT_TYPES = new Set([
  'email',
  'hidden',
  'number',
  'password',
  'search',
  'tel',
  'text',
  'url',
]);

function parseAuthForm(content: string): SafeAuthFormModel | null {
  if (!content.includes('<form') || typeof DOMParser === 'undefined') return null;

  const doc = new DOMParser().parseFromString(content, 'text/html');
  const form = doc.querySelector('form');
  if (!form) return null;
  form.querySelectorAll('script,style').forEach((node) => node.remove());

  const id = form.getAttribute('id')?.trim() || 'auth-form';
  const heading = form.querySelector('h1,h2,h3,h4')?.textContent?.trim();
  const title = heading || (id.includes('register') ? '注册' : '登录');
  const submit =
    form.querySelector('button[type="submit"],input[type="submit"]')?.textContent?.trim() ||
    form.querySelector('input[type="submit"]')?.getAttribute('value')?.trim() ||
    '提交';

  const fields = Array.from(form.querySelectorAll('input'))
    .map((input): SafeAuthField | null => {
      const rawType = input.getAttribute('type')?.toLowerCase().trim() || 'text';
      if (rawType === 'submit' || rawType === 'button') return null;
      const type = ALLOWED_AUTH_INPUT_TYPES.has(rawType) ? rawType : 'text';

      const name = input.getAttribute('name')?.trim() || input.getAttribute('id')?.trim();
      if (!name) return null;

      const inputId = input.getAttribute('id')?.trim() || name;
      const explicitLabel = inputId
        ? Array.from(form.querySelectorAll('label')).find((label) => label.getAttribute('for') === inputId)?.textContent?.trim()
        : '';
      const wrappingLabel = input.closest('label')?.textContent?.replace(input.value || '', '').trim();

      return {
        name,
        id: inputId,
        type,
        label: explicitLabel || wrappingLabel || input.getAttribute('placeholder')?.trim() || name,
        placeholder: input.getAttribute('placeholder')?.trim() || '',
        defaultValue: input.getAttribute('value') || '',
        required: input.hasAttribute('required'),
        hidden: type === 'hidden',
      };
    })
    .filter((field): field is SafeAuthField => Boolean(field));

  if (fields.length === 0) return null;
  return { id, title, fields, submitLabel: submit };
}

function SafeAuthForm({
  form,
  onFormSubmit,
}: {
  form: SafeAuthFormModel;
  onFormSubmit?: (formData: Record<string, unknown>) => void;
}) {
  const visibleFields = form.fields.filter((field) => !field.hidden);
  const hiddenFields = form.fields.filter((field) => field.hidden);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data: Record<string, unknown> = {
      form_type: form.id.replace(/-form$/, ''),
    };
    new FormData(event.currentTarget).forEach((value, key) => {
      data[key] = value;
    });
    onFormSubmit?.(data);
  };

  return (
    <div className="auth-form-wrapper">
      <div className="auth-form-container">
        <h3>{form.title}</h3>
        <form id={form.id} className="auth-form" onSubmit={handleSubmit}>
          {hiddenFields.map((field) => (
            <input key={field.name} type="hidden" name={field.name} value={field.defaultValue} readOnly />
          ))}
          {visibleFields.map((field, index) => (
            <div key={field.name} className="form-group">
              <label htmlFor={field.id}>{field.label}</label>
              <input
                id={field.id}
                name={field.name}
                type={field.type}
                placeholder={field.placeholder}
                defaultValue={field.defaultValue}
                required={field.required}
                autoFocus={index === 0}
              />
            </div>
          ))}
          <button type="submit" className="btn-primary">
            {form.submitLabel}
          </button>
        </form>
      </div>
    </div>
  );
}

/** AI 消息 */
function AssistantMessage({ message, onFormSubmit, isStreaming = false }: { message: Message; onFormSubmit?: (formData: Record<string, unknown>) => void; isStreaming?: boolean }) {
  const authForm = useMemo(() => parseAuthForm(message.content), [message.content]);
  const isHtmlForm = Boolean(authForm);
  // 表格消息也走 Markdown 渲染管线（ContentWithTables）以支持表格外文本的 Markdown
  const isHtmlContent = isHtmlForm;
  const isSavingMessage = /^正在保存\.*$/.test(message.content.trim());
  const isNodeProgressMessage = message.nodeStatus === 'running';
  const hideTableToolbar = message.renderContext === 'enterprise_ai_final_answer';
  const displayContent = hideTableToolbar
    ? sanitizeEnterpriseAiText(stripSaveRuleTag(message.content))
    : stripSaveRuleTag(message.content);
  const hasAttachments = message.attachments && message.attachments.length > 0;

  if (isNodeProgressMessage) {
    return <NodeProgressMessage message={message} />;
  }

  return (
    <div className="flex gap-3 animate-fade-in-up">
      <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-blue-500 to-blue-600 flex items-center justify-center shrink-0 mt-0.5 shadow-md shadow-blue-500/20">
        <Bot className="w-4.5 h-4.5 text-white" />
      </div>
      <div className="flex-1 min-w-0">
        <div className="bg-white rounded-2xl rounded-tl-md px-4 py-3 shadow-sm border border-border/50 max-w-2xl">
          {isHtmlContent ? (
            <SafeAuthForm form={authForm as SafeAuthFormModel} onFormSubmit={onFormSubmit} />
          ) : isSavingMessage ? (
            <div className="px-5 py-4">
              <div className="flex items-center gap-2">
                <span className="text-sm text-text-secondary">正在保存</span>
                <div className="flex gap-1 ml-1">
                  <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
                  <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
                  <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
                </div>
              </div>
              <p className="text-xs text-text-muted mt-1">请稍候，正在处理您的请求</p>
            </div>
          ) : (
          <div className="message-content text-sm text-text-primary leading-relaxed">
            <MarkdownMessageContent
              content={displayContent}
              isStreaming={isStreaming}
              hideTableToolbar={hideTableToolbar}
            />
          </div>
          )}
        </div>
        {hasAttachments && (
          <div className="flex flex-col items-start gap-2 mt-2">
            {message.attachments!.map((att, i) => (
              <FileAttachmentCard key={`${att.path || att.name}-${i}`} attachment={att} />
            ))}
          </div>
        )}
        <p className="text-xs text-text-muted mt-1.5 ml-1">
          {formatTime(message.timestamp)}
        </p>
      </div>
    </div>
  );
}

/** 用户消息 */
function UserMessage({ message }: { message: Message }) {
  const hasAttachments = message.attachments && message.attachments.length > 0;

  return (
    <div className="flex gap-3 justify-end animate-fade-in-up">
      <div className="flex-1 min-w-0 flex flex-col items-end">
        <div className="bg-gradient-to-r from-blue-500 to-blue-600 rounded-2xl rounded-tr-md px-4 py-3 shadow-md shadow-blue-500/20 max-w-2xl">
          <p className="text-sm text-white leading-relaxed whitespace-pre-wrap">
            {message.content}
          </p>
        </div>
        {/* 文件附件卡片 - 在气泡外面，文字之后 */}
        {hasAttachments && (
          <div className="flex flex-col items-end gap-2 mt-2">
            {message.attachments!.map((att, i) => (
              <FileAttachmentCard key={i} attachment={att} />
            ))}
          </div>
        )}
        <p className="text-xs text-text-muted mt-1.5 mr-1">
          {formatTime(message.timestamp)}
        </p>
      </div>
      <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-blue-500 to-blue-600 flex items-center justify-center shrink-0 mt-0.5 shadow-md shadow-blue-500/20">
        <User className="w-4.5 h-4.5 text-white" />
      </div>
    </div>
  );
}

export default function MessageBubble({ message, onFormSubmit, isStreaming }: MessageBubbleProps) {
  if (message.role === 'system' && message.trace) {
    if (message.trace.traceType !== 'stage') {
      return null;
    }
    return <TraceMessage message={message} />;
  }
  if (message.role === 'system' && message.action) {
    return <SystemActionMessage message={message} />;
  }
  if (message.role === 'assistant') {
    return <AssistantMessage message={message} onFormSubmit={onFormSubmit} isStreaming={isStreaming} />;
  }
  return <UserMessage message={message} />;
}

/** 加载指示器 */
export function LoadingIndicator() {
  const [startedAt] = useState(() => new Date());
  const elapsedSeconds = useElapsedSeconds(startedAt);

  return (
    <div className="flex gap-3 animate-fade-in-up">
      <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-blue-100 to-blue-200 flex items-center justify-center shrink-0 mt-0.5">
        <Bot className="w-4.5 h-4.5 text-blue-600" />
      </div>
      <div className="bg-white rounded-2xl rounded-tl-md px-5 py-4 shadow-sm border border-border/50">
        <div className="flex items-center gap-2">
          <span className="text-sm text-text-secondary">AI 处理中</span>
          <div className="flex gap-1 ml-1">
            <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
            <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
            <span className="loading-dot w-1.5 h-1.5 bg-blue-500 rounded-full inline-block" />
          </div>
          <span className="text-xs text-text-muted tabular-nums">
            {formatElapsedSeconds(elapsedSeconds)}
          </span>
        </div>
      </div>
    </div>
  );
}
