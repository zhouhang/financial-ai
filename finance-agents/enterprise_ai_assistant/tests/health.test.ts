import request from 'supertest';
import jwt from 'jsonwebtoken';
import { mkdir } from 'node:fs/promises';
import { describe, expect, it } from 'vitest';

import { createServer } from '../src/server.js';
import { createMockRuntime } from '../src/runtime/mockRuntime.js';
import type { RuntimeSessionRecord, RuntimeSessionStore } from '../src/runtime/sessionStore.js';
import type { AgentRuntime, RuntimeEvent, RuntimeRequest } from '../src/runtime/types.js';

describe('createServer', () => {
  it('serves the health endpoint', async () => {
    const app = createServer({
      config: {
        jwtSecret: 'secret',
      },
      runtime: createMockRuntime(),
    });

    const response = await request(app).get('/health');

    expect(response.status).toBe(200);
    expect(response.body).toEqual({
      success: true,
      service: 'enterprise_ai_assistant',
    });
  });

  it('serves readiness details and returns 503 when dependencies are not ready', async () => {
    const app = createServer({
      config: {
        jwtSecret: 'secret',
      },
      runtime: createMockRuntime(),
      getReadiness: async () => ({
        ready: false,
        checks: [{ name: 'readonly_database_boundary', ok: false }],
      }),
    });

    const response = await request(app).get('/ready');

    expect(response.status).toBe(503);
    expect(response.body).toEqual({
      success: false,
      ready: false,
      checks: [{ name: 'readonly_database_boundary', ok: false }],
    });
  });

  it('does not mount internal query on the browser-facing app', async () => {
    const app = createServer({
      config: {
        jwtSecret: 'secret',
      },
      runtime: createMockRuntime(),
    });

    const response = await request(app).post('/internal/query').send({
      session_id: 'session-1',
      sql: 'select 1',
    });

    expect(response.status).toBe(404);
  });

  it('can create the server with answer trust dependencies enabled', async () => {
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: createMockRuntime({ answer: '最终答案：本月收入 100 元。' }),
      sessionStore: new CapturingSessionStore(),
      answerTrustService: {
        evaluate: async (input) => ({
          status: 'green',
          verificationStatus: 'not_required',
          answerPolicy: 'pass',
          generatedAt: '2026-07-03T00:00:00.000Z',
          riskPlan: input.riskPlan,
          anchors: [],
          checks: [],
        }),
      },
    });

    const response = await request(app).get('/health');

    expect(response.status).toBe(200);
  });

  it('streams chat events and persists user and assistant messages through the session store', async () => {
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: createMockRuntime({ answer: '模拟回答' }),
      sessionStore,
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-1', message: '这个月利润多少？' });

    const events = response.text.trim().split('\n').map((line) => JSON.parse(line));
    expect(response.status).toBe(200);
    expect(response.header['content-type']).toContain('application/x-ndjson');
    expect(events.map((event) => event.stage).filter(Boolean)).toEqual([
      'understanding',
      'planning',
      'querying',
      'coding',
      'running',
      'summarizing',
      'done',
    ]);
    expect(events.find((event) => event.type === 'done')).toMatchObject({
      run_id: 'run-1',
      answer_id: 'assistant-message',
      session_id: 'session-1',
      chat_session_id: 'chat-1',
    });
    expect(sessionStore.messages).toEqual([
      { role: 'user', content: '这个月利润多少？', metadata: {} },
      {
        role: 'assistant',
        content: '模拟回答',
        metadata: expect.objectContaining({
          message_type: 'final_answer',
          renderContext: 'enterprise_ai_final_answer',
        }),
      },
    ]);
    expect(sessionStore.providerSessionId).toBe('mock-provider-session');
  });

  it('buffers candidate final answer and streams trust-adjusted final answer once', async () => {
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: createMockRuntime({ answer: '最终答案：本月收入 27.78 万元。' }),
      sessionStore,
      answerTrustService: {
        evaluate: async () => ({
          status: 'unavailable',
          verificationStatus: 'unavailable',
          answerPolicy: 'verification_unavailable',
          generatedAt: '2026-07-03T00:00:00.000Z',
          riskPlan: {
            riskLevel: 'medium',
            topic: 'revenue',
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
            reasons: ['测试'],
          },
          anchors: [],
          checks: [],
        }),
      },
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-1', message: '本月收入多少？' });

    const events = response.text.trim().split('\n').map((line) => JSON.parse(line));
    const finalDeltas = events.filter(
      (event) => event.type === 'assistant_delta' && event.text.includes('最终答案'),
    );
    expect(finalDeltas).toHaveLength(1);
    expect(finalDeltas[0].text).toContain('自动交叉校验未完成');
    expect(sessionStore.messages.at(-1)?.metadata).toMatchObject({
      trust_status: 'unavailable',
      verification_status: 'unavailable',
    });
  });

  it('persists only the sanitized final business answer for conversation history', async () => {
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: new SplitAnswerRuntime(),
      sessionStore,
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-1', message: '按店铺看收入' });

    expect(response.status).toBe(200);
    expect(sessionStore.messages.at(-1)).toEqual({
      role: 'assistant',
      content: [
        '店铺收入如下：',
        '| 店铺 | 金额 |',
        '| --- | --- |',
        '| A | 100 |',
      ].join('\n'),
      metadata: expect.objectContaining({
        message_type: 'final_answer',
        renderContext: 'enterprise_ai_final_answer',
      }),
    });
  });

  it('serves persisted enterprise AI chat sessions as conversation history', async () => {
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: createMockRuntime({ answer: '模拟回答' }),
      sessionStore,
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-1', message: '这个月利润多少？' });

    const listResponse = await request(app)
      .get('/conversations')
      .set('authorization', `Bearer ${token}`);

    expect(listResponse.status).toBe(200);
    expect(listResponse.body.conversations).toEqual([
      expect.objectContaining({
        id: 'session-1',
        title: '这个月利润多少？',
      }),
    ]);

    const detailResponse = await request(app)
      .get('/conversations/session-1')
      .set('authorization', `Bearer ${token}`);

    expect(detailResponse.status).toBe(200);
    expect(detailResponse.body.conversation.messages).toEqual([
      expect.objectContaining({ role: 'user', content: '这个月利润多少？' }),
      expect.objectContaining({ role: 'assistant', content: '模拟回答' }),
    ]);
  });

  it('streams registered run artifacts as artifact events and persists them in metadata', async () => {
    const sessionStore = new CapturingSessionStore();
    const artifactRepository = {
      async recordArtifact() {
        return 'artifact-1';
      },
      async createDownloadToken() {
        return 'token-row-1';
      },
      async getArtifactByDownloadTokenHash() {
        return null;
      },
      async listFileArtifactsByRun(runId: string) {
        expect(runId).toBe('run-1');
        return [{
          id: 'artifact-1',
          storageRef: '/tmp/report.xlsx',
          originalFilename: 'report.xlsx',
          contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
          sizeBytes: 2048,
          expiresAt: null,
        }];
      },
    };
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
        publicBaseUrl: '/api/enterprise-ai',
      },
      runtime: createMockRuntime({ answer: '最终答案：已生成文件。' }),
      sessionStore,
      artifactRepository,
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-1', message: '把结果导出Excel' });

    const events = response.text.trim().split('\n').map((line) => JSON.parse(line));
    const artifactEvents = events.filter(
      (event) => event.type === 'artifact' && event.payload?.download_url,
    );
    expect(artifactEvents).toHaveLength(1);
    expect(artifactEvents[0].payload).toMatchObject({
      filename: 'report.xlsx',
      size_bytes: 2048,
    });
    expect(artifactEvents[0].payload.download_url).toMatch(
      /^\/api\/enterprise-ai\/artifacts\/download\//,
    );
    const assistantMessage = sessionStore.messages.at(-1);
    expect(assistantMessage?.metadata.artifacts).toHaveLength(1);
    expect(
      (assistantMessage?.metadata.artifacts as Array<{ download_url: string }>)[0].download_url,
    ).toMatch(/^\/api\/enterprise-ai\/artifacts\/download\//);
  });

  it('downloads artifacts by temporary token without auth', async () => {
    const { writeFile } = await import('node:fs/promises');
    const { hashDownloadToken } = await import('../src/artifacts/downloadTokens.js');
    await writeFile('/tmp/enterprise-ai-download-test.csv', 'a,b\n1,2\n', 'utf-8');
    const artifactRepository = {
      async recordArtifact() {
        return 'artifact-1';
      },
      async createDownloadToken() {
        return 'token-row-1';
      },
      async getArtifactByDownloadTokenHash(tokenHash: string) {
        if (tokenHash !== hashDownloadToken('test-token')) {
          return null;
        }
        return {
          id: 'artifact-1',
          storageRef: '/tmp/enterprise-ai-download-test.csv',
          originalFilename: 'report.csv',
          contentType: 'text/csv',
          sizeBytes: 8,
          checksum: 'sha256:test',
          tokenExpiresAt: new Date(Date.now() + 60_000).toISOString(),
          tokenRevokedAt: null,
        };
      },
      async listFileArtifactsByRun() {
        return [];
      },
    };
    const app = createServer({
      config: { jwtSecret: 'secret' },
      runtime: createMockRuntime(),
      artifactRepository,
    });

    const okResponse = await request(app).get('/artifacts/download/test-token');
    expect(okResponse.status).toBe(200);
    expect(okResponse.header['content-disposition']).toContain('report.csv');
    expect(okResponse.text).toBe('a,b\n1,2\n');

    const badResponse = await request(app).get('/artifacts/download/other-token');
    expect(badResponse.status).toBe(410);
  });

  it('returns a JSON error when chat session setup fails before streaming starts', async () => {
    const app = createServer({
      config: {
        jwtSecret: 'secret',
      },
      runtime: createMockRuntime(),
      sessionStore: new FailingSessionStore(),
      logger: silentLogger,
    });
    const token = jwt.sign({
      sub: '00000000-0000-0000-0000-000000000002',
      company_id: 'company-1',
    }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ message: '这个月利润多少？' });

    expect(response.status).toBe(500);
    expect(response.body).toEqual({
      success: false,
      error: '企业 AI 助手暂时不可用，请稍后重试',
    });
  });
});

class CapturingSessionStore implements RuntimeSessionStore {
  public messages: Array<{ role: string; content: string; metadata: Record<string, unknown> }> = [];
  public providerSessionId = '';
  public title = '新对话';

  async getOrCreateSession(): Promise<RuntimeSessionRecord> {
    await mkdir('/tmp/enterprise-ai-test/work', { recursive: true });
    await mkdir('/tmp/enterprise-ai-test/home', { recursive: true });
    return {
      id: 'session-1',
      companyId: 'company-1',
      userId: 'user-1',
      chatSessionId: 'chat-1',
      model: 'deepseek-v4-pro',
      homeDir: '/tmp/enterprise-ai-test/home',
      workDir: '/tmp/enterprise-ai-test/work',
      sessionToken: 'session-token',
      sessionTokenHash: 'session-token-hash',
    };
  }

  async verifySessionToken(): Promise<{ id: string; companyId: string } | null> {
    return { id: 'session-1', companyId: 'company-1' };
  }

  async createMessage(input: {
    role: 'user' | 'assistant' | 'system';
    content: string;
    metadata?: Record<string, unknown>;
  }): Promise<string> {
    if (input.role === 'user' && this.title === '新对话') {
      this.title = input.content;
    }
    this.messages.push({
      role: input.role,
      content: input.content,
      metadata: input.metadata || {},
    });
    return input.role === 'assistant' ? 'assistant-message' : 'user-message';
  }

  async createRun(): Promise<string> {
    return 'run-1';
  }

  async finishRun(): Promise<void> {}

  async updateRunStage(): Promise<void> {}

  async setProviderSessionId(_sessionId: string, providerSessionId: string): Promise<void> {
    this.providerSessionId = providerSessionId;
  }

  async listConversations() {
    return [{
      id: 'session-1',
      chat_session_id: 'chat-1',
      title: this.title,
      created_at: '2026-07-03T00:00:00.000Z',
      updated_at: '2026-07-03T00:00:00.000Z',
      status: 'active',
    }];
  }

  async getConversation() {
    return {
      id: 'session-1',
      chat_session_id: 'chat-1',
      title: this.title,
      created_at: '2026-07-03T00:00:00.000Z',
      updated_at: '2026-07-03T00:00:00.000Z',
      status: 'active',
      messages: this.messages.map((message, index) => ({
        id: `message-${index + 1}`,
        role: message.role,
        content: message.content,
        metadata: {},
        created_at: '2026-07-03T00:00:00.000Z',
      })),
    };
  }

  async deleteConversation(): Promise<boolean> {
    return true;
  }
}

class SplitAnswerRuntime implements AgentRuntime {
  async *run(_request: RuntimeRequest): AsyncIterable<RuntimeEvent> {
    yield { type: 'assistant_delta', text: '过程：我先查看 schema 和 scripts/analysis.py\n' };
    yield {
      type: 'assistant_delta',
      text: [
        '最终答案：店铺收入如下：',
        '| 视图 | 店',
      ].join('\n'),
    };
    yield {
      type: 'assistant_delta',
      text: [
        '铺 | 金额 |',
        '| --- | --- | --- |',
        '| internal_view | A | 100 |',
      ].join('\n'),
    };
    yield { type: 'done', providerSessionId: 'split-provider-session' };
  }
}

class FailingSessionStore extends CapturingSessionStore {
  async getOrCreateSession(): Promise<RuntimeSessionRecord> {
    throw new Error('database rejected user id');
  }
}

const silentLogger = {
  info: () => {},
  warn: () => {},
  error: () => {},
};
