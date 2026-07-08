import { describe, expect, it, vi } from 'vitest';

import {
  ClaudeAgentRuntime,
  buildClaudeAgentEnvironment,
  decideClaudeAgentToolPermission,
  isRecoverableProviderSessionError,
  normalizeSdkEvents,
} from '../src/runtime/claudeAgentRuntime.js';
import { loadConfig } from '../src/config.js';
import type { RuntimeEvent, RuntimeRequest } from '../src/runtime/types.js';

vi.mock('@anthropic-ai/claude-agent-sdk', () => ({
  query: vi.fn(),
}));

describe('normalizeSdkEvents', () => {
  it('extracts text from Claude Agent assistant message content', () => {
    const events = normalizeSdkEvents({
      type: 'assistant',
      message: {
        role: 'assistant',
        content: [
          { type: 'thinking', text: 'internal plan' },
          { type: 'text', text: '一共有 5 个数据集。' },
        ],
      },
    });

    expect(events).toEqual([{ type: 'assistant_delta', text: '一共有 5 个数据集。' }]);
  });

  it('emits audit trace events for tool calls without exposing hidden thinking', () => {
    const events = normalizeSdkEvents({
      type: 'assistant',
      message: {
        role: 'assistant',
        content: [
          { type: 'thinking', text: 'private chain of thought' },
          {
            type: 'tool_use',
            id: 'toolu-1',
            name: 'Bash',
            input: {
              command: 'node tools/query.mjs --sql "select count(*) from enterprise_ai.data_source_datasets"',
            },
          },
          { type: 'text', text: '我会先查数据集数量。' },
        ],
      },
    });

    expect(events).toEqual([
      expect.objectContaining({
        type: 'trace',
        trace: expect.objectContaining({
          traceType: 'tool_call',
          status: 'running',
          toolName: 'Bash',
          title: '执行命令',
          detail: 'node tools/query.mjs --sql "select count(*) from enterprise_ai.data_source_datasets"',
        }),
      }),
      { type: 'assistant_delta', text: '我会先查数据集数量。' },
    ]);
    expect(JSON.stringify(events)).not.toContain('private chain of thought');
  });

  it('emits audit trace events for tool results', () => {
    const events = normalizeSdkEvents({
      type: 'user',
      message: {
        role: 'user',
        content: [
          {
            type: 'tool_result',
            tool_use_id: 'toolu-1',
            content: 'count\n5',
            is_error: false,
          },
        ],
      },
    });

    expect(events).toEqual([
      expect.objectContaining({
        type: 'trace',
        trace: expect.objectContaining({
          traceType: 'tool_result',
          status: 'completed',
          title: '工具返回结果',
          detail: 'count\n5',
        }),
      }),
    ]);
  });

  it('marks safety policy tool rejections as blocked instead of failed', () => {
    const events = normalizeSdkEvents({
      type: 'user',
      message: {
        role: 'user',
        content: [
          {
            type: 'tool_result',
            tool_use_id: 'toolu-1',
            content: 'Exit code 1 当前查询超出企业 AI 助手允许的只读数据范围',
            is_error: true,
          },
        ],
      },
    });

    expect(events).toEqual([
      expect.objectContaining({
        type: 'trace',
        trace: expect.objectContaining({
          traceType: 'tool_result',
          status: 'blocked',
          title: 'Tool blocked',
          detail: 'Exit code 1 当前查询超出企业 AI 助手允许的只读数据范围',
        }),
      }),
    ]);
  });

  it('emits result text before the done event when the SDK returns final text', () => {
    const events = normalizeSdkEvents({
      type: 'result',
      session_id: 'provider-session-1',
      result: '最终答案',
    });

    expect(events).toEqual([
      { type: 'assistant_delta', text: '最终答案' },
      { type: 'done', providerSessionId: 'provider-session-1' },
    ]);
  });

  it('maps SDK error results to runtime errors', () => {
    const events = normalizeSdkEvents({
      type: 'result',
      subtype: 'error_during_execution',
      is_error: true,
      errors: ['No conversation found with session ID: provider-session-1'],
    });

    expect(events).toEqual([
      {
        type: 'error',
        error: {
          code: 'error_during_execution',
          message: 'No conversation found with session ID: provider-session-1',
        },
      },
    ]);
  });
});

describe('isRecoverableProviderSessionError', () => {
  it('detects stale Claude Code resume sessions', () => {
    expect(
      isRecoverableProviderSessionError(
        new Error('Claude Code returned an error result: No conversation found with session ID: abc'),
      ),
    ).toBe(true);
    expect(isRecoverableProviderSessionError(new Error('other failure'))).toBe(false);
  });
});

describe('decideClaudeAgentToolPermission', () => {
  it('allows the query helper and analysis scripts but denies arbitrary bash', async () => {
    await expect(
      decideClaudeAgentToolPermission('Bash', {
        command: 'node tools/query.mjs --sql "select count(*) from enterprise_ai.data_source_datasets"',
      }, '/tmp/tally-work'),
    ).resolves.toMatchObject({
      behavior: 'allow',
      updatedInput: {
        command: 'node tools/query.mjs --sql "select count(*) from enterprise_ai.data_source_datasets"',
      },
    });

    await expect(
      decideClaudeAgentToolPermission('Bash', {
        command: 'python scripts/analyze.py',
      }, '/tmp/tally-work'),
    ).resolves.toMatchObject({
      behavior: 'allow',
      updatedInput: {
        command: 'env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u ENTERPRISE_AI_SESSION_TOKEN python scripts/analyze.py',
      },
    });

    await expect(
      decideClaudeAgentToolPermission('Bash', {
        command: 'node scripts/analyze.mjs --input results/data.json',
      }, '/tmp/tally-work'),
    ).resolves.toMatchObject({
      behavior: 'allow',
      updatedInput: {
        command: 'env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u ENTERPRISE_AI_SESSION_TOKEN node scripts/analyze.mjs --input results/data.json',
      },
    });

    await expect(
      decideClaudeAgentToolPermission('Bash', {
        command: 'curl https://example.com',
      }, '/tmp/tally-work'),
    ).resolves.toMatchObject({ behavior: 'deny' });
  });

  it('only allows file reads and writes inside the session workspace', async () => {
    await expect(
      decideClaudeAgentToolPermission('Write', {
        file_path: '/tmp/tally-work/results/answer.json',
      }, '/tmp/tally-work'),
    ).resolves.toMatchObject({ behavior: 'allow' });

    await expect(
      decideClaudeAgentToolPermission('Read', {
        file_path: '/tmp/other/.env',
      }, '/tmp/tally-work'),
    ).resolves.toMatchObject({ behavior: 'deny' });
  });

  it('restricts reads and writes to file workbench directories', async () => {
    await expect(
      decideClaudeAgentToolPermission('Read', {
        file_path: '/tmp/work/inputs/source.csv',
      }, '/tmp/work'),
    ).resolves.toMatchObject({ behavior: 'allow' });

    await expect(
      decideClaudeAgentToolPermission('Write', {
        file_path: '/tmp/work/outputs/report.xlsx',
      }, '/tmp/work'),
    ).resolves.toMatchObject({ behavior: 'allow' });

    await expect(
      decideClaudeAgentToolPermission('Write', {
        file_path: '/tmp/work/inputs/source.csv',
      }, '/tmp/work'),
    ).resolves.toMatchObject({ behavior: 'deny' });

    await expect(
      decideClaudeAgentToolPermission('Write', {
        file_path: '/tmp/work/context.md',
      }, '/tmp/work'),
    ).resolves.toMatchObject({ behavior: 'deny' });
  });

  it('allows file workbench helper commands', async () => {
    await expect(
      decideClaudeAgentToolPermission('Bash', {
        command: 'node tools/file_workbench.mjs inspect-files',
      }, '/tmp/work'),
    ).resolves.toMatchObject({ behavior: 'allow' });

    await expect(
      decideClaudeAgentToolPermission('Bash', {
        command: 'ls inputs outputs results scripts',
      }, '/tmp/work'),
    ).resolves.toMatchObject({ behavior: 'allow' });

    await expect(
      decideClaudeAgentToolPermission('Bash', {
        command: 'node tools/other_tool.mjs',
      }, '/tmp/work'),
    ).resolves.toMatchObject({ behavior: 'deny' });
  });

  it('allows only scoped reconciliation helper commands', async () => {
    for (const command of [
      'node tools/recon.mjs list-schemes',
      'node tools/recon.mjs check-readiness {"scheme_code":"pdd","date_range":{"start":"2026-06-10","end_exclusive":"2026-06-11"}}',
      'node tools/recon.mjs run-scheme {"scheme_code":"pdd","date_range":{"start":"2026-06-10","end_exclusive":"2026-06-11"}}',
      'node tools/recon.mjs get-run {"run_id":"run-1"}',
    ]) {
      await expect(
        decideClaudeAgentToolPermission('Bash', { command }, '/tmp/work'),
      ).resolves.toMatchObject({
        behavior: 'allow',
        updatedInput: { command },
      });
    }

    await expect(
      decideClaudeAgentToolPermission('Bash', {
        command: 'node tools/recon.mjs arbitrary-command',
      }, '/tmp/work'),
    ).resolves.toMatchObject({ behavior: 'deny' });
  });

  it('denies shell metacharacter injection after approved helper prefixes', async () => {
    for (const command of [
      'node tools/query.mjs "SELECT 1"; env',
      'node tools/query.mjs "$ANTHROPIC_API_KEY"',
      'node tools/file_workbench.mjs inspect-files && env',
      'node tools/recon.mjs list-schemes && env',
      'node tools/recon.mjs list-schemes ${ENTERPRISE_AI_SESSION_TOKEN}',
      'node scripts/analyze.py | env',
      'python scripts/analyze.py $(env)',
      'mkdir -p results; env',
    ]) {
      await expect(
        decideClaudeAgentToolPermission('Bash', { command }, '/tmp/work'),
      ).resolves.toMatchObject({ behavior: 'deny' });
    }
  });
});

describe('buildClaudeAgentEnvironment', () => {
  it('passes PATH to the Claude Code subprocess so local tools can run', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      ENTERPRISE_AI_API_KEY: 'test-key',
    });

    const env = buildClaudeAgentEnvironment(config, {
      sessionId: 'session-1',
      companyId: 'company-1',
      userId: 'user-1',
      prompt: 'hi',
      model: 'deepseek-v4-pro',
      homeDir: '/tmp/home',
      workDir: '/tmp/work',
      env: { ENTERPRISE_AI_SESSION_TOKEN: 'session-token' },
    });

    expect(env.PATH).toBeTruthy();
  });
});

describe('ClaudeAgentRuntime.run resume fallback', () => {
  const config = loadConfig({
    JWT_SECRET: 'secret',
    ENTERPRISE_AI_RUNTIME: 'mock',
    ENTERPRISE_AI_API_KEY: 'test-key',
  });

  function baseRequest(overrides: Partial<RuntimeRequest> = {}): RuntimeRequest {
    return {
      sessionId: 'session-1',
      companyId: 'company-1',
      userId: 'user-1',
      prompt: '6月',
      model: 'deepseek-v4-pro',
      homeDir: '/tmp/enterprise-ai-runtime-test/home',
      workDir: '/tmp/enterprise-ai-runtime-test/work',
      env: {},
      ...overrides,
    };
  }

  async function collectEvents(request: RuntimeRequest): Promise<RuntimeEvent[]> {
    const runtime = new ClaudeAgentRuntime(config);
    const events: RuntimeEvent[] = [];
    for await (const event of runtime.run(request)) {
      events.push(event);
    }
    return events;
  }

  it('injects DB conversation history and drops resume when the provider session is gone', async () => {
    const sdk = await import('@anthropic-ai/claude-agent-sdk');
    const fakeQuery = sdk.query as unknown as ReturnType<typeof vi.fn>;
    const capturedCalls: Array<{ resume: unknown; prompt: string }> = [];

    fakeQuery.mockImplementation((input: { prompt: string; options: { resume?: string } }) => {
      capturedCalls.push({ resume: input.options.resume, prompt: input.prompt });
      if (capturedCalls.length === 1) {
        return (async function* () {
          yield {
            type: 'result',
            subtype: 'error_during_execution',
            is_error: true,
            session_id: 'dead-id',
            errors: ['No conversation found with session ID: dead-id'],
          };
        })();
      }
      return (async function* () {
        yield {
          type: 'result',
          session_id: 'new-session-id',
          result: '最终答案',
        };
      })();
    });

    const request = baseRequest({
      providerSessionId: 'dead-id',
      prompt: '6月',
      conversationHistory: [
        { role: 'user', content: '按照文件模板，将万游店铺的数据填充进去' },
        { role: 'assistant', content: '请问需要填充哪个月份的数据？' },
      ],
    });

    const events = await collectEvents(request);

    expect(capturedCalls).toHaveLength(2);
    expect(capturedCalls[0].resume).toBe('dead-id');
    expect(capturedCalls[1].resume).toBeUndefined();
    expect(capturedCalls[1].prompt).toContain('按照文件模板，将万游店铺的数据填充进去');

    expect(events).toContainEqual({
      type: 'provider_session',
      providerSessionId: 'new-session-id',
    });
  });

  it('does not inject the history block when resume succeeds', async () => {
    const sdk = await import('@anthropic-ai/claude-agent-sdk');
    const fakeQuery = sdk.query as unknown as ReturnType<typeof vi.fn>;
    const capturedCalls: Array<{ resume: unknown; prompt: string }> = [];

    fakeQuery.mockImplementation((input: { prompt: string; options: { resume?: string } }) => {
      capturedCalls.push({ resume: input.options.resume, prompt: input.prompt });
      return (async function* () {
        yield {
          type: 'result',
          session_id: 'live-session-id',
          result: '最终答案',
        };
      })();
    });

    const request = baseRequest({
      providerSessionId: 'live-session-id',
      prompt: '6月',
      conversationHistory: [
        { role: 'user', content: '按照文件模板，将万游店铺的数据填充进去' },
        { role: 'assistant', content: '请问需要填充哪个月份的数据？' },
      ],
    });

    await collectEvents(request);

    expect(capturedCalls).toHaveLength(1);
    expect(capturedCalls[0].resume).toBe('live-session-id');
    expect(capturedCalls[0].prompt).not.toContain('此前对话');
    expect(capturedCalls[0].prompt).not.toContain('按照文件模板，将万游店铺的数据填充进去');
  });
});
