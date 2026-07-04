import { describe, expect, it } from 'vitest';

import {
  buildClaudeAgentEnvironment,
  decideClaudeAgentToolPermission,
  normalizeSdkEvents,
} from '../src/runtime/claudeAgentRuntime.js';
import { loadConfig } from '../src/config.js';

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
    ).resolves.toMatchObject({ behavior: 'allow' });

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

  it('denies shell metacharacter injection after approved helper prefixes', async () => {
    for (const command of [
      'node tools/query.mjs "SELECT 1"; env',
      'node tools/file_workbench.mjs inspect-files && env',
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
