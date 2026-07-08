import { describe, expect, it, vi } from 'vitest';

import {
  parseEnterpriseAiNdjsonChunk,
  streamEnterpriseAiChat,
} from '../enterpriseAiApi';
import type { EnterpriseAiStreamEvent } from '../types';

function streamFromChunks(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();

  return new ReadableStream({
    start(controller) {
      chunks.forEach((chunk) => controller.enqueue(encoder.encode(chunk)));
      controller.close();
    },
  });
}

describe('enterpriseAiApi', () => {
  it('parses two NDJSON lines', () => {
    const events = parseEnterpriseAiNdjsonChunk(
      '{"type":"stage","stage":"understanding"}\n{"type":"assistant_delta","text":"你好"}\n',
    );

    expect(events).toEqual([
      { type: 'stage', stage: 'understanding' },
      { type: 'assistant_delta', text: '你好' },
    ]);
  });

  it('parses trace events for auditable tool timelines', () => {
    const events = parseEnterpriseAiNdjsonChunk(
      `${JSON.stringify({
        type: 'trace',
        trace_id: 'trace-1',
        trace_type: 'tool_call',
        title: '执行命令',
        detail: 'node tools/query.mjs --sql "select 1"',
        status: 'completed',
        tool_name: 'Bash',
      })}\n`,
    );

    expect(events).toEqual([
      {
        type: 'trace',
        trace_id: 'trace-1',
        trace_type: 'tool_call',
        title: '执行命令',
        detail: 'node tools/query.mjs --sql "select 1"',
        status: 'completed',
        tool_name: 'Bash',
      },
    ]);
  });

  it('handles partial chunks while streaming', async () => {
    const events: EnterpriseAiStreamEvent[] = [];
    const fetchMock = vi.fn(async () =>
      new Response(
        streamFromChunks([
          '{"type":"stage","stage":"planning"}\n{"type":"assistant_delta","text":"营',
          '收"}\n{"type":"done","answer_id":"answer-1"}\n',
        ]),
        { status: 200 },
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    await streamEnterpriseAiChat({
      authToken: 'token-1',
      chatSessionId: 'chat-1',
      message: '这个月收入多少？',
      onEvent: (event) => events.push(event),
      onError: (error) => {
        throw error;
      },
      onDone: vi.fn(),
    });

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/enterprise-ai/chat/stream',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({
          Authorization: 'Bearer token-1',
          'Content-Type': 'application/json',
        }),
        body: JSON.stringify({ chatSessionId: 'chat-1', message: '这个月收入多少？' }),
      }),
    );
    expect(events).toEqual([
      { type: 'stage', stage: 'planning' },
      { type: 'assistant_delta', text: '营收' },
      { type: 'done', answer_id: 'answer-1' },
    ]);
  });

  it('sends existing upload attachments with enterprise AI requests', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(streamFromChunks(['{"type":"done"}\n']), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await streamEnterpriseAiChat({
      authToken: 'token-1',
      chatSessionId: 'chat-1',
      message: '整理附件',
      attachments: [{
        name: 'orders.csv',
        path: '/uploads/oss/company-1/orders.csv',
        size: 123,
      }],
      onEvent: vi.fn(),
      onError: (error) => {
        throw error;
      },
      onDone: vi.fn(),
    });

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/enterprise-ai/chat/stream',
      expect.objectContaining({
        body: JSON.stringify({
          chatSessionId: 'chat-1',
          message: '整理附件',
          attachments: [{
            name: 'orders.csv',
            path: '/uploads/oss/company-1/orders.csv',
            size: 123,
          }],
        }),
      }),
    );
  });

  it('converts non-2xx responses into a user-facing error', async () => {
    const onError = vi.fn();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ message: '暂时无法完成分析' }), {
          status: 503,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );

    await streamEnterpriseAiChat({
      authToken: 'token-1',
      message: '这个月利润多少？',
      onEvent: vi.fn(),
      onError,
      onDone: vi.fn(),
    });

    expect(onError).toHaveBeenCalledWith(expect.objectContaining({ message: '暂时无法完成分析' }));
  });
});
