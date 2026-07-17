import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { BrowserTemplateAuthoringWorkspace } from '../../src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace';

class FakeAuthoringWebSocket {
  static latest: FakeAuthoringWebSocket | undefined;
  static instances: FakeAuthoringWebSocket[] = [];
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
    FakeAuthoringWebSocket.instances.push(this);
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

function jsonResponse(payload: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => payload } as Response);
}

function mockApi(options: {
  session?: typeof sessionResponse;
  validations?: unknown[];
  confirm?: Record<string, unknown>;
  publish?: Record<string, unknown>;
} = {}) {
  return vi.fn().mockImplementation((url: string) => {
    if (url.endsWith('/validations')) return jsonResponse({ validations: options.validations || [] });
    if (url.endsWith('/confirm-result')) {
      return jsonResponse(options.confirm || {
        draft: {
          revision: 7,
          playbook_body: { title: '订单采集模板', private_rule: 'never-render-this-json' },
          generation_summary: { summary: '登录后台并采集订单号、金额和状态' },
        },
      });
    }
    if (url.endsWith('/start-replay')) return jsonResponse({ success: true, status: 'validating' });
    if (url.endsWith('/publish')) {
      return jsonResponse(options.publish || {
        template: { template_key: 'orders', version: 3, display_name: '订单采集模板' },
      });
    }
    if (url.endsWith('/messages')) return jsonResponse({ success: true });
    return jsonResponse(options.session || sessionResponse);
  });
}

async function startWorkspace() {
  render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={() => {}} />);
  fireEvent.change(screen.getByLabelText('模板目标'), { target: { value: '采集订单' } });
  fireEvent.click(screen.getByRole('button', { name: '开始制作' }));
  await screen.findByText('实时浏览器');
}

beforeEach(() => {
  FakeAuthoringWebSocket.latest = undefined;
  FakeAuthoringWebSocket.instances = [];
  vi.stubGlobal('WebSocket', FakeAuthoringWebSocket);
  vi.stubGlobal('fetch', mockApi());
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('BrowserTemplateAuthoringWorkspace', () => {
  it('通过自然语言创建会话并打开全屏工作台', async () => {
    await startWorkspace();
    expect(screen.getByText('采集订单')).toBeInTheDocument();
    expect(screen.getByText('browser-agent-1')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      '/api/browser-template-authoring/sessions',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          natural_language_goal: '采集订单', mode: 'create', template_key: '', browser_profile_reference: '',
        }),
      }),
    );
    expect(FakeAuthoringWebSocket.latest?.url).toContain('/api/browser-template-authoring/sessions/s1/stream?t=stream-token');
  });

  it('展示流式回复、工具状态和实时浏览器画面', async () => {
    await startWorkspace();
    act(() => {
      FakeAuthoringWebSocket.latest?.message({ type: 'assistant_delta', text: '正在打开订单页面' });
      FakeAuthoringWebSocket.latest?.message({ type: 'tool_started', tool: 'navigate' });
      FakeAuthoringWebSocket.latest?.message({ type: 'frame', frame_id: 1, mime: 'image/jpeg', width: 1200, height: 800, data: 'abc' });
    });
    expect(await screen.findByText('正在打开订单页面')).toBeInTheDocument();
    expect(screen.getByText('navigate')).toBeInTheDocument();
    expect(screen.getByAltText('实时浏览器画面')).toHaveAttribute('src', 'data:image/jpeg;base64,abc');
  });

  it('通过 REST 发送后续自然语言消息', async () => {
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'authoring_status', status: 'exploring' }));
    const messageInput = screen.getByLabelText('给 Agent 发送消息');
    expect(messageInput).not.toBeDisabled();
    fireEvent.change(messageInput, { target: { value: '不是阿里云发票，只要电子发票邮件即可' } });
    fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
    await waitFor(() => expect(fetch).toHaveBeenLastCalledWith(
      '/api/browser-template-authoring/sessions/s1/messages',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ message: '不是阿里云发票，只要电子发票邮件即可' }) }),
    ));
    expect(screen.getByText('不是阿里云发票，只要电子发票邮件即可')).toBeInTheDocument();
  });

  it('自动确认结果后以空 body 启动本账号重放，并隐藏内部控件和 JSON', async () => {
    const fetchMock = mockApi();
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate',
      result_contract: { task: 'orders', private_profile: 'profile-private', secret: 'candidate-json-secret' },
    }));
    await waitFor(() => {
      const urls = fetchMock.mock.calls.map(([url]) => url);
      expect(urls.indexOf('/api/browser-template-authoring/sessions/s1/confirm-result'))
        .toBeLessThan(urls.indexOf('/api/browser-template-authoring/sessions/s1/start-replay'));
    });
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/browser-template-authoring/sessions/s1/start-replay',
      expect.objectContaining({ method: 'POST', body: '{}' }),
    );
    expect(screen.getByText('正在自动重放并验证模板')).toBeInTheDocument();
    expect(screen.queryByText('确认采集结果')).not.toBeInTheDocument();
    expect(screen.queryByText('Playbook 草稿')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '本账号重放' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '抽样验证' })).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText('抽样任务 Profile')).not.toBeInTheDocument();
    expect(screen.queryByText(/profile-private|candidate-json-secret|never-render-this-json/)).not.toBeInTheDocument();
  });

  it('同一个 candidate 重复到达只自动确认和重放一次', async () => {
    const fetchMock = mockApi();
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    const candidate = { task: 'orders', fields: ['id', 'amount'] };
    act(() => {
      FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: candidate });
      FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: candidate });
    });
    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1));
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/confirm-result'))).toHaveLength(1);
  });

  it('重放成功后展示业务摘要并允许发布，不泄露 Profile', async () => {
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: { task: 'orders' } }));
    await screen.findByText('正在自动重放并验证模板');
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'validation_result', validation_type: 'replay', browser_profile_reference: 'private-account-profile',
      draft_revision: 7, status: 'success', result_summary: { rows: 12 },
    }));
    expect(await screen.findByText('订单采集模板')).toBeInTheDocument();
    expect(screen.getByText('登录后台并采集订单号、金额和状态')).toBeInTheDocument();
    expect(screen.getByText('模板验证通过')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '发布模板' })).toBeEnabled();
    expect(screen.queryByText('private-account-profile')).not.toBeInTheDocument();
  });

  it('重放失败只显示业务错误，继续修复聚焦消息输入且不允许发布', async () => {
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: { task: 'orders' } }));
    await screen.findByText('正在自动重放并验证模板');
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'validation_result', validation_type: 'replay', browser_profile_reference: 'private-account-profile',
      draft_revision: 7, status: 'failed', failed_step_id: 'internal-step-42',
      error_message: '登录后未找到订单入口，请告诉 Agent 正确入口后继续修复', stack: 'private stack',
    }));
    expect(await screen.findByText('登录后未找到订单入口，请告诉 Agent 正确入口后继续修复')).toBeInTheDocument();
    expect(screen.queryByText(/internal-step-42|private-account-profile|private stack/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '发布模板' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '继续修复' }));
    expect(screen.getByLabelText('给 Agent 发送消息')).toHaveFocus();
    expect(screen.getByLabelText('给 Agent 发送消息')).not.toBeDisabled();
  });

  it('初始 ready_to_publish 和重连时通过 validations 恢复，不重复确认或重放', async () => {
    const readySession = { ...sessionResponse, session: { ...sessionResponse.session, status: 'ready_to_publish' } };
    const fetchMock = mockApi({
      session: readySession,
      validations: [{ validation_type: 'replay', browser_profile_reference: 'private-profile', draft_revision: 4, status: 'success', result_summary: {} }],
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    expect(await screen.findByText('模板验证通过')).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/validations')).length).toBeGreaterThanOrEqual(1);
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/confirm-result'))).toBe(false);
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/start-replay'))).toBe(false);
    vi.useFakeTimers();
    act(() => FakeAuthoringWebSocket.latest?.onclose?.());
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
      await Promise.resolve();
    });
    expect(FakeAuthoringWebSocket.instances.length).toBeGreaterThan(1);
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/validations')).length).toBeGreaterThanOrEqual(2);
  });

  it('发布期间禁用按钮并在成功后保留发布结果', async () => {
    let resolvePublish: ((response: Response) => void) | undefined;
    const fetchMock = mockApi();
    fetchMock.mockImplementation((url: string) => {
      if (url.endsWith('/publish')) return new Promise<Response>((resolve) => { resolvePublish = resolve; });
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      if (url.endsWith('/confirm-result')) return jsonResponse({ draft: {
        playbook_body: { title: '订单采集模板' }, generation_summary: { summary: '采集订单业务字段' },
      } });
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: { task: 'orders' } }));
    await screen.findByText('正在自动重放并验证模板');
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'validation_result', validation_type: 'replay', browser_profile_reference: 'p', draft_revision: 1, status: 'success',
    }));
    fireEvent.click(await screen.findByRole('button', { name: '发布模板' }));
    expect(screen.getByRole('button', { name: '正在发布模板' })).toBeDisabled();
    await act(async () => resolvePublish?.(await jsonResponse({
      template: { template_key: 'orders', version: 3, display_name: '订单采集模板' },
    })));
    expect(await screen.findByText('模板已发布')).toBeInTheDocument();
    expect(screen.getByText('订单采集模板')).toBeInTheDocument();
    expect(screen.getByText('版本 3')).toBeInTheDocument();
    expect(screen.queryByText(/playbook|private/i)).not.toBeInTheDocument();
  });
});
