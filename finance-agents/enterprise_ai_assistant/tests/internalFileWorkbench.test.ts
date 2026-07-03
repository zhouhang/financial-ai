import { access, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import request from 'supertest';
import { describe, expect, it } from 'vitest';

import { createInternalServer, type InternalServerDeps } from '../src/internalServer.js';
import { hashDownloadToken } from '../src/artifacts/downloadTokens.js';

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

function makeDeps(workDir: string, artifactRepository?: FakeArtifactRepository): InternalServerDeps {
  return {
    verifySessionToken: async (input: { sessionId: string; token: string }) =>
      input.token === 'good-token'
        ? { id: input.sessionId, companyId: 'company-1', workDir }
        : null,
    queryGateway: {
      async runReadonlyQuery(): Promise<never> {
        throw new Error('not used');
      },
    },
    fileWorkbench: {
      artifactRoot: `${workDir}-artifacts`,
      downloadTokenTtlHours: 24,
      publicBaseUrl: '/api/enterprise-ai',
    },
    artifactRepository: artifactRepository as never,
  };
}

describe('internal file workbench endpoints', () => {
  it('rejects file workbench calls with invalid session token', async () => {
    const app = createInternalServer(makeDeps('/tmp/unused'));

    for (const path of [
      '/internal/files/export-rows',
      '/internal/files/inspect',
      '/internal/files/fill-xlsx-template-basic',
      '/internal/artifacts/register',
    ]) {
      const response = await request(app)
        .post(path)
        .set('authorization', 'Bearer bad-token')
        .send({
          session_id: 'session-1',
          format: 'csv',
          filename: 'a.csv',
          rows: [],
          template_relative_path: 'inputs/t.xlsx',
          placeholders: {},
          run_id: 'run-1',
          relative_output_path: 'a.csv',
          output_kind: 'query_export',
        });
      expect(response.status, path).toBe(401);
    }
  });

  it('ignores body work_dir and writes into the session workDir', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-export-'));
    const maliciousDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-malicious-'));
    try {
      await mkdir(join(workDir, 'outputs'), { recursive: true });
      const app = createInternalServer(makeDeps(workDir));

      const response = await request(app)
        .post('/internal/files/export-rows')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          work_dir: maliciousDir,
          format: 'csv',
          filename: 'report.csv',
          description: '口径说明',
          rows: [{ 店铺: 'A', 金额: 100 }],
        });

      expect(response.status).toBe(200);
      expect(response.body.output.relativePath).toBe('report.csv');
      await expect(readFile(join(workDir, 'outputs', 'report.csv'), 'utf-8')).resolves.toContain('店铺');
      await expect(access(join(maliciousDir, 'outputs', 'report.csv'))).rejects.toThrow();
    } finally {
      await rm(workDir, { force: true, recursive: true });
      await rm(maliciousDir, { force: true, recursive: true });
    }
  });

  it('returns the manifest for the session workDir on inspect', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-inspect-'));
    try {
      await mkdir(join(workDir, 'tools'), { recursive: true });
      await writeFile(
        join(workDir, 'tools', 'file_manifest.json'),
        JSON.stringify({ version: 1, files: [{ fileId: 'file-1' }] }),
        'utf-8',
      );
      const app = createInternalServer(makeDeps(workDir));

      const response = await request(app)
        .post('/internal/files/inspect')
        .set('authorization', 'Bearer good-token')
        .send({ session_id: 'session-1' });

      expect(response.status).toBe(200);
      expect(response.body.manifest.files[0].fileId).toBe('file-1');
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });

  it('fills templates under inputs and rejects escaping template paths', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-fill-'));
    try {
      await mkdir(join(workDir, 'inputs'), { recursive: true });
      await mkdir(join(workDir, 'outputs'), { recursive: true });
      const workbook = new ExcelJS.Workbook();
      workbook.addWorksheet('账单').getCell('A1').value = '{{month}}';
      await workbook.xlsx.writeFile(join(workDir, 'inputs', 'template.xlsx'));
      const app = createInternalServer(makeDeps(workDir));

      const ok = await request(app)
        .post('/internal/files/fill-xlsx-template-basic')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          template_relative_path: 'inputs/template.xlsx',
          filename: 'filled.xlsx',
          placeholders: { month: '2026-06' },
        });
      expect(ok.status).toBe(200);
      expect(ok.body.output.relativePath).toBe('filled.xlsx');

      const escape = await request(app)
        .post('/internal/files/fill-xlsx-template-basic')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          template_relative_path: '../../../etc/passwd',
          filename: 'filled.xlsx',
          placeholders: {},
        });
      expect(escape.status).toBe(400);
      expect(escape.body.error).toContain('invalid template path');
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });

  it('registers outputs as artifacts with prefixed download urls', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-register-'));
    try {
      await mkdir(join(workDir, 'outputs'), { recursive: true });
      await writeFile(join(workDir, 'outputs', 'report.csv'), 'a,b\n1,2\n', 'utf-8');
      const repository = new FakeArtifactRepository();
      const app = createInternalServer(makeDeps(workDir, repository));

      const response = await request(app)
        .post('/internal/artifacts/register')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          run_id: 'run-1',
          relative_output_path: 'report.csv',
          output_kind: 'query_export',
        });

      expect(response.status).toBe(200);
      expect(response.body.artifact).toMatchObject({
        artifact_id: 'artifact-1',
        filename: 'report.csv',
        content_type: 'text/csv',
        size_bytes: 8,
      });
      expect(response.body.artifact.download_url).toMatch(
        /^\/api\/enterprise-ai\/artifacts\/download\//,
      );
      const token = String(response.body.artifact.download_url).split('/').at(-1) || '';
      expect((repository.recorded[1] as { tokenHash: string }).tokenHash).toBe(
        hashDownloadToken(token),
      );
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });

  it('returns 503 for register when artifact persistence is not wired', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-register-off-'));
    try {
      const deps = makeDeps(workDir);
      delete (deps as { artifactRepository?: unknown }).artifactRepository;
      const app = createInternalServer(deps);

      const response = await request(app)
        .post('/internal/artifacts/register')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          run_id: 'run-1',
          relative_output_path: 'report.csv',
          output_kind: 'query_export',
        });

      expect(response.status).toBe(503);
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });
});
