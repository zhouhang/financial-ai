import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { WsOutgoing } from '../../src/types';

const wsMockState = vi.hoisted(() => ({
  sendMessageMock: vi.fn(() => true),
  onMessage: undefined as ((data: WsOutgoing) => void) | undefined,
}));
const conversationListResponses = vi.hoisted(() => [] as unknown[]);

vi.mock('../../src/hooks/useWebSocket', () => ({
  useWebSocket: (options: { onMessage?: (data: WsOutgoing) => void }) => {
    wsMockState.onMessage = options.onMessage;
    return {
      status: 'connected',
      sendMessage: wsMockState.sendMessageMock,
      connect: vi.fn(),
      disconnect: vi.fn(),
    };
  },
}));

function setConversationListResponses(...responses: unknown[]) {
  conversationListResponses.splice(0, conversationListResponses.length, ...responses);
}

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

      if (url === '/api/conversations') {
        const nextResponse = conversationListResponses.shift() ?? { success: true, conversations: [] };
        return mockJsonResponse(nextResponse);
      }

      if (url.startsWith('/api/conversations/')) {
        return mockJsonResponse({ success: true, conversation: null });
      }

      if (url === '/api/proc/list_user_tasks') {
        return mockJsonResponse({ success: true, tasks: [] });
      }

      return mockJsonResponse({});
    }),
  );
}

async function renderApp() {
  vi.resetModules();
  const { default: App } = await import('../../src/App');
  return render(<App />);
}

function getSidebar(container: HTMLElement): HTMLElement {
  const sidebar = container.querySelector('aside');
  expect(sidebar).toBeTruthy();
  return sidebar as HTMLElement;
}

describe('conversation draft and task title UX', () => {
  beforeEach(() => {
    wsMockState.sendMessageMock.mockClear();
    wsMockState.onMessage = undefined;
    setConversationListResponses({ success: true, conversations: [] });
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

  it('keeps empty drafts out of sidebar history while switching primary sections', async () => {
    const { container } = await renderApp();
    const sidebar = getSidebar(container);

    await waitFor(() => {
      expect(screen.getByText('开始一条财务对话')).toBeInTheDocument();
    });

    fireEvent.click(within(sidebar).getByRole('button', { name: '开启新对话' }));
    expect(screen.getByText('开始一条财务对话')).toBeInTheDocument();
    expect(within(sidebar).queryByText('新对话')).not.toBeInTheDocument();

    fireEvent.click(within(sidebar).getByRole('button', { name: '数据连接' }));
    await waitFor(() => {
      expect(within(sidebar).queryByText('新对话')).not.toBeInTheDocument();
    });

    fireEvent.click(within(sidebar).getByRole('button', { name: '对话' }));
    await waitFor(() => {
      expect(screen.getByText('开始一条财务对话')).toBeInTheDocument();
    });
    expect(within(sidebar).queryByText('新对话')).not.toBeInTheDocument();
  }, 20000);

  it('shows only the recon center task entry and hides removed task groups', async () => {
    const { container } = await renderApp();
    const sidebar = getSidebar(container);

    await waitFor(() => {
      expect(within(sidebar).getByRole('button', { name: /对账中心/ })).toBeInTheDocument();
    });

    expect(within(sidebar).queryByText('整理数据')).not.toBeInTheDocument();
    expect(within(sidebar).queryByText('数据整理')).not.toBeInTheDocument();
    expect(within(sidebar).queryByText('上传文件整理')).not.toBeInTheDocument();
    expect(within(sidebar).queryByText('数据对账')).not.toBeInTheDocument();
    expect(within(sidebar).queryByText('上传文件对账')).not.toBeInTheDocument();
  }, 20000);
});
