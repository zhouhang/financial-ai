import { mkdir, writeFile } from 'node:fs/promises';
import { join, normalize } from 'node:path';

export interface SessionWorkspace {
  homeDir: string;
  workDir: string;
  scriptsDir: string;
  resultsDir: string;
  tracesDir: string;
  inputsDir: string;
  outputsDir: string;
}

export function buildWorkspacePaths(input: {
  workRoot: string;
  companyId: string;
  sessionId: string;
}): SessionWorkspace {
  const sessionRoot = normalize(join(input.workRoot, input.companyId, input.sessionId));
  const workDir = join(sessionRoot, 'work');
  return {
    homeDir: join(sessionRoot, 'home'),
    workDir,
    scriptsDir: join(workDir, 'scripts'),
    resultsDir: join(workDir, 'results'),
    tracesDir: join(workDir, 'traces'),
    inputsDir: join(workDir, 'inputs'),
    outputsDir: join(workDir, 'outputs'),
  };
}

export async function ensureWorkspace(workspace: SessionWorkspace): Promise<void> {
  await Promise.all([
    mkdir(workspace.homeDir, { recursive: true }),
    mkdir(workspace.workDir, { recursive: true }),
    mkdir(workspace.scriptsDir, { recursive: true }),
    mkdir(workspace.resultsDir, { recursive: true }),
    mkdir(workspace.tracesDir, { recursive: true }),
    mkdir(workspace.inputsDir, { recursive: true }),
    mkdir(workspace.outputsDir, { recursive: true }),
    mkdir(join(workspace.workDir, 'tools'), { recursive: true }),
  ]);
  await Promise.all([
    writeFile(join(workspace.inputsDir, '.keep'), '', { flag: 'a' }),
    writeFile(join(workspace.outputsDir, '.keep'), '', { flag: 'a' }),
  ]);
}
