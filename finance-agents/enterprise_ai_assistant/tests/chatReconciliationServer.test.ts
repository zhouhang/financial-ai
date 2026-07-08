import request from 'supertest';
import jwt from 'jsonwebtoken';
import { describe, expect, it } from 'vitest';

import { createServer } from '../src/server.js';
import {
  InMemoryRuntimeSessionStore,
  type RuntimeSessionRecord,
} from '../src/runtime/sessionStore.js';
import type { AgentRuntime, RuntimeEvent, RuntimeRequest } from '../src/runtime/types.js';

class CapturingRuntime implements AgentRuntime {
  public requests: RuntimeRequest[] = [];

  async *run(request: RuntimeRequest): AsyncIterable<RuntimeEvent> {
    this.requests.push(request);
    yield {
      type: 'assistant_delta',
      text: '最终答案：方案名称：博宽拼多多订单-账单对账\n差异金额：0.00\n异常笔数：0',
    };
    yield { type: 'done', providerSessionId: 'provider-session-1' };
  }
}

class CapturingSessionStore extends InMemoryRuntimeSessionStore {
  public preparedQuestions: string[] = [];
  public assistantMetadata: Record<string, unknown>[] = [];

  async prepareSessionQuestion(input: {
    session: RuntimeSessionRecord;
    question: string;
  }) {
    this.preparedQuestions.push(input.question);
    return super.prepareSessionQuestion(input);
  }

  async createMessage(input: {
    sessionId: string;
    role: 'user' | 'assistant' | 'system';
    content: string;
    metadata?: Record<string, unknown>;
  }): Promise<string> {
    if (input.role === 'assistant') {
      this.assistantMetadata.push(input.metadata || {});
    }
    return super.createMessage(input);
  }
}

describe('chat stream reconciliation capability routing', () => {
  it('routes execution-style reconciliation to the runtime capability prompt', async () => {
    const runtime = new CapturingRuntime();
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
        internalUrl: 'http://127.0.0.1:8201',
      },
      runtime,
      sessionStore,
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({
        chatSessionId: 'chat-recon-1',
        message: '将博宽拼多多店铺6-10订单与账单进行对账',
      });

    const events = response.text.trim().split('\n').map((line) => JSON.parse(line));
    expect(response.status).toBe(200);
    expect(events).toContainEqual(expect.objectContaining({
      type: 'stage',
      text: '正在进入对账能力',
    }));
    expect(runtime.requests).toHaveLength(1);
    expect(runtime.requests[0]?.prompt).toContain('tools/recon.mjs');
    expect(runtime.requests[0]?.prompt).toContain('2026-06-10');
    expect(runtime.requests[0]?.env).toMatchObject({
      ENTERPRISE_AI_INTERNAL_URL: 'http://127.0.0.1:8201',
      ENTERPRISE_AI_SESSION_ID: expect.any(String),
      ENTERPRISE_AI_RUN_ID: expect.any(String),
      ENTERPRISE_AI_SESSION_TOKEN: expect.any(String),
    });
    expect(sessionStore.preparedQuestions[0]).toBe(runtime.requests[0]?.prompt);
    expect(sessionStore.assistantMetadata.at(-1)).toMatchObject({
      execution_mode: 'capability:reconciliation',
    });
    const final = events.find((event) =>
      event.type === 'assistant_delta' && String(event.text).includes('最终答案'),
    );
    expect(final?.text).not.toContain('队列');
    expect(final?.text).not.toContain('自动采集');
    expect(final?.text).not.toContain('当前可执行任务：');
    expect(final?.text).not.toContain('对账任务已进入执行队列');
    expect(final?.text).not.toContain('运行计划');
  });

  it('lets informational reconciliation questions fall through to the normal runtime prompt', async () => {
    const runtime = new CapturingRuntime();
    const sessionStore = new CapturingSessionStore();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime,
      sessionStore,
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');
    const message = '八爪鱼电商的对账能力有什么优缺点，怎么收费';

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-recon-info-1', message });

    expect(response.status).toBe(200);
    expect(runtime.requests[0]?.prompt).toBe(message);
    expect(sessionStore.assistantMetadata.at(-1)).toMatchObject({
      execution_mode: 'agent',
    });
  });
});
