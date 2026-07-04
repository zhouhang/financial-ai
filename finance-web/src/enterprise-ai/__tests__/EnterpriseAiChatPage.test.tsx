import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import EnterpriseAiChatPage from '../EnterpriseAiChatPage';
import type { EnterpriseAiStreamOptions } from '../enterpriseAiApi';

vi.mock('../enterpriseAiApi', () => ({
  streamEnterpriseAiChat: vi.fn(async (options: EnterpriseAiStreamOptions) => {
    options.onEvent({ type: 'stage', stage: 'understanding', text: '正在理解问题和时间范围' });
    options.onEvent({ type: 'assistant_delta', text: '本月收入 12 万元。' });
    options.onEvent({ type: 'done', answer_id: 'answer-1', run_id: 'run-1' });
    options.onDone();
  }),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('EnterpriseAiChatPage', () => {
  it('sends a message and appends assistant streaming text', async () => {
    render(<EnterpriseAiChatPage authToken="token-1" currentUser={{ username: 'Kevin' }} />);

    fireEvent.change(screen.getByLabelText('输入业务问题'), {
      target: { value: '这个月收入多少？' },
    });
    fireEvent.click(screen.getByRole('button', { name: '发送' }));

    expect(await screen.findByText('这个月收入多少？')).toBeTruthy();
    expect(await screen.findByText('本月收入 12 万元。')).toBeTruthy();
  });

  it('shows retry after a failed send', async () => {
    const api = await import('../enterpriseAiApi');
    vi.mocked(api.streamEnterpriseAiChat).mockImplementationOnce(async (options) => {
      options.onError(new Error('网络连接异常，请稍后重试。'));
    });

    render(<EnterpriseAiChatPage authToken="token-1" currentUser={{ username: 'Kevin' }} />);
    fireEvent.click(screen.getByRole('button', { name: '这个月利润多少？' }));

    await waitFor(() => {
      expect(screen.getByText('网络连接异常，请稍后重试。')).toBeTruthy();
    });
    expect(screen.getByRole('button', { name: '重试' })).toBeTruthy();
  });
});
