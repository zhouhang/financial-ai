import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';

import type { ArtifactRepository } from '../artifacts/artifactRepository.js';
import type { SessionWorkspace } from '../sessions/workspace.js';
import type { TrustReport } from './types.js';

export async function writeTrustArtifacts(input: {
  workspace: SessionWorkspace;
  report: TrustReport;
  artifactRepository?: ArtifactRepository;
  sessionId?: string;
  runId?: string;
}): Promise<void> {
  const reportPath = join(input.workspace.workDir, 'trust_report.json');
  await writeFile(reportPath, JSON.stringify(input.report, null, 2), 'utf-8');
  await record(input, 'trust_report.json', input.report.status, { kind: 'trust_report' });

  await Promise.all(input.report.anchors.map(async (anchor) => {
    const filename = `anchor_${anchor.id}.json`;
    await writeFile(join(input.workspace.workDir, filename), JSON.stringify(anchor, null, 2), 'utf-8');
    await record(input, filename, `${anchor.label}: ${anchor.amount ?? 'unavailable'}`, {
      kind: 'anchor_result',
      check: anchor.check,
      status: anchor.status,
    });
  }));
}

async function record(
  input: {
    workspace: SessionWorkspace;
    artifactRepository?: ArtifactRepository;
    sessionId?: string;
    runId?: string;
  },
  filename: string,
  preview: string,
  metadata: Record<string, unknown>,
): Promise<void> {
  if (!input.artifactRepository || !input.sessionId || !input.runId) return;
  await input.artifactRepository.recordArtifact({
    sessionId: input.sessionId,
    runId: input.runId,
    artifactType: 'result_json',
    storageRef: join(input.workspace.workDir, filename),
    contentPreview: preview,
    metadata,
  });
}
