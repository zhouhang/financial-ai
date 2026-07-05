import express from 'express';
import { z } from 'zod';

import type { ArtifactRepository } from './artifacts/artifactRepository.js';
import { registerGeneratedArtifact } from './file-workbench/artifactService.js';
import {
  exportRowsToCsv,
  exportRowsToXlsx,
  fillXlsxTemplateBasic,
} from './file-workbench/exportTools.js';
import { readFileManifest } from './file-workbench/manifest.js';
import type { Logger } from './logger.js';

export interface InternalQueryResult {
  columns: string[];
  rows: Record<string, unknown>[];
  rowCount: number;
  truncated?: boolean;
}

export interface InternalQueryGateway {
  runReadonlyQuery(input: {
    companyId: string;
    sql: string;
    params?: unknown[];
    statementTimeoutMs?: number;
  }): Promise<InternalQueryResult>;
}

export interface InternalServerDeps {
  queryGateway: InternalQueryGateway;
  verifySessionToken(input: {
    sessionId: string;
    token: string;
  }): Promise<{ id: string; companyId: string; workDir: string } | null>;
  fileWorkbench?: {
    artifactRoot: string;
    downloadTokenTtlHours: number;
    publicBaseUrl: string;
  };
  artifactRepository?: ArtifactRepository;
  logger?: Logger;
}

const internalQuerySchema = z.object({
  session_id: z.string().min(1),
  sql: z.string().min(1),
  params: z.array(z.unknown()).optional(),
});

// 安全不变量：所有文件端点的 work_dir 一律来自 verifySessionToken 返回的
// 会话记录，绝不接受请求体里的路径（session token 就在 agent 进程环境里，
// body 路径等于 agent 可控 → 任意目录写/穿越读）。
const exportRowsSchema = z.object({
  session_id: z.string().min(1),
  format: z.enum(['csv', 'xlsx']),
  filename: z.string().min(1),
  description: z.string().optional().default(''),
  rows: z.array(z.record(z.string(), z.unknown())).max(100_000),
});

const inspectFilesSchema = z.object({
  session_id: z.string().min(1),
});

const fillTemplateSchema = z.object({
  session_id: z.string().min(1),
  template_relative_path: z.string().min(1),
  filename: z.string().min(1),
  placeholders: z.record(z.string(), z.union([z.string(), z.number()])),
  description: z.string().optional().default(''),
});

const registerArtifactSchema = z.object({
  session_id: z.string().min(1),
  run_id: z.string().min(1),
  relative_output_path: z.string().min(1),
  output_kind: z.enum([
    'query_export',
    'file_transform',
    'template_fill',
    'diff_output',
    'summary_output',
  ]),
});

export function createInternalServer(deps: InternalServerDeps): express.Express {
  const app = express();
  app.use(express.json({ limit: '30mb' }));

  async function authorize(
    req: express.Request,
    sessionId: string,
  ): Promise<{ id: string; companyId: string; workDir: string } | null> {
    const token = extractBearerToken(req.header('authorization'));
    if (!token) {
      return null;
    }
    return deps.verifySessionToken({ sessionId, token });
  }

  app.post('/internal/query', async (req, res) => {
    const parsed = internalQuerySchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({
        success: false,
        error: '当前查询请求格式不正确',
      });
      return;
    }

    const session = await authorize(req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({
        success: false,
        error: '企业 AI 助手查询会话已失效',
      });
      return;
    }

    try {
      const result = await deps.queryGateway.runReadonlyQuery({
        companyId: session.companyId,
        sql: parsed.data.sql,
        params: parsed.data.params || [],
      });
      res.json({ success: true, result });
    } catch (error) {
      deps.logger?.error('internal query failed', {
        sessionId: parsed.data.session_id,
        message: error instanceof Error ? error.message : String(error),
      });
      res.status(400).json({
        success: false,
        error: '当前查询超出企业 AI 助手允许的只读数据范围',
      });
    }
  });

  app.post('/internal/files/inspect', async (req, res) => {
    const parsed = inspectFilesSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '文件清单请求格式不正确' });
      return;
    }
    const session = await authorize(req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    const manifest = await readFileManifest(session.workDir);
    res.json({ success: true, manifest });
  });

  app.post('/internal/files/export-rows', async (req, res) => {
    const parsed = exportRowsSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '导出请求格式不正确' });
      return;
    }
    const session = await authorize(req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    try {
      const input = {
        workDir: session.workDir,
        filename: parsed.data.filename,
        description: parsed.data.description,
        rows: parsed.data.rows,
      };
      const output = parsed.data.format === 'csv'
        ? await exportRowsToCsv(input)
        : await exportRowsToXlsx(input);
      res.json({ success: true, output });
    } catch (error) {
      respondFileError(res, deps.logger, 'export rows failed', error);
    }
  });

  app.post('/internal/files/fill-xlsx-template-basic', async (req, res) => {
    const parsed = fillTemplateSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '模板填充请求格式不正确' });
      return;
    }
    const session = await authorize(req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    try {
      const output = await fillXlsxTemplateBasic({
        workDir: session.workDir,
        templateRelativePath: parsed.data.template_relative_path,
        filename: parsed.data.filename,
        placeholders: parsed.data.placeholders,
        description: parsed.data.description,
      });
      res.json({ success: true, output });
    } catch (error) {
      respondFileError(res, deps.logger, 'template fill failed', error);
    }
  });

  app.post('/internal/artifacts/register', async (req, res) => {
    const parsed = registerArtifactSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '产物注册请求格式不正确' });
      return;
    }
    const session = await authorize(req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    if (!deps.artifactRepository || !deps.fileWorkbench) {
      res.status(503).json({ success: false, error: '产物注册服务未启用' });
      return;
    }
    try {
      const artifact = await registerGeneratedArtifact({
        workDir: session.workDir,
        artifactRoot: deps.fileWorkbench.artifactRoot,
        repository: deps.artifactRepository,
        sessionId: session.id,
        runId: parsed.data.run_id,
        relativeOutputPath: parsed.data.relative_output_path,
        outputKind: parsed.data.output_kind,
        downloadTokenTtlHours: deps.fileWorkbench.downloadTokenTtlHours,
        publicBaseUrl: deps.fileWorkbench.publicBaseUrl,
      });
      res.json({
        success: true,
        artifact: {
          artifact_id: artifact.artifactId,
          filename: artifact.filename,
          content_type: artifact.contentType,
          size_bytes: artifact.sizeBytes,
          download_url: artifact.downloadUrl,
          expires_at: artifact.expiresAt,
        },
      });
    } catch (error) {
      respondFileError(res, deps.logger, 'artifact register failed', error);
    }
  });

  return app;
}

function respondFileError(
  res: express.Response,
  logger: Logger | undefined,
  context: string,
  error: unknown,
): void {
  const message = error instanceof Error ? error.message : String(error);
  logger?.error(context, { message });
  const clientSafe = /invalid (output|template) path|仅支持|not a file|no such file|ENOENT/i.test(message);
  res.status(clientSafe ? 400 : 500).json({
    success: false,
    error: clientSafe ? message : '文件工作台操作失败，请稍后重试',
  });
}

function extractBearerToken(header: string | undefined): string {
  const normalized = (header || '').trim();
  if (!normalized) {
    return '';
  }
  const [scheme, token] = normalized.split(/\s+/, 2);
  if (scheme?.toLowerCase() !== 'bearer') {
    return '';
  }
  return token || '';
}
