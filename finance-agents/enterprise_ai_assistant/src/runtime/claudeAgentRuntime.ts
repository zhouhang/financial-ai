import { readFile } from 'node:fs/promises';
import path from 'node:path';

import type { AppConfig } from '../config.js';
import { canReadWorkspacePath, canWriteWorkspacePath } from '../file-workbench/pathPolicy.js';
import { ENTERPRISE_AI_SYSTEM_PROMPT } from '../prompts/systemPrompt.js';
import type {
  AgentRuntime,
  RuntimeEvent,
  RuntimeRequest,
  RuntimeTraceEvent,
  RuntimeTraceStatus,
} from './types.js';

type ClaudeAgentQuery = (input: unknown) => unknown;

export class ClaudeAgentRuntime implements AgentRuntime {
  constructor(private readonly config: AppConfig) {}

  async *run(request: RuntimeRequest): AsyncIterable<RuntimeEvent> {
    const packageName = '@anthropic-ai/claude-agent-sdk';
    const sdk = await import(packageName);
    const query = (sdk as { query?: unknown }).query;
    if (typeof query !== 'function') {
      throw new Error('@anthropic-ai/claude-agent-sdk query export is unavailable');
    }

    const startedAt = Date.now();
    let prompt = await buildAgentPrompt(request);
    let hasAssistantText = false;
    let resume = request.providerSessionId || undefined;
    let retriedWithoutResume = false;
    let emittedProviderSessionId: string | undefined;

    while (true) {
      try {
        for await (const event of toAsyncIterable(runClaudeAgentQuery(
          query as ClaudeAgentQuery,
          request,
          prompt,
          this.config,
          resume,
        ))) {
          if ((Date.now() - startedAt) / 1000 > this.config.timeoutSeconds) {
            yield {
              type: 'error',
              error: {
                code: 'runtime_timeout',
                message: 'Claude Agent runtime timed out',
              },
            };
            return;
          }

          const sdkErrorMessage = sdkErrorMessageFromEvent(event);
          if (
            resume &&
            !hasAssistantText &&
            isRecoverableProviderSessionError(sdkErrorMessage)
          ) {
            throw new RecoverableProviderSessionError(sdkErrorMessage);
          }

          // Provider session id 尽早持久化：不等 done 事件（可能因超时/失败永远
          // 不会出现），只要任意 SDK 事件（init/system/result...）带上了 session
          // id 就立刻归一化推流一次，server.ts 收到即写 DB。降级重试产生的新会话
          // id 同样走这条路径。
          const eventProviderSessionId = extractProviderSessionIdFromEvent(event);
          if (eventProviderSessionId && eventProviderSessionId !== emittedProviderSessionId) {
            emittedProviderSessionId = eventProviderSessionId;
            yield { type: 'provider_session', providerSessionId: eventProviderSessionId };
          }

          yield { type: 'raw', raw: event };
          const normalizedEvents = normalizeSdkEvents(event, {
            includeResultText: !hasAssistantText,
          });
          for (const normalized of normalizedEvents) {
            if (normalized.type === 'assistant_delta' && normalized.text?.trim()) {
              hasAssistantText = true;
            }
            yield normalized;
          }
        }
        return;
      } catch (error) {
        if (
          resume &&
          !hasAssistantText &&
          !retriedWithoutResume &&
          isRecoverableProviderSessionError(error)
        ) {
          retriedWithoutResume = true;
          resume = undefined;
          // Resume 失败降级为全新对话：SDK 侧磁盘对话记忆已丢失，prompt 只剩
          // 当轮问题会导致失忆。用 DB 里的对话历史重建 prompt 延续任务意图。
          prompt = buildResumeFallbackPrompt(request.conversationHistory, prompt);
          continue;
        }
        throw error;
      }
    }
  }
}

const RESUME_FALLBACK_HISTORY_HEADER =
  '# 此前对话（会话恢复失败，以下为历史记录，请延续其中的任务意图）';
const RESUME_FALLBACK_CURRENT_MESSAGE_HEADER = '# 当前用户消息';

function buildResumeFallbackPrompt(
  history: RuntimeRequest['conversationHistory'],
  originalPrompt: string,
): string {
  if (!history || history.length === 0) {
    return originalPrompt;
  }
  const historyLines = history.map(
    (message) => `[${message.role === 'user' ? '用户' : '助手'}] ${message.content}`,
  );
  const historyBlock = [
    RESUME_FALLBACK_HISTORY_HEADER,
    ...historyLines,
    RESUME_FALLBACK_CURRENT_MESSAGE_HEADER,
  ].join('\n');
  return `${historyBlock}\n\n${originalPrompt}`;
}

function extractProviderSessionIdFromEvent(event: unknown): string {
  if (!isRecord(event)) {
    return '';
  }
  return asString(event.session_id || event.sessionId || event.providerSessionId);
}

function runClaudeAgentQuery(
  query: ClaudeAgentQuery,
  request: RuntimeRequest,
  prompt: string,
  config: AppConfig,
  resume: string | undefined,
): unknown {
  return query({
    prompt,
    options: {
      cwd: request.workDir,
      model: request.model,
      resume,
      maxTurns: config.maxTurns,
      tools: ['Read', 'Write', 'Bash'],
      settingSources: [],
      permissionMode: 'default',
      canUseTool: (toolName: string, input: Record<string, unknown>) =>
        decideClaudeAgentToolPermission(toolName, input, request.workDir),
      systemPrompt: {
        type: 'preset',
        preset: 'claude_code',
        append: ENTERPRISE_AI_SYSTEM_PROMPT,
      },
      env: buildClaudeAgentEnvironment(config, request),
    },
  });
}

async function buildAgentPrompt(request: RuntimeRequest): Promise<string> {
  const [contextMd, questionMd] = await Promise.all([
    readTextIfExists(path.join(request.workDir, 'context.md')),
    readTextIfExists(path.join(request.workDir, 'question.md')),
  ]);
  const question = questionMd || `# User Question\n\n${request.prompt.trim()}\n`;

  return [
    ENTERPRISE_AI_SYSTEM_PROMPT,
    contextMd,
    question,
    [
      '执行要求：',
      '1. 先读取 context.md 和 tools/query.mjs。',
      '2. 大表必须优先 SQL 聚合，避免把明细全量拉到本地。',
      '3. 关键数字写入 results/，最终答案直接呈现结论和数字，并说明口径和缺失数据。',
      '4. 执行中给用户看的具体进展用「过程：」开头；最终回复用「最终答案：」开头。',
      '5. 简单 SQL 直接运行 node tools/query.mjs "<SQL>"；复杂分析脚本写入 scripts/ 后只能运行 node scripts/* 或 python scripts/*。',
    ].join('\n'),
  ].filter(Boolean).join('\n\n');
}

type ClaudeAgentPermissionDecision =
  | { behavior: 'allow'; updatedInput?: Record<string, unknown> }
  | { behavior: 'deny'; message: string; interrupt?: boolean };

export async function decideClaudeAgentToolPermission(
  toolName: string,
  input: Record<string, unknown>,
  workDir: string,
): Promise<ClaudeAgentPermissionDecision> {
  if (toolName === 'Read') {
    const filePath = asString(input.file_path || input.filePath || input.path);
    if (filePath && canReadWorkspacePath(workDir, filePath)) {
      return { behavior: 'allow', updatedInput: input };
    }
    return deny('只能读取当前会话工作目录中的上下文、工具、输入文件和结果文件。');
  }

  if (toolName === 'Write') {
    const filePath = asString(input.file_path || input.filePath || input.path);
    if (filePath && canWriteWorkspacePath(workDir, filePath)) {
      return { behavior: 'allow', updatedInput: input };
    }
    return deny('只能写入当前会话工作目录中的 scripts、results 和 outputs。');
  }

  if (toolName === 'Bash') {
    const command = asString(input.command).trim();
    const allowedCommand = getAllowedAnalysisCommand(command);
    if (allowedCommand) {
      return { behavior: 'allow', updatedInput: { ...input, command: allowedCommand } };
    }
    return deny('只允许运行查询工具和 scripts/ 下的临时分析脚本。');
  }

  return deny(`不允许使用 ${toolName} 工具。`);
}

export function buildClaudeAgentEnvironment(
  config: AppConfig,
  request: RuntimeRequest,
): Record<string, string> {
  return {
    ANTHROPIC_BASE_URL: config.providerBaseUrl,
    ANTHROPIC_API_KEY: config.apiKey,
    ANTHROPIC_AUTH_TOKEN: config.apiKey,
    ANTHROPIC_MODEL: config.model,
    ANTHROPIC_DEFAULT_OPUS_MODEL: config.defaultOpusModel,
    ANTHROPIC_DEFAULT_SONNET_MODEL: config.defaultSonnetModel,
    ANTHROPIC_DEFAULT_HAIKU_MODEL: config.defaultHaikuModel,
    CLAUDE_CODE_SUBAGENT_MODEL: config.subagentModel,
    CLAUDE_CODE_EFFORT_LEVEL: config.effortLevel,
    HOME: request.homeDir,
    PATH: process.env.PATH || '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin',
    SHELL: process.env.SHELL || '/bin/sh',
    ENTERPRISE_AI_INTERNAL_URL: config.internalUrl,
    ENTERPRISE_AI_SESSION_ID: request.sessionId,
    ENTERPRISE_AI_RUN_ID: request.runId || '',
    ENTERPRISE_AI_SESSION_TOKEN: request.env.ENTERPRISE_AI_SESSION_TOKEN || '',
  };
}

interface NormalizeSdkEventsOptions {
  includeResultText?: boolean;
}

export function normalizeSdkEvents(
  event: unknown,
  options: NormalizeSdkEventsOptions = {},
): RuntimeEvent[] {
  if (!isRecord(event)) {
    return [];
  }

  const includeResultText = options.includeResultText ?? true;
  const type = typeof event.type === 'string' ? event.type : '';
  if (type === 'assistant_delta' && typeof event.text === 'string') {
    return [{ type: 'assistant_delta', text: event.text }];
  }
  if (type === 'assistant') {
    const events = extractAssistantTraceEvents(event);
    const text = extractText(event);
    if (text) {
      events.push({ type: 'assistant_delta', text });
    }
    return events;
  }
  if (type === 'user') {
    const events = extractUserTraceEvents(event);
    const text = extractText(event);
    if (text) {
      events.push({ type: 'assistant_delta', text });
    }
    return events;
  }
  if (type === 'tool_progress') {
    const toolName = asString(event.tool_name);
    const elapsedSeconds = Number(event.elapsed_time_seconds || 0);
    return [{
      type: 'trace',
      trace: {
        traceType: 'tool_progress',
        title: `${toolName || '工具'}运行中`,
        detail: elapsedSeconds > 0 ? `已运行 ${elapsedSeconds.toFixed(1)} 秒` : '',
        status: 'running',
        toolName,
        metadata: {
          tool_use_id: asString(event.tool_use_id),
          task_id: asString(event.task_id),
        },
      },
    }];
  }
  if (type === 'tool_use_summary') {
    return [{
      type: 'trace',
      trace: {
        traceType: 'tool_result',
        title: '工具调用摘要',
        detail: truncateTraceDetail(redactTraceDetail(asString(event.summary))),
        status: 'completed',
        metadata: {
          preceding_tool_use_ids: Array.isArray(event.preceding_tool_use_ids)
            ? event.preceding_tool_use_ids.filter((item): item is string => typeof item === 'string')
            : [],
        },
      },
    }];
  }
  if (type === 'system' && event.subtype === 'api_retry') {
    return [{
      type: 'trace',
      trace: {
        traceType: 'error',
        title: 'API 请求重试',
        detail: `第 ${String(event.attempt || '')}/${String(event.max_retries || '')} 次重试`,
        status: 'running',
        metadata: {
          retry_delay_ms: Number(event.retry_delay_ms || 0),
          error_status: event.error_status ?? null,
          error: asString(event.error),
        },
      },
    }];
  }
  if (type === 'result' || type === 'done') {
    if (event.is_error === true || event.isError === true) {
      return [{
        type: 'error',
        error: {
          code: asString(event.subtype) || 'runtime_failed',
          message: sdkErrorMessageFromEvent(event) || 'Claude Agent runtime failed',
        },
      }];
    }
    const events: RuntimeEvent[] = [];
    const resultText = includeResultText ? asString(event.result) : '';
    if (resultText) {
      events.push({ type: 'assistant_delta', text: resultText });
    }
    events.push({
      type: 'done',
      providerSessionId: asString(event.session_id || event.sessionId || event.providerSessionId),
    });
    return events;
  }
  if (type === 'error') {
    return [{
      type: 'error',
      error: {
        code: asString(event.code) || 'runtime_failed',
        message: asString(event.message) || 'Claude Agent runtime failed',
      },
    }];
  }

  const text = extractText(event);
  if (text) {
    return [{ type: 'assistant_delta', text }];
  }

  return [];
}

class RecoverableProviderSessionError extends Error {
  constructor(message: string) {
    super(message || 'Claude Agent provider session is no longer available');
    this.name = 'RecoverableProviderSessionError';
  }
}

export function isRecoverableProviderSessionError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : asString(error);
  return /No conversation found with session ID/i.test(message);
}

function sdkErrorMessageFromEvent(event: unknown): string {
  if (!isRecord(event)) {
    return '';
  }
  const errors = Array.isArray(event.errors)
    ? event.errors.filter((item): item is string => typeof item === 'string')
    : [];
  return [
    ...errors,
    asString(event.error),
    asString(event.message),
    asString(event.result),
  ].filter(Boolean).join('; ');
}

function extractAssistantTraceEvents(event: Record<string, unknown>): RuntimeEvent[] {
  return contentBlocks(event).flatMap((block) => {
    if (!isRecord(block) || block.type !== 'tool_use') {
      return [];
    }
    const toolName = asString(block.name);
    const input = isRecord(block.input) ? block.input : {};
    const trace: RuntimeTraceEvent = {
      traceType: 'tool_call',
      title: titleForToolCall(toolName),
      detail: detailForToolCall(toolName, input),
      status: 'running',
      toolName,
      metadata: {
        tool_use_id: asString(block.id),
      },
    };
    return [{ type: 'trace', trace }];
  });
}

function extractUserTraceEvents(event: Record<string, unknown>): RuntimeEvent[] {
  return contentBlocks(event).flatMap((block) => {
    if (!isRecord(block) || block.type !== 'tool_result') {
      return [];
    }
    const isError = block.is_error === true || block.isError === true;
    const detail = truncateTraceDetail(redactTraceDetail(blockText(block.content)));
    const status = statusForToolResult(isError, detail);
    const trace: RuntimeTraceEvent = {
      traceType: 'tool_result',
      title: titleForToolResult(status),
      detail,
      status,
      metadata: {
        tool_use_id: asString(block.tool_use_id || block.toolUseId),
      },
    };
    return [{ type: 'trace', trace }];
  });
}

function statusForToolResult(isError: boolean, detail: string): RuntimeTraceStatus {
  if (!isError) {
    return 'completed';
  }
  return isSafetyPolicyRejection(detail) ? 'blocked' : 'failed';
}

function titleForToolResult(status: RuntimeTraceStatus): string {
  if (status === 'blocked') {
    return 'Tool blocked';
  }
  if (status === 'failed') {
    return '工具调用失败';
  }
  return '工具返回结果';
}

function isSafetyPolicyRejection(detail: string): boolean {
  return [
    '当前查询超出企业 AI 助手允许的只读数据范围',
    '只允许运行查询工具和 scripts/ 下的临时分析脚本',
    '只能读取当前会话工作目录',
    '只能写入当前会话工作目录',
    '不允许使用',
    'permission denied',
    'policy denied',
  ].some((marker) => detail.toLowerCase().includes(marker.toLowerCase()));
}

function contentBlocks(event: Record<string, unknown>): unknown[] {
  const message = isRecord(event.message) ? event.message : event;
  return Array.isArray(message.content) ? message.content : [];
}

function titleForToolCall(toolName: string): string {
  const normalized = toolName.toLowerCase();
  if (normalized === 'bash') return '执行命令';
  if (normalized === 'read') return '读取文件';
  if (normalized === 'write') return '写入文件';
  return toolName ? `调用工具 ${toolName}` : '调用工具';
}

function detailForToolCall(toolName: string, input: Record<string, unknown>): string {
  const normalized = toolName.toLowerCase();
  if (normalized === 'bash') {
    return truncateTraceDetail(redactTraceDetail(asString(input.command)));
  }
  const filePath = asString(input.file_path || input.filePath || input.path);
  if (filePath) {
    return truncateTraceDetail(redactTraceDetail(filePath));
  }
  return truncateTraceDetail(redactTraceDetail(JSON.stringify(input)));
}

function blockText(value: unknown): string {
  if (typeof value === 'string') {
    return value;
  }
  if (!Array.isArray(value)) {
    return '';
  }
  return value
    .map((item) => {
      if (typeof item === 'string') return item;
      if (!isRecord(item)) return '';
      if (item.type === 'text') return asString(item.text);
      return '';
    })
    .filter(Boolean)
    .join('\n');
}

function redactTraceDetail(value: string): string {
  return value
    .replace(/(bearer\s+)[A-Za-z0-9._~+/=-]+/gi, '$1[redacted]')
    .replace(/([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|KEY)[A-Z0-9_]*=)[^\s]+/gi, '$1[redacted]');
}

function truncateTraceDetail(value: string): string {
  const normalized = value.trim();
  if (normalized.length <= 2000) {
    return normalized;
  }
  return `${normalized.slice(0, 2000)}\n...`;
}

async function* toAsyncIterable(value: unknown): AsyncIterable<unknown> {
  const awaited = await value;
  if (isAsyncIterable(awaited)) {
    yield* awaited;
    return;
  }
  if (isIterable(awaited)) {
    yield* awaited;
  }
}

function isAsyncIterable(value: unknown): value is AsyncIterable<unknown> {
  return typeof value === 'object' && value !== null && Symbol.asyncIterator in value;
}

function isIterable(value: unknown): value is Iterable<unknown> {
  return typeof value === 'object' && value !== null && Symbol.iterator in value;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function deny(message: string): ClaudeAgentPermissionDecision {
  return { behavior: 'deny', message, interrupt: false };
}

const SCRUB_SCRIPT_ENV_PREFIX =
  'env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u ENTERPRISE_AI_SESSION_TOKEN';

function getAllowedAnalysisCommand(command: string): string | undefined {
  if (!command || command.includes('\n') || command.includes('\r')) {
    return undefined;
  }
  if (hasShellControlSyntax(command)) {
    return undefined;
  }

  if (/^node\s+scripts\/[A-Za-z0-9._/-]+(?:\s+[\s\S]+)?$/.test(command)) {
    return `${SCRUB_SCRIPT_ENV_PREFIX} ${command}`;
  }
  if (/^python3?\s+scripts\/[A-Za-z0-9._/-]+(?:\s+[\s\S]+)?$/.test(command)) {
    return `${SCRUB_SCRIPT_ENV_PREFIX} ${command}`;
  }

  const allowedAsIs = [
    /^node\s+tools\/query\.mjs(?:\s+[\s\S]+)?$/,
    /^node\s+tools\/file_workbench\.mjs(?:\s+[\s\S]+)?$/,
    /^node\s+tools\/recon\.mjs\s+(?:list-schemes|check-readiness|run-scheme|get-run)(?:\s+[\s\S]+)?$/,
    /^mkdir\s+-p\s+(?:results|scripts|outputs)(?:\/[A-Za-z0-9._/-]+)?$/,
    /^ls(?:\s+(?:-la|-l|-a|\.|results|scripts|inputs|outputs|tools))*$/,
  ].some((pattern) => pattern.test(command));
  return allowedAsIs ? command : undefined;
}

function hasShellControlSyntax(command: string): boolean {
  let quote: '"' | "'" | null = null;
  for (let index = 0; index < command.length; index += 1) {
    const char = command[index];

    if (char === '\\') {
      index += 1;
      continue;
    }
    if (char === "'" || char === '"') {
      quote = quote === char ? null : quote || char;
      continue;
    }
    if (char === '`') {
      return true;
    }
    if (char === '$' && quote !== "'") {
      return true;
    }
    if (!quote && [';', '|', '&', '<', '>'].includes(char)) {
      return true;
    }
  }
  return quote !== null;
}

function extractText(event: Record<string, unknown>): string {
  if (typeof event.text === 'string') {
    return event.text;
  }
  if (typeof event.message === 'string') {
    return event.message;
  }
  if (isRecord(event.delta) && typeof event.delta.text === 'string') {
    return event.delta.text;
  }

  const message = isRecord(event.message) ? event.message : event;
  if (typeof message.content === 'string') {
    return message.content;
  }
  if (Array.isArray(message.content)) {
    return message.content
      .map((block) => {
        if (!isRecord(block) || block.type !== 'text') {
          return '';
        }
        return asString(block.text);
      })
      .filter(Boolean)
      .join('');
  }
  return '';
}

async function readTextIfExists(filePath: string): Promise<string> {
  try {
    return await readFile(filePath, 'utf-8');
  } catch {
    return '';
  }
}
