import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import { describe, expect, it } from 'vitest';

import { registerGeneratedArtifact } from '../src/file-workbench/artifactService.js';

class FakeArtifactRepository {
  public recorded: Record<string, unknown>[] = [];
  async recordArtifact(input: Record<string, unknown>) {
    this.recorded.push(input);
    return 'artifact-1';
  }
  async createDownloadToken(input: Record<string, unknown>) {
    this.recorded.push(input);
    return 'token-row-1';
  }
  async getArtifactByDownloadTokenHash() {
    return null;
  }
  async listFileArtifactsByRun() {
    return [];
  }
}

describe('file workbench artifact service', () => {
  it('copies an output file, records artifact metadata, and returns a download URL', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-artifacts-'));
    const workDir = join(root, 'work');
    const outputsDir = join(workDir, 'outputs');
    await mkdir(outputsDir, { recursive: true });
    await writeFile(join(outputsDir, 'report.csv'), 'a,b\n1,2\n', 'utf-8');

    try {
      const repository = new FakeArtifactRepository();
      const result = await registerGeneratedArtifact({
        workDir,
        artifactRoot: join(root, 'artifact-store'),
        repository: repository as never,
        sessionId: 'session-1',
        runId: 'run-1',
        relativeOutputPath: 'report.csv',
        outputKind: 'query_export',
        downloadTokenTtlHours: 24,
        publicBaseUrl: '/api/enterprise-ai',
      });

      expect(result.artifactId).toBe('artifact-1');
      expect(result.downloadUrl).toMatch(/^\/api\/enterprise-ai\/artifacts\/download\//);
      expect(result.expiresAt).toBeTruthy();
      expect(repository.recorded[0]).toMatchObject({
        sessionId: 'session-1',
        runId: 'run-1',
        artifactType: 'file',
        originalFilename: 'report.csv',
        contentType: 'text/csv',
        sizeBytes: 8,
      });
      expect(repository.recorded[1]).toMatchObject({ artifactId: 'artifact-1' });
      expect(String((repository.recorded[1] as { tokenHash: string }).tokenHash)).toMatch(/^sha256:/);
      await expect(readFile(result.storedPath, 'utf-8')).resolves.toBe('a,b\n1,2\n');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('rejects output paths that escape outputs/', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-artifacts-escape-'));
    try {
      await expect(
        registerGeneratedArtifact({
          workDir: join(root, 'work'),
          artifactRoot: join(root, 'artifact-store'),
          repository: new FakeArtifactRepository() as never,
          sessionId: 'session-1',
          runId: 'run-1',
          relativeOutputPath: '../secret.csv',
          outputKind: 'query_export',
          downloadTokenTtlHours: 24,
          publicBaseUrl: '/api/enterprise-ai',
        }),
      ).rejects.toThrow('invalid output path');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
