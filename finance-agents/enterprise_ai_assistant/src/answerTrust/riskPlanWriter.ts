import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';

import type { SessionWorkspace } from '../sessions/workspace.js';
import type { AnswerRiskPlan } from './types.js';

export async function writeRiskPlanFile(input: {
  workspace: SessionWorkspace;
  riskPlan: AnswerRiskPlan;
}): Promise<void> {
  await Promise.all([
    writeFile(
      join(input.workspace.workDir, 'risk_plan.json'),
      JSON.stringify(input.riskPlan, null, 2),
      'utf-8',
    ),
    writeFile(
      join(input.workspace.workDir, 'analysis_scope.json'),
      JSON.stringify(input.riskPlan.analysisScope, null, 2),
      'utf-8',
    ),
  ]);
}

export function renderRiskPlanContext(riskPlan: AnswerRiskPlan | null | undefined): string {
  if (!riskPlan) {
    return [
      '# Answer Trust Plan',
      '',
      '- Risk: low',
      '- Verification: not required unless the answer discovers a cross-source mismatch.',
    ].join('\n');
  }

  return [
    '# Answer Trust Plan',
    '',
    `- Risk: ${riskPlan.riskLevel}`,
    `- Topic: ${riskPlan.topic}`,
    `- Default date basis: ${riskPlan.defaultDateBasis}`,
    `- Date range: ${riskPlan.analysisScope.dateRange ? `${riskPlan.analysisScope.dateRange.start} to ${riskPlan.analysisScope.dateRange.endExclusive}` : 'not bounded'}`,
    `- Scope confidence: ${riskPlan.analysisScope.scopeConfidence}`,
    `- Shop filter: ${riskPlan.analysisScope.shopFilter?.shopName || 'none'}`,
    `- Required checks: ${riskPlan.requiredChecks.length ? riskPlan.requiredChecks.join(', ') : 'none'}`,
    `- Reasons: ${riskPlan.reasons.join('; ') || 'none'}`,
    '',
    'For high-risk questions, avoid presenting a single definitive number when automatic checks report a material mismatch or missing inputs.',
  ].join('\n');
}
