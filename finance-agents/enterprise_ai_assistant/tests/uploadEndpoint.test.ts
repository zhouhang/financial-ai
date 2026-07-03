import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import jwt from 'jsonwebtoken';
import request from 'supertest';
import { describe, expect, it } from 'vitest';

import { createServer } from '../src/server.js';
import { createMockRuntime } from '../src/runtime/mockRuntime.js';
import { InMemoryRuntimeSessionStore } from '../src/runtime/sessionStore.js';

describe('enterprise AI upload endpoint', () => {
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
});
