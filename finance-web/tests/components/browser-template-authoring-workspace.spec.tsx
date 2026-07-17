import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { BrowserTemplateAuthoringWorkspace } from '../../src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace';

class FakeAuthoringWebSocket {
  static latest: FakeAuthoringWebSocket | undefined;
  static readonly OPEN = 1;

  readyState = FakeAuthoringWebSocket.OPEN;
  onopen: (() => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;
  send = vi.fn();
  close = vi.fn(() => this.onclose?.());

  constructor(public readonly url: string) {
    FakeAuthoringWebSocket.latest = this;
    queueMicrotask(() => this.onopen?.());
  }

  message(payload: object) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent<string>);
  }
}

const sessionResponse = {
  session: {
    id: 's1',
    status: 'connecting_agent',
    natural_language_goal: '采集订单',
    browser_agent_id: 'browser-agent-1',
  },
  stream_token: 'stream-token',
};

function jsonResponse(payload: unknown) {
  return Promise.resolve({
    ok: true,
    json: async () => payload,
  } as Response);
}

beforeEach(() => {
  FakeAuthoringWebSocket.latest = undefined;
  vi.stubGlobal('WebSocket', FakeAuthoringWebSocket);
  vi.stubGlobal('fetch', vi.fn().mockImplementation(() => jsonResponse(sessionResponse)));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('BrowserTemplateAuthoringWorkspace', () => {
  it('通过自然语言创建会话并打开全屏工作台', async () => {
    render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={() => {}} />);

    fireEvent.change(screen.getByLabelText('模板目标'), { target: { value: '采集订单' } });
    fireEvent.click(screen.getByRole('button', { name: '开始制作' }));

    expect(await screen.findByText('实时浏览器')).toBeInTheDocument();
    expect(screen.getByText('采集订单')).toBeInTheDocument();
    expect(screen.getByText('browser-agent-1')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      '/api/browser-template-authoring/sessions',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          natural_language_goal: '采集订单',
          mode: 'create',
          template_key: '',
          browser_profile_reference: '',
        }),
      }),
    );
    expect(FakeAuthoringWebSocket.latest?.url).toContain(
      '/api/browser-template-authoring/sessions/s1/stream?t=stream-token',
    );
  });

  it('展示流式回复、工具状态和实时浏览器画面', async () => {
    render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText('模板目标'), { target: { value: '采集订单' } });
    fireEvent.click(screen.getByRole('button', { name: '开始制作' }));
    await screen.findByText('实时浏览器');

    const socket = FakeAuthoringWebSocket.latest;
    expect(socket).toBeDefined();
    act(() => {
      socket?.message({ type: 'assistant_delta', text: '正在打开订单页面' });
      socket?.message({ type: 'tool_started', tool: 'navigate' });
      socket?.message({
        type: 'frame',
        frame_id: 1,
        mime: 'image/jpeg',
        width: 1200,
        height: 800,
        data: 'abc',
      });
    });

    expect(await screen.findByText('正在打开订单页面')).toBeInTheDocument();
    expect(screen.getByText('navigate')).toBeInTheDocument();
    expect(screen.getByAltText('实时浏览器画面')).toHaveAttribute(
      'src',
      'data:image/jpeg;base64,abc',
    );
  });

  it('通过 REST 发送后续自然语言消息', async () => {
    render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText('模板目标'), { target: { value: '采集订单' } });
    fireEvent.click(screen.getByRole('button', { name: '开始制作' }));
    await screen.findByText('实时浏览器');

    act(() => {
      FakeAuthoringWebSocket.latest?.message({
        type: 'authoring_status',
        status: 'exploring',
      });
    });

    const messageInput = screen.getByLabelText('给 Agent 发送消息');
    expect(messageInput).not.toBeDisabled();
    fireEvent.change(screen.getByLabelText('给 Agent 发送消息'), {
      target: { value: '不是阿里云发票，只要电子发票邮件即可' },
    });
    fireEvent.click(screen.getByRole('button', { name: '发送消息' }));

    await waitFor(() =>
      expect(fetch).toHaveBeenLastCalledWith(
        '/api/browser-template-authoring/sessions/s1/messages',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ message: '不是阿里云发票，只要电子发票邮件即可' }),
        }),
      ),
    );
    expect(screen.getByText('不是阿里云发票，只要电子发票邮件即可')).toBeInTheDocument();
  });
});
