import { cleanup, render, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import MessageBubble from '../../src/components/MessageBubble';
import type { Message } from '../../src/types';

afterEach(() => {
  cleanup();
});

describe('Enterprise AI trace message bubble', () => {
  it('does not render tool trace cards', () => {
    const message: Message = {
      id: 'trace-trace-call-1',
      role: 'system',
      content: '正在按本轮问题读取当前公司可用的经营数据。',
      timestamp: new Date('2026-07-03T00:00:00.000Z'),
      trace: {
        traceId: 'trace-call-1',
        traceType: 'tool_call',
        title: '查询经营数据',
        detail: '正在按本轮问题读取当前公司可用的经营数据。',
        status: 'running',
        toolName: 'Bash',
      },
    };

    const { container } = render(<MessageBubble message={message} />);

    expect(container.firstElementChild).toBeNull();
  });

  it('does not render tool result cards', () => {
    const message: Message = {
      id: 'trace-trace-result-1',
      role: 'system',
      content: '当前查询超出企业 AI 助手允许的只读数据范围',
      timestamp: new Date('2026-07-03T00:00:00.000Z'),
      trace: {
        traceId: 'trace-result-1',
        traceType: 'tool_result',
        title: '数据权限已限制',
        detail: '这一步没有通过当前数据权限校验，已跳过该范围并继续使用允许的数据分析。',
        status: 'blocked',
        toolName: 'Bash',
      },
    };

    const { container, queryByText } = render(<MessageBubble message={message} />);

    expect(container.firstElementChild).toBeNull();
    expect(queryByText('blocked')).toBeNull();
    expect(queryByText('失败')).toBeNull();
  });

  it('renders stage traces as ordinal progress without a status badge', () => {
    const message: Message = {
      id: 'trace-trace-stage-1',
      role: 'system',
      content: '理解业务问题',
      timestamp: new Date('2026-07-03T00:00:00.000Z'),
      trace: {
        traceId: 'trace-stage-1',
        traceType: 'stage',
        title: '理解业务问题',
        detail: '理解业务问题',
        status: 'running',
        metadata: { stage: 'understanding' },
      },
    };

    const { container } = render(<MessageBubble message={message} />);
    const root = container.firstElementChild as HTMLElement;
    const view = within(container);

    expect(root.className).toContain('items-start');
    expect(root.className).not.toContain('justify-center');
    expect(view.getAllByText('理解业务问题')).toHaveLength(2);
    expect(view.queryByText('进行中')).toBeNull();
    expect(view.queryByText('已完成')).toBeNull();
  });
});
