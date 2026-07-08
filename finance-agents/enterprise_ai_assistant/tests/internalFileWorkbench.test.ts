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
      '/internal/files/read-rows',
      '/internal/files/fill-xlsx-template-basic',
      '/internal/files/fill-xlsx-template-plan',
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
          relative_path: 'inputs/source.xlsx',
          template_relative_path: 'inputs/t.xlsx',
          placeholders: {},
          plan_version: 1,
          risk_level: 'low',
          requires_confirmation: false,
          target: {
            template_relative_path: 'inputs/t.xlsx',
            output_filename: 'a.xlsx',
          },
          operations: [{
            type: 'fill_cells',
            sheet_name: 'Sheet1',
            cells: [{ address: 'A1', value: 'x' }],
          }],
          audit: {
            source_summary: 'source',
            date_range: 'unknown',
            shop_scope: 'unknown',
            basis: 'test',
            missing_inputs: [],
          },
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

  it('fills structured xlsx templates from a validated plan', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-fill-plan-'));
    try {
      await mkdir(join(workDir, 'inputs'), { recursive: true });
      await mkdir(join(workDir, 'outputs'), { recursive: true });
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.mergeCells('A1:D1');
      sheet.getCell('A1').value = '店铺经营账单';
      sheet.getRow(3).values = ['店铺', '账单日期', '订单数', '金额'];
      sheet.getRow(4).height = 22;
      sheet.getRow(5).height = 22;
      sheet.getCell('D7').value = { formula: 'SUM(D4:D6)' };
      await workbook.xlsx.writeFile(join(workDir, 'inputs', 'template.xlsx'));
      const app = createInternalServer(makeDeps(workDir));

      const response = await request(app)
        .post('/internal/files/fill-xlsx-template-plan')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          plan_version: 1,
          risk_level: 'low',
          requires_confirmation: false,
          target: {
            template_relative_path: 'inputs/template.xlsx',
            output_filename: 'filled.xlsx',
          },
          operations: [{
            type: 'append_rows',
            sheet_name: '账单',
            start_row: 4,
            style_source_row: 4,
            mappings: [
              { target_header: '店铺', source_key: 'shop_name' },
              { target_header: '账单日期', source_key: 'biz_date' },
              { target_header: '订单数', source_key: 'order_count' },
              { target_header: '金额', source_key: 'amount' },
            ],
            rows: [
              { shop_name: '万游', biz_date: '2026-07-01', order_count: 3, amount: 100 },
              { shop_name: '万游', biz_date: '2026-07-02', order_count: 2, amount: 80 },
            ],
          }],
          audit: {
            source_summary: '万游店铺经营数据',
            date_range: '2026-07-01 至 2026-07-02',
            shop_scope: '万游',
            basis: '按账单模板字段整理',
            missing_inputs: [],
          },
        });

      expect(response.status).toBe(200);
      expect(response.body.output).toMatchObject({
        relativePath: 'filled.xlsx',
        rowCount: 2,
      });
      const filled = new ExcelJS.Workbook();
      await filled.xlsx.readFile(join(workDir, 'outputs', 'filled.xlsx'));
      expect(filled.getWorksheet('账单')?.getCell('A4').value).toBe('万游');
      expect(filled.getWorksheet('账单')?.getCell('D5').value).toBe(80);
      expect(filled.getWorksheet('账单')?.getCell('D7').value).toMatchObject({
        formula: 'SUM(D4:D6)',
      });
      expect(filled.getWorksheet('AI填充说明')?.getCell('B2').value).toBe('万游店铺经营数据');
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });

  it('reads rows from uploaded xlsx files for template preparation', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-read-rows-'));
    try {
      await mkdir(join(workDir, 'inputs'), { recursive: true });
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('源数据');
      sheet.getRow(2).values = ['店铺', '金额'];
      sheet.getRow(3).values = ['万游', 100];
      sheet.getRow(4).values = ['万游', 80];
      await workbook.xlsx.writeFile(join(workDir, 'inputs', 'source.xlsx'));
      const app = createInternalServer(makeDeps(workDir));

      const response = await request(app)
        .post('/internal/files/read-rows')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          relative_path: 'inputs/source.xlsx',
          sheet_name: '源数据',
        });

      expect(response.status).toBe(200);
      expect(response.body.result).toMatchObject({
        sheetName: '源数据',
        columns: ['店铺', '金额'],
        rowCount: 2,
        truncated: false,
      });
      expect(response.body.result.rows[0]).toEqual({ 店铺: '万游', 金额: 100 });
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
