import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import { describe, expect, it } from 'vitest';

import { buildWorkspacePaths, ensureWorkspace } from '../src/sessions/workspace.js';
import { writeSessionContext } from '../src/sessions/contextWriter.js';

describe('session workspace', () => {
  it('builds paths scoped by company and session', () => {
    const workspace = buildWorkspacePaths({
      workRoot: '/var/lib/tally/enterprise-ai',
      companyId: 'company-1',
      sessionId: 'session-1',
    });

    expect(workspace.homeDir).toBe('/var/lib/tally/enterprise-ai/company-1/session-1/home');
    expect(workspace.workDir).toBe('/var/lib/tally/enterprise-ai/company-1/session-1/work');
    expect(workspace.scriptsDir).toBe(
      '/var/lib/tally/enterprise-ai/company-1/session-1/work/scripts',
    );
    expect(workspace.resultsDir).toBe(
      '/var/lib/tally/enterprise-ai/company-1/session-1/work/results',
    );
    expect(workspace.tracesDir).toBe('/var/lib/tally/enterprise-ai/company-1/session-1/work/traces');
    expect(workspace.inputsDir).toBe('/var/lib/tally/enterprise-ai/company-1/session-1/work/inputs');
    expect(workspace.outputsDir).toBe(
      '/var/lib/tally/enterprise-ai/company-1/session-1/work/outputs',
    );
  });

  it('creates input and output directories for file workbench runs', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-file-workbench-'));
    try {
      const workspace = buildWorkspacePaths({
        workRoot: root,
        companyId: 'company-1',
        sessionId: 'session-1',
      });

      await ensureWorkspace(workspace);

      await expect(readFile(join(workspace.inputsDir, '.keep'), 'utf-8')).resolves.toBe('');
      await expect(readFile(join(workspace.outputsDir, '.keep'), 'utf-8')).resolves.toBe('');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('creates workspace directories and context files', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-workspace-'));
    try {
      const workspace = buildWorkspacePaths({
        workRoot: root,
        companyId: 'company-1',
        sessionId: 'session-1',
      });

      await ensureWorkspace(workspace);
      await writeSessionContext({
        workspace,
        question: '这个月利润多少？',
        internalUrl: 'http://127.0.0.1:8201',
      });

      const context = await readFile(join(workspace.workDir, 'context.md'), 'utf-8');
      const queryTool = await readFile(join(workspace.workDir, 'tools', 'query.mjs'), 'utf-8');
      const question = await readFile(join(workspace.workDir, 'question.md'), 'utf-8');

      expect(context).toContain('Tally Enterprise AI Context');
      expect(context).toContain('enterprise_ai.recon_period_rollup');
      expect(context).toContain('Final answers must include');
      expect(queryTool).toContain('ENTERPRISE_AI_INTERNAL_URL');
      expect(queryTool).toContain('/internal/query');
      expect(queryTool).toContain('process.argv.slice(2)');
      expect(question).toContain('这个月利润多少？');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('writes company data context markdown and json into the session workspace', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-context-'));
    try {
      const workspace = buildWorkspacePaths({
        workRoot: root,
        companyId: 'company-1',
        sessionId: 'session-1',
      });

      await ensureWorkspace(workspace);
      await writeSessionContext({
        workspace,
        question: '这个月收入多少？',
        companyDataContext: {
          markdown: '# Company Data Context\n\n## 已发布数据集\n\n### 订单明细\n',
          json: {
            packType: 'company_data_context',
            companyId: 'company-1',
            generatedAt: '2026-07-03T04:00:00.000Z',
            sourceHash: 'hash-1',
            datasets: [],
            availableAnalysis: [],
            dataGaps: [],
            queryExamples: [],
          },
        },
      });

      const contextMd = await readFile(join(workspace.workDir, 'context.md'), 'utf-8');
      const packJson = await readFile(
        join(workspace.workDir, 'company_data_context.json'),
        'utf-8',
      );

      expect(contextMd).toContain('# Company Data Context');
      expect(contextMd).toContain('订单明细');
      expect(JSON.parse(packJson).packType).toBe('company_data_context');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
