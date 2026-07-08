import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import MessageBubble, { LoadingIndicator, formatElapsedSeconds } from '../../src/components/MessageBubble';
import type { Message } from '../../src/types';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('MessageBubble loading elapsed time', () => {
  it('formats elapsed seconds for running indicators', () => {
    expect(formatElapsedSeconds(5)).toBe('5秒');
    expect(formatElapsedSeconds(65)).toBe('1分05秒');
  });

  it('shows a ticking elapsed time on node progress messages', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-07-07T00:00:05.000Z'));
    const message: Message = {
      id: 'stage-running',
      role: 'assistant',
      content: '',
      timestamp: new Date('2026-07-07T00:00:00.000Z'),
      nodeStatus: 'running',
      nodeLabel: '查询经营数据',
      nodeDetail: '',
    };

    render(<MessageBubble message={message} />);

    expect(screen.getByText('AI 查询经营数据')).toBeTruthy();
    expect(screen.queryByText(/AI 正在/)).toBeNull();
    expect(screen.queryByText(/耗时/)).toBeNull();
    expect(screen.getByText('5秒')).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(screen.getByText('6秒')).toBeTruthy();
  });

  it('shows elapsed time on the fallback loading indicator', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-07-07T00:00:00.000Z'));

    render(<LoadingIndicator />);

    expect(screen.queryByText(/耗时/)).toBeNull();
    expect(screen.getByText('0秒')).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(screen.getByText('2秒')).toBeTruthy();
  });
});
