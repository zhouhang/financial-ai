import request from 'supertest';
import jwt from 'jsonwebtoken';
import { mkdir } from 'node:fs/promises';
import { describe, expect, it } from 'vitest';

import { buildTemplateFillClarification, createServer } from '../src/server.js';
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

  it('streams live trace events without persisting them in conversation history', async () => {
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: new TraceRuntime(),
      sessionStore,
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-1', message: '查一下收入' });

    const events = response.text.trim().split('\n').map((line) => JSON.parse(line));
    expect(events).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          type: 'stage',
          stage: 'understanding',
          text: '正在理解业务问题',
        }),
        expect.objectContaining({
          type: 'trace',
          trace_type: 'tool_call',
          title: '执行命令',
          status: 'completed',
          tool_name: 'Bash',
        }),
      ]),
    );
    expect(sessionStore.tracePersistCalls).toBe(0);

    const detailResponse = await request(app)
      .get('/conversations/session-1')
      .set('authorization', `Bearer ${token}`);

    expect(detailResponse.body.conversation.traces).toBeUndefined();
    expect(detailResponse.body.conversation.messages).toEqual([
      expect.objectContaining({ role: 'user', content: '查一下收入' }),
      expect.objectContaining({ role: 'assistant', content: '收入为 1 元。' }),
    ]);
  });

  it('persists the provider session id as soon as it arrives, without waiting for done', async () => {
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: new ProviderSessionThenFailRuntime(),
      sessionStore,
      logger: silentLogger,
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-1', message: '查一下收入' });

    const events = response.text.trim().split('\n').map((line) => JSON.parse(line));
    expect(events.find((event) => event.type === 'done')).toBeUndefined();
    expect(events.find((event) => event.type === 'error')).toBeTruthy();
    expect(sessionStore.providerSessionId).toBe('mid-run-provider-session');
  });

  it('scopes enterprise AI conversation history requests to the authenticated user', async () => {
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime: createMockRuntime({ answer: '模拟回答' }),
      sessionStore,
    });
    const token = jwt.sign({ sub: 'user-2', company_id: 'company-1' }, 'secret');

    await request(app)
      .get('/conversations')
      .set('authorization', `Bearer ${token}`);
    await request(app)
      .get('/conversations/session-1')
      .set('authorization', `Bearer ${token}`);
    await request(app)
      .delete('/conversations/session-1')
      .set('authorization', `Bearer ${token}`);

    expect(sessionStore.historyScopes).toEqual([
      { action: 'list', companyId: 'company-1', userId: 'user-2' },
      { action: 'get', companyId: 'company-1', userId: 'user-2', sessionId: 'session-1' },
      { action: 'delete', companyId: 'company-1', userId: 'user-2', sessionId: 'session-1' },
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

describe('buildTemplateFillClarification', () => {
  it('asks for scope before running a vague single-template fill request', () => {
    const answer = buildTemplateFillClarification({
      message: '按照文件模板，将万游店铺的数据填充进去',
      files: [{
        fileId: 'file-1',
        originalFilename: '店铺经营账单_空白模板.xlsx',
        safeFilename: 'file-1__店铺经营账单_空白模板.xlsx',
        relativePath: 'inputs/file-1__店铺经营账单_空白模板.xlsx',
        contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        sizeBytes: 100,
        checksum: 'sha256:test',
        roleHint: 'template',
        sheets: [],
      }],
    });

    expect(answer).toContain('请补充要填充的账期/时间范围');
  });

  it('does not intercept scoped or multi-file template fill requests', () => {
    const templateFile = {
      fileId: 'file-1',
      originalFilename: '店铺经营账单_空白模板.xlsx',
      safeFilename: 'file-1__店铺经营账单_空白模板.xlsx',
      relativePath: 'inputs/file-1__店铺经营账单_空白模板.xlsx',
      contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      sizeBytes: 100,
      checksum: 'sha256:test',
      roleHint: 'template' as const,
      sheets: [],
    };

    expect(buildTemplateFillClarification({
      message: '按照文件模板，将万游6月的数据填充进去',
      files: [templateFile],
    })).toBeNull();
    expect(buildTemplateFillClarification({
      message: '按照文件模板，将万游店铺的数据填充进去',
      files: [
        templateFile,
        { ...templateFile, fileId: 'file-2', originalFilename: '万游订单明细.xlsx', roleHint: 'source' },
      ],
    })).toBeNull();
  });
});

class CapturingSessionStore implements RuntimeSessionStore {
  public messages: Array<{ role: string; content: string; metadata: Record<string, unknown> }> = [];
  public tracePersistCalls = 0;
  public providerSessionId = '';
  public title = '新对话';
  public historyScopes: Array<Record<string, string>> = [];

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

  async createTrace(): Promise<string> {
    this.tracePersistCalls += 1;
    throw new Error('Trace events must not be persisted');
  }

  async listConversations(input: Record<string, string>) {
    this.historyScopes.push({
      action: 'list',
      companyId: input.companyId,
      userId: input.userId,
    });
    return [{
      id: 'session-1',
      chat_session_id: 'chat-1',
      title: this.title,
      created_at: '2026-07-03T00:00:00.000Z',
      updated_at: '2026-07-03T00:00:00.000Z',
      status: 'active',
    }];
  }

  async getConversation(input: Record<string, string>) {
    this.historyScopes.push({
      action: 'get',
      companyId: input.companyId,
      userId: input.userId,
      sessionId: input.sessionId,
    });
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

  async deleteConversation(input: Record<string, string>): Promise<boolean> {
    this.historyScopes.push({
      action: 'delete',
      companyId: input.companyId,
      userId: input.userId,
      sessionId: input.sessionId,
    });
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

class TraceRuntime implements AgentRuntime {
  async *run(_request: RuntimeRequest): AsyncIterable<RuntimeEvent> {
    yield {
      type: 'trace',
      trace: {
        traceType: 'tool_call',
        title: '执行命令',
        detail: 'node tools/query.mjs --sql "select 1"',
        status: 'completed',
        toolName: 'Bash',
        metadata: { tool_use_id: 'toolu-1' },
      },
    };
    yield { type: 'assistant_delta', text: '最终答案：收入为 1 元。' };
    yield { type: 'done', providerSessionId: 'trace-provider-session' };
  }
}

class ProviderSessionThenFailRuntime implements AgentRuntime {
  async *run(_request: RuntimeRequest): AsyncIterable<RuntimeEvent> {
    // 模拟 Fix 2 场景：provider_session 事件先到，随后 run 失败（永远不会有 done
    // 事件）。持久化不能依赖 done，否则新会话 id 永远不会写回 DB，下一轮继续失忆。
    yield { type: 'provider_session', providerSessionId: 'mid-run-provider-session' };
    yield {
      type: 'error',
      error: { code: 'mock_runtime_failed', message: 'Mock runtime failed mid-run' },
    };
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
