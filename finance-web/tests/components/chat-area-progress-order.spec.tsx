import { describe, expect, it } from 'vitest';

import { orderMessagesForDisplay } from '../../src/components/ChatArea';
import type { Message } from '../../src/types';

describe('ChatArea progress ordering', () => {
  it('keeps the running stage bubble at the bottom while tool traces finish above it', () => {
    const messages: Message[] = [
      {
        id: 'stage-running',
        role: 'assistant',
        content: '',
        timestamp: new Date('2026-07-07T00:00:01.000Z'),
        nodeName: 'enterprise_ai_stage_querying',
        nodeStatus: 'running',
        nodeLabel: '查询博宽订单',
      },
      {
        id: 'trace-tool-result',
        role: 'system',
        content: '{"rows":[]}',
        timestamp: new Date('2026-07-07T00:00:02.000Z'),
        trace: {
          traceId: 'trace-tool-result',
          traceType: 'tool_result',
          title: '工具返回结果',
          detail: '{"rows":[]}',
          status: 'completed',
          toolName: 'Bash',
        },
      },
    ];

    expect(orderMessagesForDisplay(messages, true).map((message) => message.id)).toEqual([
      'trace-tool-result',
      'stage-running',
    ]);
    expect(orderMessagesForDisplay(messages, false).map((message) => message.id)).toEqual([
      'stage-running',
      'trace-tool-result',
    ]);
  });
});
