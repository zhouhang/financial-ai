import { describe, expect, it } from 'vitest';

import { PostgresSessionRepository } from '../src/db/sessionRepository.js';

class FakeClient {
  queries: Array<{ sql: string; params?: unknown[] }> = [];

  constructor(private readonly responses: unknown[] = []) {}

  async query(sql: string, params?: unknown[]) {
    this.queries.push({ sql, params });
    return this.responses.shift() ?? { rows: [] };
  }

  release() {}
}

class FakePool {
  constructor(private readonly client: FakeClient) {}

  async connect() {
    return this.client;
  }
}

describe('PostgresSessionRepository', () => {
  it('upserts sessions by company, user, and chat session', async () => {
    const client = new FakeClient([
      {
        rows: [
          {
            id: 'session-1',
            company_id: 'company-1',
            user_id: 'user-1',
            chat_session_id: 'chat-1',
            provider: 'deepseek',
            model: 'deepseek-v4-pro',
            provider_session_id: '',
            home_dir: '/tmp/home',
            work_dir: '/tmp/work',
            title: '',
            session_summary: '',
            status: 'active',
            session_secret_hash: '',
          },
        ],
      },
    ]);
    const repository = new PostgresSessionRepository(new FakePool(client) as never);

    const session = await repository.getOrCreateSession({
      companyId: 'company-1',
      userId: 'user-1',
      chatSessionId: 'chat-1',
      model: 'deepseek-v4-pro',
      homeDir: '/tmp/home',
      workDir: '/tmp/work',
    });

    expect(session.id).toBe('session-1');
    expect(client.queries[0].sql).toContain(
      'ON CONFLICT (company_id, user_id, chat_session_id) DO UPDATE',
    );
    expect(client.queries[0].params).toEqual([
      'company-1',
      'user-1',
      'chat-1',
      'deepseek-v4-pro',
      '/tmp/home',
      '/tmp/work',
    ]);
  });

  it('stores message role content and metadata', async () => {
    const client = new FakeClient([{ rows: [{ id: 'message-1' }] }]);
    const repository = new PostgresSessionRepository(new FakePool(client) as never);

    const id = await repository.createMessage({
      sessionId: 'session-1',
      role: 'user',
      content: '这个月利润多少？',
      metadata: { source: 'test' },
    });

    expect(id).toBe('message-1');
    expect(client.queries[0].sql).toContain('INSERT INTO public.enterprise_ai_message');
    expect(client.queries[0].params).toEqual([
      'session-1',
      'user',
      '这个月利润多少？',
      { source: 'test' },
    ]);
  });

  it('lists conversation summaries and loads only persisted chat messages scoped by company and user', async () => {
    const client = new FakeClient([
      {
        rows: [
          {
            id: 'session-1',
            chat_session_id: 'chat-1',
            title: '这个月利润多少？',
            created_at: '2026-07-03T00:00:00.000Z',
            last_used_at: '2026-07-03T00:01:00.000Z',
            status: 'active',
          },
        ],
      },
      {
        rows: [
          {
            id: 'session-1',
            chat_session_id: 'chat-1',
            title: '这个月利润多少？',
            created_at: '2026-07-03T00:00:00.000Z',
            last_used_at: '2026-07-03T00:01:00.000Z',
            status: 'active',
          },
        ],
      },
      {
        rows: [
          {
            id: 'message-1',
            role: 'user',
            content: '这个月利润多少？',
            metadata: {},
            created_at: '2026-07-03T00:00:00.000Z',
          },
        ],
      },
    ]);
    const repository = new PostgresSessionRepository(new FakePool(client) as never);

    const summaries = await repository.listConversations({
      companyId: 'company-1',
      userId: 'user-1',
      limit: 20,
      offset: 0,
    });
    const detail = await repository.getConversation({
      companyId: 'company-1',
      userId: 'user-1',
      sessionId: 'session-1',
    });

    expect(summaries[0]).toMatchObject({
      id: 'session-1',
      chat_session_id: 'chat-1',
      title: '这个月利润多少？',
      updated_at: '2026-07-03T00:01:00.000Z',
    });
    expect(detail?.messages).toEqual([
      expect.objectContaining({
        id: 'message-1',
        role: 'user',
        content: '这个月利润多少？',
      }),
    ]);
    expect(detail).not.toHaveProperty('traces');
    expect(client.queries[0].sql).toContain('WHERE company_id = $1 AND user_id = $2');
    expect(client.queries[0].params).toEqual(['company-1', 'user-1', 20, 0]);
    expect(client.queries[1].sql).toContain('WHERE id = $1 AND company_id = $2 AND user_id = $3');
    expect(client.queries[1].params).toEqual(['session-1', 'company-1', 'user-1']);
    expect(client.queries).toHaveLength(3);
    expect(client.queries.map((query) => query.sql).join('\n')).not.toContain('enterprise_ai_run_trace');
  });

  it('finishes failed runs with error code and message', async () => {
    const client = new FakeClient([{ rows: [] }]);
    const repository = new PostgresSessionRepository(new FakePool(client) as never);

    await repository.finishRun('run-1', 'failed', {
      code: 'query_failed',
      message: '只读查询失败',
    });

    expect(client.queries[0].sql).toContain('error_code = $3');
    expect(client.queries[0].sql).toContain('error_message = $4');
    expect(client.queries[0].params).toEqual([
      'run-1',
      'failed',
      'query_failed',
      '只读查询失败',
    ]);
  });

  it('resolves session records for internal query tokens', async () => {
    const client = new FakeClient([
      {
        rows: [
          {
            id: 'session-1',
            company_id: 'company-1',
            session_secret_hash: 'hash-1',
          },
        ],
      },
    ]);
    const repository = new PostgresSessionRepository(new FakePool(client) as never);

    const session = await repository.getSessionForInternalToken('session-1');

    expect(session).toEqual({
      id: 'session-1',
      companyId: 'company-1',
      sessionSecretHash: 'hash-1',
    });
  });

  it('lists the most recent messages in chronological order', async () => {
    const client = new FakeClient([
      {
        rows: [
          { role: 'assistant', content: '请问需要填充哪个月份的数据？' },
          { role: 'user', content: '6月' },
        ],
      },
    ]);
    const repository = new PostgresSessionRepository(new FakePool(client) as never);

    const messages = await repository.listRecentMessages({ sessionId: 'session-1', limit: 8 });

    expect(messages).toEqual([
      { role: 'assistant', content: '请问需要填充哪个月份的数据？' },
      { role: 'user', content: '6月' },
    ]);
    expect(client.queries[0].sql).toContain('ORDER BY created_at DESC, id DESC');
    expect(client.queries[0].sql).toContain('LIMIT $2');
    expect(client.queries[0].params).toEqual(['session-1', 8]);
  });
});
