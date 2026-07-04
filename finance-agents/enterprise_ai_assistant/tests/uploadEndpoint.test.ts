import { mkdtemp, readdir, readFile, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import jwt from 'jsonwebtoken';
import request from 'supertest';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createServer } from '../src/server.js';
import { createMockRuntime } from '../src/runtime/mockRuntime.js';
import { InMemoryRuntimeSessionStore } from '../src/runtime/sessionStore.js';

describe('enterprise AI upload endpoint', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('uploads a csv into the current chat session and returns manifest preview', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-upload-'));
    const uploadFile = join(root, 'orders.csv');
    await writeFile(uploadFile, '订单号,金额\nA1,10\n', 'utf-8');
    try {
      const app = createServer({
        config: {
          jwtSecret: 'secret',
          model: 'deepseek-v4-pro',
          workRoot: root,
          uploadMaxBytes: 20 * 1024 * 1024,
          storageBackend: 'oss',
          ossBucket: 'finance-oss',
          ossEndpoint: 'https://oss-cn-hangzhou.aliyuncs.com',
          ossAccessKeyId: 'ak',
          ossAccessKeySecret: 'sk',
          ossPrefix: 'financial-ai/prod',
        },
        runtime: createMockRuntime(),
        sessionStore: new InMemoryRuntimeSessionStore(),
      });
      const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

      const response = await request(app)
        .post('/uploads')
        .set('authorization', `Bearer ${token}`)
        .field('chatSessionId', 'chat-1')
        .attach('file', uploadFile);

      expect(response.status).toBe(200);
      expect(response.body.file).toMatchObject({
        originalFilename: 'orders.csv',
        roleHint: 'source',
      });
      expect(response.body.file.relativePath).toMatch(/^inputs\//);
      expect(response.body.file.sheets[0].headers).toEqual(['订单号', '金额']);
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('rejects disallowed file extensions server-side', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-upload-bad-'));
    const uploadFile = join(root, 'malware.exe');
    await writeFile(uploadFile, 'MZ...', 'utf-8');
    try {
      const app = createServer({
        config: {
          jwtSecret: 'secret',
          workRoot: root,
        },
        runtime: createMockRuntime(),
        sessionStore: new InMemoryRuntimeSessionStore(),
        logger: { info: () => {}, warn: () => {}, error: () => {} },
      });
      const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

      const response = await request(app)
        .post('/uploads')
        .set('authorization', `Bearer ${token}`)
        .field('chatSessionId', 'chat-1')
        .attach('file', uploadFile);

      expect(response.status).toBe(400);
      expect(response.body.error).toContain('csv');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('requires a chat session id', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-upload-nosession-'));
    const uploadFile = join(root, 'orders.csv');
    await writeFile(uploadFile, 'a,b\n1,2\n', 'utf-8');
    try {
      const app = createServer({
        config: { jwtSecret: 'secret', workRoot: root },
        runtime: createMockRuntime(),
        sessionStore: new InMemoryRuntimeSessionStore(),
      });
      const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

      const response = await request(app)
        .post('/uploads')
        .set('authorization', `Bearer ${token}`)
        .attach('file', uploadFile);

      expect(response.status).toBe(400);
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('reuses existing OSS upload attachments by materializing them into the session workspace', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-oss-attachment-'));
    const fetchMock = vi.fn(async () =>
      new Response('订单号,金额\nA1,10\n', {
        status: 200,
        headers: { 'content-type': 'text/csv' },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    try {
      const sessionStore = new InMemoryRuntimeSessionStore();
      const recordedUploads: Record<string, unknown>[] = [];
      const app = createServer({
        config: {
          jwtSecret: 'secret',
          model: 'deepseek-v4-pro',
          workRoot: root,
          uploadMaxBytes: 20 * 1024 * 1024,
          storageBackend: 'oss',
          ossBucket: 'finance-oss',
          ossEndpoint: 'https://oss-cn-hangzhou.aliyuncs.com',
          ossAccessKeyId: 'ak',
          ossAccessKeySecret: 'sk',
          ossPrefix: 'financial-ai/prod',
        },
        runtime: createMockRuntime({ answer: '最终答案：已读取附件。' }),
        sessionStore,
        uploadedFileRepository: {
          async recordUploadedFile(input) {
            recordedUploads.push(input);
            return 'uploaded-file-1';
          },
        },
        storageObjectRepository: {
          async getByLogicalPath(logicalPath) {
            expect(logicalPath).toBe('/uploads/oss/company-1/2026/07/04/orders.csv');
            return {
              logicalPath,
              companyId: 'company-1',
              storageProvider: 'oss',
              storageBucket: 'finance-oss',
              storageKey: 'financial-ai/prod/uploads/company-1/2026/07/04/orders.csv',
              storageUri: 'oss://finance-oss/financial-ai/prod/uploads/company-1/2026/07/04/orders.csv',
              localPath: '',
              originalFilename: 'orders.csv',
              contentType: 'text/csv',
              sizeBytes: 20,
              checksum: '',
            };
          },
        },
      });
      const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

      const response = await request(app)
        .post('/chat/stream')
        .set('authorization', `Bearer ${token}`)
        .send({
          chatSessionId: 'chat-1',
          message: '处理这个账单',
          attachments: [{
            name: 'orders.csv',
            path: '/uploads/oss/company-1/2026/07/04/orders.csv',
            size: 20,
          }],
        });

      expect(response.status).toBe(200);
      expect(fetchMock).toHaveBeenCalledWith(
        'https://finance-oss.oss-cn-hangzhou.aliyuncs.com/financial-ai/prod/uploads/company-1/2026/07/04/orders.csv',
        expect.objectContaining({
          method: 'GET',
          headers: expect.objectContaining({
            Authorization: expect.stringMatching(/^OSS ak:/),
          }),
        }),
      );

      const manifestPath = await findFile(root, 'file_manifest.json');
      const manifest = JSON.parse(await readFile(manifestPath, 'utf-8'));
      expect(manifest.files[0]).toMatchObject({
        originalFilename: 'orders.csv',
        sourceLogicalPath: '/uploads/oss/company-1/2026/07/04/orders.csv',
        roleHint: 'source',
      });
      expect(manifest.files[0].sheets[0].headers).toEqual(['订单号', '金额']);
      expect(recordedUploads[0]).toMatchObject({
        sessionId: expect.any(String),
        companyId: 'company-1',
        ownerUserId: 'user-1',
        file: expect.objectContaining({
          sourceLogicalPath: '/uploads/oss/company-1/2026/07/04/orders.csv',
        }),
      });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});

async function findFile(root: string, filename: string): Promise<string> {
  for (const entry of await readdir(root, { withFileTypes: true })) {
    const entryPath = join(root, entry.name);
    if (entry.isFile() && entry.name === filename) {
      return entryPath;
    }
    if (entry.isDirectory()) {
      try {
        return await findFile(entryPath, filename);
      } catch {
        // Continue searching siblings.
      }
    }
  }
  throw new Error(`file not found: ${filename}`);
}
