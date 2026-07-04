import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { writeRiskPlanFile, renderRiskPlanContext } from '../src/answerTrust/riskPlanWriter.js';
import { buildWorkspacePaths, ensureWorkspace } from '../src/sessions/workspace.js';
import type { AnswerRiskPlan } from '../src/answerTrust/types.js';

const riskPlan: AnswerRiskPlan = {
  riskLevel: 'high',
  topic: 'reconciliation',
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
  reasons: ['问题包含差异校验意图'],
};

describe('risk plan writer', () => {
  it('writes risk_plan.json and renders compact context', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-risk-plan-'));
    try {
      const workspace = buildWorkspacePaths({
        workRoot: root,
        companyId: 'company-1',
        sessionId: 'session-1',
      });
      await ensureWorkspace(workspace);

      await writeRiskPlanFile({ workspace, riskPlan });

      const raw = await readFile(join(workspace.workDir, 'risk_plan.json'), 'utf-8');
      const scopeRaw = await readFile(join(workspace.workDir, 'analysis_scope.json'), 'utf-8');
      expect(JSON.parse(raw)).toMatchObject({ riskLevel: 'high', topic: 'reconciliation' });
      expect(JSON.parse(scopeRaw)).toMatchObject({ scopeConfidence: 'explicit' });
      expect(renderRiskPlanContext(riskPlan)).toContain('Answer Trust Plan');
      expect(renderRiskPlanContext(riskPlan)).toContain('high');
      expect(renderRiskPlanContext(riskPlan)).toContain('order_revenue_anchor');
      expect(renderRiskPlanContext(riskPlan)).toContain('2026-06-01');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
