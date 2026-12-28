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
        riskPlan: {
          riskLevel: 'medium',
          topic: 'revenue',
          defaultDateBasis: 'settlement',
          analysisScope: {
            dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
            dateBasis: 'settlement',
            scopeConfidence: 'explicit',
            shopFilter: null,
            notes: [],
          },
          requiredChecks: ['order_revenue_anchor', 'bill_revenue_anchor'],
          diffPolicy: { greenAbs: 10, greenRate: 0.0005, redAbs: 500, redRate: 0.005 },
          reasons: ['测试收入问题'],
        },
      });

      const context = await readFile(join(workspace.workDir, 'context.md'), 'utf-8');
      const queryTool = await readFile(join(workspace.workDir, 'tools', 'query.mjs'), 'utf-8');
      const question = await readFile(join(workspace.workDir, 'question.md'), 'utf-8');
      const riskPlan = await readFile(join(workspace.workDir, 'risk_plan.json'), 'utf-8');
      const analysisScope = await readFile(join(workspace.workDir, 'analysis_scope.json'), 'utf-8');

      expect(context).toContain('Tally Enterprise AI Context');
      expect(context).toContain('enterprise_ai.recon_period_rollup');
      expect(context).toContain('Readonly View Schema');
      expect(context).toContain('browser_collection_records` do not have `dataset_name');
      expect(context).toContain('JOIN enterprise_ai.data_source_datasets');
      expect(context).toContain("payload->>'买家实付金额'");
      expect(context).toContain('Final answers must include');
      expect(context).toContain('Answer Trust Plan');
      expect(queryTool).toContain('ENTERPRISE_AI_INTERNAL_URL');
      expect(queryTool).toContain('/internal/query');
      expect(queryTool).toContain("args[0] === '--sql'");
      expect(queryTool).toContain('process.argv.slice(2)');
      expect(question).toContain('这个月利润多少？');
      expect(riskPlan).toContain('"riskLevel"');
      expect(analysisScope).toContain('"scopeConfidence"');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('writes file workbench helper instructions and tool wrapper', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-file-context-'));
    try {
      const workspace = buildWorkspacePaths({
        workRoot: root,
        companyId: 'company-1',
        sessionId: 'session-1',
      });

      await ensureWorkspace(workspace);
      await writeSessionContext({
        workspace,
        question: '导出Excel',
        internalUrl: 'http://127.0.0.1:8201',
      });

      const context = await readFile(join(workspace.workDir, 'context.md'), 'utf-8');
      const fileTool = await readFile(join(workspace.workDir, 'tools', 'file_workbench.mjs'), 'utf-8');
      const manifest = await readFile(join(workspace.workDir, 'tools', 'file_manifest.json'), 'utf-8');

      expect(context).toContain('File Workbench');
      expect(context).toContain('preserve the uploaded workbook layout');
      expect(context).toContain('export-rows scripts/export_rows.json');
      expect(context).toContain('previewRows');
      expect(context).toContain('fill-template-plan');
      expect(fileTool).toContain('/internal/files/export-rows');
      expect(fileTool).toContain("command === 'export-rows'");
      expect(fileTool).toContain('/internal/files/read-rows');
      expect(fileTool).toContain('/internal/files/fill-xlsx-template-plan');
      expect(fileTool).toContain('/internal/artifacts/register');
      expect(fileTool).not.toContain('work_dir');
      expect(JSON.parse(manifest)).toEqual({ version: 1, files: [] });

      // 二次写 context 不能清掉已有 manifest。
      const { writeFile: writeFs } = await import('node:fs/promises');
      await writeFs(
        join(workspace.workDir, 'tools', 'file_manifest.json'),
        JSON.stringify({ version: 1, files: [{ fileId: 'file-1' }] }),
        'utf-8',
      );
      await writeSessionContext({
        workspace,
        question: '再问一个问题',
        internalUrl: 'http://127.0.0.1:8201',
      });
      const preserved = await readFile(join(workspace.workDir, 'tools', 'file_manifest.json'), 'utf-8');
      expect(JSON.parse(preserved).files).toHaveLength(1);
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
