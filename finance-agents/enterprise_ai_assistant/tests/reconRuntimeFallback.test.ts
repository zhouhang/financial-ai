import jwt from 'jsonwebtoken';
import request from 'supertest';
import { describe, expect, it } from 'vitest';

import { createServer } from '../src/server.js';
import { InMemoryRuntimeSessionStore } from '../src/runtime/sessionStore.js';
import type { AgentRuntime, RuntimeEvent, RuntimeRequest } from '../src/runtime/types.js';

class CapturingRuntime implements AgentRuntime {
  public requests: RuntimeRequest[] = [];

  async *run(request: RuntimeRequest): AsyncIterable<RuntimeEvent> {
    this.requests.push(request);
    yield { type: 'assistant_delta', text: '最终答案：runtime handled reconciliation prompt' };
    yield { type: 'done', providerSessionId: 'provider-session-1' };
  }
}

describe('reconciliation runtime fallback', () => {
  it('lets reconciliation prompts reach the runtime when no legacy execution client is configured', async () => {
    const runtime = new CapturingRuntime();
    const app = createServer({
      config: {
        jwtSecret: 'secret',
        model: 'deepseek-v4-pro',
      },
      runtime,
      sessionStore: new InMemoryRuntimeSessionStore(),
    });
    const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

    const response = await request(app)
      .post('/chat/stream')
      .set('authorization', `Bearer ${token}`)
      .send({ chatSessionId: 'chat-recon-runtime-1', message: '把万游6月订单和账面数据进行核对' });

    expect(response.status).toBe(200);
    expect(runtime.requests).toHaveLength(1);
    expect(response.text).toContain('runtime handled reconciliation prompt');
    expect(response.text).not.toContain('未配置对账执行通道');
  });
});
