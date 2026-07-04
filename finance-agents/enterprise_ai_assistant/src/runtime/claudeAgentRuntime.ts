import { readFile } from 'node:fs/promises';
import path from 'node:path';

import type { AppConfig } from '../config.js';
import { canReadWorkspacePath, canWriteWorkspacePath } from '../file-workbench/pathPolicy.js';
import { ENTERPRISE_AI_SYSTEM_PROMPT } from '../prompts/systemPrompt.js';
import type { AgentRuntime, RuntimeEvent, RuntimeRequest } from './types.js';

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
    const result = await (query as ClaudeAgentQuery)({
      prompt: await buildAgentPrompt(request),
      options: {
        cwd: request.workDir,
        model: request.model,
        resume: request.providerSessionId || undefined,
        maxTurns: this.config.maxTurns,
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
        env: buildClaudeAgentEnvironment(this.config, request),
      },
    });

    let hasAssistantText = false;

    for await (const event of toAsyncIterable(result)) {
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
  }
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
    if (isAllowedAnalysisCommand(command)) {
      return { behavior: 'allow', updatedInput: input };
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
  if (type === 'result' || type === 'done') {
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

function isAllowedAnalysisCommand(command: string): boolean {
  if (!command || command.includes('\n') || command.includes('\r')) {
    return false;
  }
  if (hasShellControlSyntax(command)) {
    return false;
  }

  return [
    /^node\s+tools\/query\.mjs(?:\s+[\s\S]+)?$/,
    /^node\s+tools\/file_workbench\.mjs(?:\s+[\s\S]+)?$/,
    /^node\s+scripts\/[A-Za-z0-9._/-]+(?:\s+[\s\S]+)?$/,
    /^python3?\s+scripts\/[A-Za-z0-9._/-]+(?:\s+[\s\S]+)?$/,
    /^mkdir\s+-p\s+(?:results|scripts|outputs)(?:\/[A-Za-z0-9._/-]+)?$/,
    /^ls(?:\s+(?:-la|-l|-a|\.|results|scripts|inputs|outputs|tools))*$/,
  ].some((pattern) => pattern.test(command));
}

function hasShellControlSyntax(command: string): boolean {
  let quote: '"' | "'" | null = null;
  for (let index = 0; index < command.length; index += 1) {
    const char = command[index];
    const next = command[index + 1];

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
    if (char === '$' && next === '(') {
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
