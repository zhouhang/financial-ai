import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { EnterpriseAiStreamOptions } from '../../src/enterprise-ai/enterpriseAiApi';
import type { WsOutgoing } from '../../src/types';

const streamMockState = vi.hoisted(() => ({
  streamEnterpriseAiChat: vi.fn(async (_options: EnterpriseAiStreamOptions) => undefined),
}));

vi.mock('../../src/enterprise-ai/enterpriseAiApi', () => ({
  streamEnterpriseAiChat: streamMockState.streamEnterpriseAiChat,
}));

vi.mock('../../src/hooks/useWebSocket', () => ({
  useWebSocket: (_options: { onMessage?: (data: WsOutgoing) => void }) => ({
    status: 'connected',
    sendMessage: vi.fn(() => true),
    connect: vi.fn(),
    disconnect: vi.fn(),
  }),
}));

function mockJsonResponse(payload: unknown, ok = true, status = 200): Response {
  return {
    ok,
    status,
    json: async () => payload,
  } as Response;
}

function installFetchMock() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);

      if (url === '/api/auth/me') {
        return mockJsonResponse({ user: { id: 'user-1', username: '测试用户' } });
      }
      if (url === '/api/enterprise-ai/conversations') {
        return mockJsonResponse({ success: true, conversations: [] });
      }
      if (url === '/api/proc/list_user_tasks') {
        return mockJsonResponse({ success: true, tasks: [] });
      }

      return mockJsonResponse({ success: true });
    }),
  );
}

async function renderApp() {
  vi.resetModules();
  const { default: App } = await import('../../src/App');
  return render(<App />);
}

describe('Enterprise AI live progress specificity', () => {
  beforeEach(() => {
    streamMockState.streamEnterpriseAiChat.mockReset();
    localStorage.clear();
    localStorage.setItem('tally_auth_token', 'token-1');
    localStorage.setItem('tally_current_user', JSON.stringify({ id: 'user-1', username: '测试用户' }));

    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    window.scrollTo = vi.fn();
    Element.prototype.scrollTo = vi.fn();
    installFetchMock();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  it('keeps concrete AI progress and drops generic fallback stages after completion', async () => {
    streamMockState.streamEnterpriseAiChat.mockImplementationOnce(async (options) => {
      options.onEvent?.({ type: 'stage', stage: 'understanding', text: '正在理解业务问题' });
      options.onEvent?.({ type: 'stage', stage: 'querying', text: '正在查询经营数据' });
      options.onEvent?.({ type: 'assistant_delta', text: '过程：正在查询博宽订单覆盖情况。' });
      options.onEvent?.({ type: 'stage', stage: 'summarizing', text: '正在整理业务结论' });
      options.onEvent?.({ type: 'assistant_delta', text: '最终答案：结论：博宽订单已完成检查。' });
      options.onEvent?.({ type: 'stage', stage: 'done', text: '分析完成' });
      options.onEvent?.({ type: 'done', session_id: 'session-1', chat_session_id: 'chat-session-1' });
    });

    await renderApp();

    const input = await screen.findByPlaceholderText('描述您的分析需求 (Shift+Enter 换行)...');
    fireEvent.change(input, { target: { value: '检查博宽订单' } });
    fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' });

    await waitFor(() => {
      expect(screen.getByText('查询博宽订单覆盖情况。')).toBeInTheDocument();
      expect(screen.getByText('结论：博宽订单已完成检查。')).toBeInTheDocument();
    });

    expect(screen.queryByText('正在理解业务问题')).toBeNull();
    expect(screen.queryByText('正在查询经营数据')).toBeNull();
    expect(screen.queryByText('正在整理业务结论')).toBeNull();
    expect(screen.queryByText(/AI 正在/)).toBeNull();
  });
});
