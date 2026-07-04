import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useConversations } from '../../src/hooks/useConversations';

function jsonResponse(body: Record<string, unknown>) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Enterprise AI conversation history', () => {
  it('tags loaded assistant messages as final answers for scoped table rendering', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        jsonResponse({
          success: true,
          conversations: [
            {
              id: 'session-1',
              title: '经营数据',
              chat_session_id: 'chat-1',
              created_at: '2026-07-03T10:00:00.000Z',
              updated_at: '2026-07-03T10:00:01.000Z',
              status: 'active',
              messages: [
                {
                  id: 'message-user-1',
                  role: 'user',
                  content: '销售额多少？',
                  created_at: '2026-07-03T10:00:00.000Z',
                },
                {
                  id: 'message-assistant-1',
                  role: 'assistant',
                  content: [
                    '过程：我先检查 schema 和 scripts/analysis.py',
                    '最终答案：| 视图 | 商品 | 销售额 |',
                    '| --- | --- | ---: |',
                    '| internal_view | A | 100 |',
                  ].join('\n'),
                  created_at: '2026-07-03T10:00:01.000Z',
                  metadata: {
                    message_type: 'final_answer',
                  },
                },
              ],
            },
          ],
        }),
      ),
    );

    const { result } = renderHook(() => useConversations({ authToken: 'token' }));

    await waitFor(() => {
      expect(result.current.serverConversations).toHaveLength(1);
    });

    const [userMessage, assistantMessage] = result.current.serverConversations[0].messages;
    expect(userMessage.renderContext).toBeUndefined();
    expect(assistantMessage.renderContext).toBe('enterprise_ai_final_answer');
    expect(assistantMessage.content).toBe('| 商品 | 销售额 |\n| --- | --- |\n| A | 100 |');
  });
});
