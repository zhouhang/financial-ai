import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { BrowserTemplateAuthoringWorkspace } from '../../src/components/browserAuthoring/BrowserTemplateAuthoringWorkspace';
import { BrowserAuthoringViewport } from '../../src/components/browserAuthoring/BrowserAuthoringViewport';
import type { BrowserAuthoringSession } from '../../src/components/browserAuthoring/types';
import { useBrowserAuthoringSession } from '../../src/components/browserAuthoring/useBrowserAuthoringSession';

class FakeAuthoringWebSocket {
  static latest: FakeAuthoringWebSocket | undefined;
  static instances: FakeAuthoringWebSocket[] = [];
  static authoritativeStatus = '';
  static autoOpen = true;
  static readonly OPEN = 1;

  readyState = FakeAuthoringWebSocket.OPEN;
  onopen: (() => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  send = vi.fn();
  close = vi.fn(() => this.onclose?.({ code: 1000, reason: '' } as CloseEvent));

  constructor(public readonly url: string) {
    FakeAuthoringWebSocket.latest = this;
    FakeAuthoringWebSocket.instances.push(this);
    if (FakeAuthoringWebSocket.autoOpen) queueMicrotask(() => this.onopen?.());
  }

  message(payload: object) {
    const event = payload as { type?: string; status?: string };
    if (event.type?.endsWith('status') && event.status) FakeAuthoringWebSocket.authoritativeStatus = event.status;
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

function currentSessionResponse(base = sessionResponse) {
  return {
    ...base,
    session: {
      ...base.session,
      status: FakeAuthoringWebSocket.authoritativeStatus || base.session.status,
    },
  };
}

function mockApi(options: {
  session?: typeof sessionResponse;
  validations?: unknown[];
  confirm?: Record<string, unknown>;
  publish?: Record<string, unknown>;
} = {}) {
  return vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === '/api/browser-template-authoring/sessions/s1' && !init?.method) {
      return jsonResponse(currentSessionResponse(options.session || sessionResponse));
    }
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

async function startWorkspace(waitForHydration = true, onClose = () => {}) {
  render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={onClose} />);
  fireEvent.change(screen.getByLabelText('模板目标'), { target: { value: '采集订单' } });
  fireEvent.click(screen.getByRole('button', { name: '开始制作' }));
  await screen.findByText('实时浏览器');
  if (waitForHydration) {
    await waitFor(() => {
      const calls = vi.mocked(fetch).mock.calls;
      expect(calls.some(([url]) => url === '/api/browser-template-authoring/sessions/s1')).toBe(true);
      expect(calls.some(([url]) => String(url).endsWith('/validations'))).toBe(true);
    });
    await act(async () => { await Promise.resolve(); });
  }
}

function SessionHarness({ session, streamToken }: { session: BrowserAuthoringSession; streamToken: string }) {
  const authoring = useBrowserAuthoringSession('token', session, streamToken);
  return (
    <div>
      <div>{`${authoring.session?.id || 'none'}:${authoring.session?.status || 'none'}:${authoring.hydrationStatus}`}</div>
      <div>{`connection:${authoring.connectionStatus}`}</div>
      <div>{authoring.error}</div>
      <div>{authoring.validations.map((validation) => validation.error_message || validation.status).join('|')}</div>
      <button type="button" onClick={() => void authoring.retryHydration()}>retry hydration</button>
      <button type="button" onClick={authoring.markSessionPublished}>mark published</button>
    </div>
  );
}

beforeEach(() => {
  FakeAuthoringWebSocket.latest = undefined;
  FakeAuthoringWebSocket.instances = [];
  FakeAuthoringWebSocket.authoritativeStatus = '';
  FakeAuthoringWebSocket.autoOpen = true;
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
  it('人工接管粘贴按一次完整输入发送', () => {
    const onInput = vi.fn();
    render(
      <BrowserAuthoringViewport
        frame={{ mime: 'image/jpeg', data: 'AA==', width: 100, height: 80 }}
        connectionStatus="connected"
        interactive
        onInput={onInput}
      />,
    );
    const viewport = screen.getByAltText('实时浏览器画面').parentElement;
    expect(viewport).not.toBeNull();

    fireEvent.keyDown(viewport!, { key: 'v', ctrlKey: true });
    fireEvent.paste(viewport!, {
      clipboardData: { getData: () => 'alice@example.com' },
    });

    expect(onInput).toHaveBeenCalledTimes(1);
    expect(onInput).toHaveBeenCalledWith({ kind: 'type', text: 'alice@example.com' });
  });

  it('通过自然语言创建会话并打开全屏工作台', async () => {
    await startWorkspace();
    expect(screen.getAllByText('采集订单').length).toBeGreaterThan(0);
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

  it('安全验证时明确提示 Agent 已停止并等待远程接管', async () => {
    await startWorkspace();

    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'authoring_status',
      status: 'human_control',
      control_actor: 'admin',
      message: 'Agent 已停止操作，正在发送远程接管链接',
    }));

    expect(await screen.findByText('Agent 已停止操作，正在发送远程接管链接')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '交还 Agent' })).toBeInTheDocument();
    expect(screen.getByLabelText('给 Agent 发送消息')).toBeDisabled();
  });

  it('创建请求超时后停止转圈并允许重试', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(() => {})));
    render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={() => {}} />);

    fireEvent.change(screen.getByLabelText('模板目标'), { target: { value: '采集订单' } });
    fireEvent.click(screen.getByRole('button', { name: '开始制作' }));
    expect(screen.getByRole('button', { name: '开始制作' })).toBeDisabled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_001);
    });

    expect(screen.getByText('连接 browser-agent 超时，请检查本地采集端后重试')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '开始制作' })).toBeEnabled();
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

  it('安全拦截显示明确提示且不展示服务端原始错误', async () => {
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'error',
      code: 'unsafe_authoring_event',
      error: 'token=secret private stack trace',
    }));

    expect(await screen.findByText('登录信息脱敏校验未通过，模板制作已安全停止，请重新开始')).toBeInTheDocument();
    expect(screen.queryByText(/token=secret|private stack trace/)).not.toBeInTheDocument();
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


  it('相同 candidate 在新 instruction revision 会重新自动确认和重放', async () => {
    const fetchMock = mockApi();
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    const candidate = { task: 'orders', fields: ['id', 'amount'] };
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate',
      instruction_revision: 1,
      result_contract: candidate,
    }));
    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1);
    });

    act(() => {
      FakeAuthoringWebSocket.latest?.message({
        type: 'authoring_status',
        status: 'exploring',
        instruction_revision: 2,
      });
      FakeAuthoringWebSocket.latest?.message({
        type: 'result_candidate',
        instruction_revision: 2,
        result_contract: candidate,
      });
    });

    await waitFor(() => {
      expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/confirm-result'))).toHaveLength(2);
      expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(2);
    });
  });


  it('业务等价但 object 字段顺序不同的 candidate 共享同一个幂等 key', async () => {
    const fetchMock = mockApi();
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate',
      result_contract: { task: 'orders', options: { page: 1, filters: { status: 'paid', channel: 'web' } }, fields: ['id', 'amount'] },
    }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1));
    act(() => {
      FakeAuthoringWebSocket.latest?.message({
        type: 'result_candidate',
        result_contract: { fields: ['id', 'amount'], options: { filters: { channel: 'web', status: 'paid' }, page: 1 }, task: 'orders' },
      });
    });

    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1));
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/confirm-result'))).toHaveLength(1);
  });

  it('同 candidate REST 失败后只允许通过显式按钮重试且不泄露原始错误', async () => {
    let confirmAttempts = 0;
    const fetchMock = mockApi();
    fetchMock.mockImplementation((url: string) => {
      if (url === '/api/browser-template-authoring/sessions/s1') return jsonResponse(currentSessionResponse());
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      if (url.endsWith('/confirm-result')) {
        confirmAttempts += 1;
        if (confirmAttempts === 1) return jsonResponse({ detail: 'token=secret profile=private stack trace' }, false);
        return jsonResponse({ draft: {
          playbook_body: { title: '重试成功模板' },
          generation_summary: { summary: '显式重试后生成' },
        } });
      }
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    const candidate = { task: 'retry-orders' };
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: candidate }));

    expect(await screen.findByText('模板生成与验证启动失败，请重试')).toBeInTheDocument();
    expect(screen.queryByText(/token=secret|profile=private|stack trace/)).not.toBeInTheDocument();
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(confirmAttempts).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: '重试生成与验证' }));
    await waitFor(() => expect(confirmAttempts).toBe(2));
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1);
    expect(await screen.findByText('正在自动重放并验证模板')).toBeInTheDocument();
  });

  it('不同 candidate 串行处理，过期 confirm 不启动 replay 且摘要来自最新 candidate', async () => {
    let resolveCandidateA: ((response: Response) => void) | undefined;
    const fetchMock = mockApi();
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/browser-template-authoring/sessions/s1' && !init?.method) return jsonResponse(currentSessionResponse());
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      if (url.endsWith('/confirm-result')) {
        const body = JSON.parse(String(init?.body || '{}')) as { result_contract?: { version?: string } };
        if (body.result_contract?.version === 'A') {
          return new Promise<Response>((resolve) => { resolveCandidateA = resolve; });
        }
        return jsonResponse({ draft: {
          playbook_body: { title: '候选 B 模板' },
          generation_summary: { summary: '只保留候选 B 的业务摘要' },
        } });
      }
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate', result_contract: { task: 'orders', version: 'A' },
    }));
    await waitFor(() => expect(resolveCandidateA).toBeDefined());
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate', result_contract: { task: 'orders', version: 'B' },
    }));
    await act(async () => resolveCandidateA?.(await jsonResponse({ draft: {
      playbook_body: { title: '候选 A 模板' },
      generation_summary: { summary: '不得展示候选 A 摘要' },
    } })));

    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/confirm-result'))).toHaveLength(2));
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1);
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'authoring_status', status: 'ready_to_publish' }));
    expect(await screen.findByText('候选 B 模板')).toBeInTheDocument();
    expect(screen.getByText('只保留候选 B 的业务摘要')).toBeInTheDocument();
    expect(screen.queryByText(/候选 A/)).not.toBeInTheDocument();
  });

  it('只收到真实 success validation 事件时主动 hydrate，并等待权威 ready_to_publish 后允许发布', async () => {
    let sessionReads = 0;
    const fetchMock = mockApi();
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/browser-template-authoring/sessions/s1' && !init?.method) {
        sessionReads += 1;
        return jsonResponse({
          session: {
            ...sessionResponse.session,
            status: sessionReads >= 2 ? 'ready_to_publish' : 'connecting_agent',
          },
        });
      }
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      if (url.endsWith('/confirm-result')) return jsonResponse({ draft: {
        playbook_body: { title: '订单采集模板' },
        generation_summary: { summary: '登录后台并采集订单号、金额和状态' },
      } });
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: { task: 'orders' } }));
    await screen.findByText('正在自动重放并验证模板');
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'validation_result', validation_type: 'replay', browser_profile_reference: 'private-account-profile',
      draft_revision: 7, status: 'success', result_summary: { rows: 12 },
    }));
    expect(await screen.findByText('模板验证通过')).toBeInTheDocument();
    expect(sessionReads).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('订单采集模板')).toBeInTheDocument();
    expect(screen.getByText('登录后台并采集订单号、金额和状态')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '发布模板' })).toBeEnabled();
    expect(screen.queryByText('private-account-profile')).not.toBeInTheDocument();
  });

  it('可发布后发送纠正立即失效旧结果并回到生成状态', async () => {
    const fetchMock = mockApi();
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'authoring_status', status: 'ready_to_publish', revision: 10,
    }));
    expect(await screen.findByRole('button', { name: '发布模板' })).toBeEnabled();

    fireEvent.change(screen.getByLabelText('给 Agent 发送消息'), {
      target: { value: '改为下载最新一封电子发票' },
    });
    fireEvent.click(screen.getByRole('button', { name: '发送消息' }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/browser-template-authoring/sessions/s1/messages',
      expect.objectContaining({ method: 'POST' }),
    ));
    expect(screen.queryByRole('button', { name: '发布模板' })).not.toBeInTheDocument();
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'authoring_status', status: 'exploring', revision: 11,
    }));
    expect(screen.queryByRole('button', { name: '发布模板' })).not.toBeInTheDocument();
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
    expect(await screen.findByText('模板验证失败，请继续修复')).toBeInTheDocument();
    expect(screen.queryByText(/登录后未找到|internal-step-42|private-account-profile|private stack/)).not.toBeInTheDocument();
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
    await startWorkspace(false);
    expect(await screen.findByText('模板验证通过')).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/validations')).length).toBeGreaterThanOrEqual(1);
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/confirm-result'))).toBe(false);
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/start-replay'))).toBe(false);
    vi.useFakeTimers();
    act(() => FakeAuthoringWebSocket.latest?.onclose?.({ code: 1006, reason: '' } as CloseEvent));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
      await Promise.resolve();
    });
    expect(FakeAuthoringWebSocket.instances.length).toBeGreaterThan(1);
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/validations')).length).toBeGreaterThanOrEqual(2);
  });

  it('初始 hydration 长时间 pending 时仍先建立 WS，并处理期间收到的 result_candidate', async () => {
    let resolveSession: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/browser-template-authoring/sessions/s1') {
        return new Promise<Response>((resolve) => { resolveSession = resolve; });
      }
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      if (url.endsWith('/confirm-result')) return jsonResponse({ draft: {
        playbook_body: { title: '订单修复模板' },
        generation_summary: { summary: '根据最新候选结果重新生成' },
      } });
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true, status: 'validating' });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace(false);
    await waitFor(() => expect(resolveSession).toBeDefined());
    expect(FakeAuthoringWebSocket.instances).toHaveLength(1);

    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate', result_contract: { task: 'orders', version: 'arrived-during-hydration' },
    }));
    await act(async () => resolveSession?.(await jsonResponse({
      session: { ...sessionResponse.session, status: 'connecting_agent' },
    })));

    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1));
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/confirm-result'))).toHaveLength(1);
  });

  it('session 切换后忽略前一 session 延迟返回的 hydration', async () => {
    let resolveOldSession: ((response: Response) => void) | undefined;
    let resolveOldValidations: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/browser-template-authoring/sessions/s-old') {
        return new Promise<Response>((resolve) => { resolveOldSession = resolve; });
      }
      if (url === '/api/browser-template-authoring/sessions/s-old/validations') {
        return new Promise<Response>((resolve) => { resolveOldValidations = resolve; });
      }
      if (url === '/api/browser-template-authoring/sessions/s-new') {
        return jsonResponse({ session: { id: 's-new', status: 'result_review', natural_language_goal: '新任务' } });
      }
      if (url === '/api/browser-template-authoring/sessions/s-new/validations') {
        return jsonResponse({ validations: [] });
      }
      return jsonResponse({ success: true });
    });
    vi.stubGlobal('fetch', fetchMock);
    const oldSession = { id: 's-old', status: 'connecting_agent', natural_language_goal: '旧任务' };
    const newSession = { id: 's-new', status: 'connecting_agent', natural_language_goal: '新任务' };
    const view = render(<SessionHarness session={oldSession} streamToken="old-token" />);
    await waitFor(() => expect(resolveOldSession).toBeDefined());

    view.rerender(<SessionHarness session={newSession} streamToken="new-token" />);
    expect(await screen.findByText('s-new:result_review:ready')).toBeInTheDocument();

    await act(async () => {
      resolveOldSession?.(await jsonResponse({
        session: { id: 's-old', status: 'ready_to_publish', natural_language_goal: '旧任务' },
      }));
      resolveOldValidations?.(await jsonResponse({ validations: [] }));
    });
    expect(screen.getByText('s-new:result_review:ready')).toBeInTheDocument();
    expect(screen.queryByText(/s-old:ready_to_publish/)).not.toBeInTheDocument();
  });

  it('权威 result_review 会处理首次新 candidate，不受历史 failed replay 阻塞且重复事件幂等', async () => {
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/browser-template-authoring/sessions/s1' && !init?.method) {
        return jsonResponse({ session: { ...sessionResponse.session, status: 'result_review' } });
      }
      if (url.endsWith('/validations')) {
        return jsonResponse({ validations: [{
          id: 'old-validation', validation_type: 'replay', browser_profile_reference: 'private-profile',
          draft_revision: 3, status: 'failed', error_message: '上一轮验证失败',
          completed_at: '2026-07-17T09:00:00Z',
        }] });
      }
      if (url.endsWith('/confirm-result')) return jsonResponse({ draft: {
        playbook_body: { title: '修复后的订单模板' },
        generation_summary: { summary: '修复入口后重新采集订单' },
      } });
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true, status: 'validating' });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    const candidate = { task: 'orders', version: 'fixed-after-reconnect' };

    act(() => {
      FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: candidate });
      FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: candidate });
    });

    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1));
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/confirm-result'))).toHaveLength(1);
  });

  it('从 GET session events 恢复最新 result_candidate 并继续自动流程', async () => {
    const candidate = { task: 'orders', version: 'durable-after-disconnect' };
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/browser-template-authoring/sessions/s1' && !init?.method) {
        return jsonResponse({
          session: { ...sessionResponse.session, status: 'result_review' },
          events: [
            {
              sequence_no: 4,
              event_type: 'result_candidate',
              event_summary: {
                instruction_revision: 1,
                result_contract: { task: 'orders', version: 'stale' },
              },
            },
            {
              sequence_no: 7,
              event_type: 'result_candidate',
              event_summary: { instruction_revision: 1, result_contract: candidate },
            },
            {
              sequence_no: 9,
              event_type: 'result_candidate',
              event_summary: {
                instruction_revision: 2,
                result_contract: { task: 'orders', version: 'wrong-revision' },
              },
            },
          ],
        });
      }
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      if (url.endsWith('/confirm-result')) return jsonResponse({ draft: {
        playbook_body: { title: '断连恢复模板' },
        generation_summary: { summary: '从持久化候选恢复生成' },
      } });
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true, status: 'validating' });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);

    await startWorkspace();

    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1));
    const confirmCall = fetchMock.mock.calls.find(([url]) => url.endsWith('/confirm-result'));
    expect(JSON.parse(String(confirmCall?.[1]?.body))).toEqual({ result_contract: candidate });
  });

  it('replayed 旧 paused 状态不会压过 GET 的权威 result_review', async () => {
    let resolveSession: ((response: Response) => void) | undefined;
    vi.stubGlobal('fetch', vi.fn().mockImplementation((url: string) => {
      if (url === '/api/browser-template-authoring/sessions/s1') {
        return new Promise<Response>((resolve) => { resolveSession = resolve; });
      }
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      return jsonResponse({ success: true });
    }));
    render(<SessionHarness session={sessionResponse.session} streamToken="stream-token" />);
    await waitFor(() => expect(resolveSession).toBeDefined());

    act(() => {
      FakeAuthoringWebSocket.latest?.message({
        type: 'status', status: 'paused', revision: 1, replayed: true,
      });
      FakeAuthoringWebSocket.latest?.message({
        type: 'result_candidate', revision: 2, replayed: true,
        result_contract: { task: 'orders', version: 'durable' },
      });
    });
    await act(async () => resolveSession?.(await jsonResponse({
      session: { ...sessionResponse.session, status: 'result_review' },
      events: [{
        sequence_no: 8,
        event_type: 'result_candidate',
        event_summary: { result_contract: { task: 'orders', version: 'durable' } },
      }],
    })));

    expect(await screen.findByText('s1:result_review:ready')).toBeInTheDocument();
  });

  it('不同 id 的同一业务 validation 只保留时间最新记录', async () => {
    const validationSession = { id: 'validation-session', status: 'validating', natural_language_goal: '验证任务' };
    vi.stubGlobal('fetch', vi.fn().mockImplementation((url: string) => {
      if (url.endsWith('/validations')) return jsonResponse({ validations: [
        {
          id: 'validation-old', validation_type: 'replay', browser_profile_reference: 'private-profile',
          draft_revision: 3, status: 'success', completed_at: '2026-07-17T09:00:00Z',
        },
        {
          id: 'validation-new', validation_type: 'replay', browser_profile_reference: 'private-profile',
          draft_revision: 3, status: 'failed', error_message: 'latest-secret-error', completed_at: '2026-07-17T10:00:00Z',
        },
      ] });
      return jsonResponse({ session: validationSession });
    }));
    render(<SessionHarness session={validationSession} streamToken="validation-token" />);

    expect(await screen.findByText('latest-secret-error')).toBeInTheDocument();
    expect(screen.queryByText(/^success$/)).not.toBeInTheDocument();
  });

  it('验证失败后 Agent 提交不同 candidate 会启动新的自动确认周期', async () => {
    const fetchMock = mockApi();
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate', result_contract: { task: 'orders', version: 1 },
    }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/confirm-result'))).toHaveLength(1));
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'validation_result', validation_type: 'replay', browser_profile_reference: 'private-profile',
      draft_revision: 1, status: 'failed', error_message: '需要修复入口',
    }));
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate', result_contract: { task: 'orders', version: 2 },
    }));

    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/confirm-result'))).toHaveLength(2));
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(2);
  });

  it('hydration 失败显示固定错误，显式重试成功后恢复 candidate 流程', async () => {
    let hydrationFailuresRemaining = 2;
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if ((url === '/api/browser-template-authoring/sessions/s1' && !init?.method) || url.endsWith('/validations')) {
        if (hydrationFailuresRemaining > 0) {
          hydrationFailuresRemaining -= 1;
          return jsonResponse({ detail: 'token=secret profile=private hydration stack' }, false);
        }
        if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
        return jsonResponse({ session: { ...sessionResponse.session, status: 'result_review' } });
      }
      if (url.endsWith('/confirm-result')) return jsonResponse({ draft: {
        playbook_body: { title: '恢复后的模板' }, generation_summary: { summary: '连接恢复后继续生成' },
      } });
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'result_candidate', result_contract: { task: 'unknown-hydration-state' },
    }));

    expect(await screen.findByText('连接状态恢复失败，请重试')).toBeInTheDocument();
    expect(screen.queryByText(/token=secret|profile=private|hydration stack/)).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/confirm-result'))).toBe(false);
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/start-replay'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: '重试连接状态' }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/start-replay'))).toHaveLength(1));
  });

  it('session 切换后旧 WebSocket 排队的 message 和 error 均被忽略', async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      if (url.includes('/s-old')) return jsonResponse({ session: { id: 's-old', status: 'connecting_agent', natural_language_goal: '旧任务' } });
      return jsonResponse({ session: { id: 's-new', status: 'connecting_agent', natural_language_goal: '新任务' } });
    });
    vi.stubGlobal('fetch', fetchMock);
    const oldSession = { id: 's-old', status: 'connecting_agent', natural_language_goal: '旧任务' };
    const newSession = { id: 's-new', status: 'connecting_agent', natural_language_goal: '新任务' };
    const view = render(<SessionHarness session={oldSession} streamToken="old-token" />);
    await screen.findByText('s-old:connecting_agent:ready');
    const oldSocket = FakeAuthoringWebSocket.latest;

    view.rerender(<SessionHarness session={newSession} streamToken="new-token" />);
    await screen.findByText('s-new:connecting_agent:ready');
    act(() => {
      oldSocket?.message({ type: 'authoring_status', status: 'ready_to_publish' });
      oldSocket?.onerror?.();
    });

    expect(screen.getByText('s-new:connecting_agent:ready')).toBeInTheDocument();
    expect(screen.queryByText('实时连接暂时不可用，正在重试')).not.toBeInTheDocument();
  });

  it('连续连接失败达到上限后停止创建 WebSocket 并显示固定错误', async () => {
    vi.useFakeTimers();
    FakeAuthoringWebSocket.autoOpen = false;
    render(<SessionHarness
      session={{ id: 'bounded-reconnect', status: 'connecting_agent', natural_language_goal: '重连测试' }}
      streamToken="bounded-token"
    />);
    await act(async () => { await Promise.resolve(); });
    expect(FakeAuthoringWebSocket.instances).toHaveLength(1);

    const delays = [500, 1000, 2000, 4000, 8000];
    for (const [index, delay] of delays.entries()) {
      act(() => FakeAuthoringWebSocket.latest?.onclose?.({ code: 1006, reason: 'raw reconnect reason' } as CloseEvent));
      await act(async () => { await vi.advanceTimersByTimeAsync(delay); });
      expect(FakeAuthoringWebSocket.instances).toHaveLength(index + 2);
    }
    act(() => FakeAuthoringWebSocket.latest?.onclose?.({ code: 1006, reason: 'token=secret final reason' } as CloseEvent));
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });

    expect(FakeAuthoringWebSocket.instances).toHaveLength(6);
    expect(screen.getByText('connection:closed')).toBeInTheDocument();
    expect(screen.getByText('实时连接已中断，请关闭后重新打开模板制作')).toBeInTheDocument();
    expect(screen.queryByText(/token=secret|raw reconnect reason|final reason/)).not.toBeInTheDocument();
  });

  it('永久 WebSocket close code 立即停止且不泄露服务端 reason', async () => {
    vi.useFakeTimers();
    FakeAuthoringWebSocket.autoOpen = false;
    render(<SessionHarness
      session={{ id: 'permanent-close', status: 'connecting_agent', natural_language_goal: '鉴权测试' }}
      streamToken="permanent-token"
    />);
    await act(async () => { await Promise.resolve(); });
    expect(FakeAuthoringWebSocket.instances).toHaveLength(1);

    act(() => FakeAuthoringWebSocket.latest?.onclose?.({ code: 4401, reason: 'token=secret policy details' } as CloseEvent));
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });

    expect(FakeAuthoringWebSocket.instances).toHaveLength(1);
    expect(screen.getByText('connection:closed')).toBeInTheDocument();
    expect(screen.getByText('实时连接已中断，请关闭后重新打开模板制作')).toBeInTheDocument();
    expect(screen.queryByText(/token=secret|policy details/)).not.toBeInTheDocument();
  });

  it('永久断线后工作台禁用实时控件、保留未发送消息，但仍可通过 REST 取消', async () => {
    const fetchMock = mockApi();
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace();
    const messageInput = screen.getByLabelText('给 Agent 发送消息');
    fireEvent.change(messageInput, { target: { value: '这段未发送内容必须保留' } });

    act(() => FakeAuthoringWebSocket.latest?.onclose?.({
      code: 4403,
      reason: 'token=secret forbidden policy',
    } as CloseEvent));

    expect(await screen.findByText('实时连接已中断，请关闭后重新打开模板制作')).toBeInTheDocument();
    expect(messageInput).toHaveValue('这段未发送内容必须保留');
    expect(messageInput).toBeDisabled();
    expect(screen.getByRole('button', { name: '发送消息' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '暂停制作' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '接管浏览器' })).toBeDisabled();
    const cancelButton = screen.getByRole('button', { name: '取消制作' });
    expect(cancelButton).toBeEnabled();

    fireEvent.click(cancelButton);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/browser-template-authoring/sessions/s1/cancel',
      expect.objectContaining({ method: 'POST' }),
    ));
    expect(screen.queryByText(/token=secret|forbidden policy/)).not.toBeInTheDocument();
  });

  it.each(['顶部 X', 'Escape'])(
    '%s 关闭未终态工作台时等待 REST cancel 成功后再调用父级 onClose',
    async (closeMethod) => {
      let resolveCancel: ((response: Response) => void) | undefined;
      const onClose = vi.fn();
      const baseFetch = mockApi();
      const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
        if (url.endsWith('/cancel')) {
          return new Promise<Response>((resolve) => { resolveCancel = resolve; });
        }
        return baseFetch(url, init);
      });
      vi.stubGlobal('fetch', fetchMock);
      await startWorkspace(true, onClose);

      if (closeMethod === '顶部 X') {
        fireEvent.click(screen.getByRole('button', { name: '关闭模板制作工作台' }));
      } else {
        fireEvent.keyDown(screen.getByRole('dialog', { name: '浏览器模板制作工作台' }), {
          key: 'Escape',
        });
      }

      await waitFor(() => expect(resolveCancel).toBeDefined());
      expect(onClose).not.toHaveBeenCalled();
      expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/cancel'))).toHaveLength(1);
      await act(async () => resolveCancel?.(await jsonResponse({
        success: true,
        session: { ...sessionResponse.session, status: 'cancelled' },
      })));
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    },
  );

  it('关闭 cancel 失败时保留工作台并明确提示 browser-agent 尚未清理', async () => {
    const onClose = vi.fn();
    const baseFetch = mockApi();
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url.endsWith('/cancel')) {
        return jsonResponse({ detail: 'credential=raw-secret cleanup stack' }, false);
      }
      return baseFetch(url, init);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace(true, onClose);

    fireEvent.click(screen.getByRole('button', { name: '关闭模板制作工作台' }));

    expect(await screen.findByText('关闭失败，browser-agent 会话尚未确认清理，请重试')).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog', { name: '浏览器模板制作工作台' })).toBeInTheDocument();
    expect(screen.queryByText(/raw-secret|cleanup stack/)).not.toBeInTheDocument();
  });

  it('创建请求未返回时关闭会等待 session ID，并在父级 onClose 前 REST cancel', async () => {
    let resolveCreation: ((response: Response) => void) | undefined;
    const onClose = vi.fn();
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/browser-template-authoring/sessions' && init?.method === 'POST') {
        return new Promise<Response>((resolve) => { resolveCreation = resolve; });
      }
      if (url === '/api/browser-template-authoring/sessions/s1') {
        return jsonResponse({ session: sessionResponse.session, events: [] });
      }
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      return jsonResponse({ success: true });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={onClose} />);
    fireEvent.change(screen.getByLabelText('模板目标'), { target: { value: '采集订单' } });
    fireEvent.click(screen.getByRole('button', { name: '开始制作' }));
    fireEvent.click(screen.getByRole('button', { name: '关闭模板制作工作台' }));

    expect(onClose).not.toHaveBeenCalled();
    await act(async () => resolveCreation?.(await jsonResponse(sessionResponse)));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/browser-template-authoring/sessions/s1/cancel',
      expect.objectContaining({ method: 'POST' }),
    ));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('completed 终态关闭只调用父级 onClose，不发送反向 cancel', async () => {
    const onClose = vi.fn();
    const terminalSession = {
      id: 'completed-session',
      status: 'completed',
      natural_language_goal: '已完成任务',
      browser_agent_id: 'browser-agent-1',
    };
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      return jsonResponse({ session: terminalSession, stream_token: 'terminal-token' });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<BrowserTemplateAuthoringWorkspace authToken="token" onClose={onClose} />);
    fireEvent.change(screen.getByLabelText('模板目标'), { target: { value: '已完成任务' } });
    fireEvent.click(screen.getByRole('button', { name: '开始制作' }));
    await screen.findByText('实时浏览器');

    fireEvent.click(screen.getByRole('button', { name: '关闭模板制作工作台' }));

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/cancel'))).toBe(false);
  });

  it.each(['completed', 'cancelled', 'failed', 'published'])(
    'create 返回已知初始终态 %s 时不创建 WebSocket',
    async (status) => {
      const terminalSession = {
        id: `terminal-${status}`,
        status,
        natural_language_goal: '终态会话',
      };
      vi.stubGlobal('fetch', vi.fn().mockImplementation((url: string) => {
        if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
        return jsonResponse({ session: terminalSession });
      }));

      render(<SessionHarness session={terminalSession} streamToken="terminal-token" />);

      expect(await screen.findByText(`terminal-${status}:${status}:ready`)).toBeInTheDocument();
      expect(FakeAuthoringWebSocket.instances).toHaveLength(0);
    },
  );

  it('发布成功后进入 published 终态、停止连接并由完成或 Escape 关闭工作台', async () => {
    let resolvePublish: ((response: Response) => void) | undefined;
    const onClose = vi.fn();
    const fetchMock = mockApi();
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url.endsWith('/publish')) return new Promise<Response>((resolve) => { resolvePublish = resolve; });
      if (url.endsWith('/validations')) return jsonResponse({ validations: [] });
      if (url === '/api/browser-template-authoring/sessions/s1' && !init?.method) {
        return jsonResponse(currentSessionResponse());
      }
      if (url.endsWith('/confirm-result')) return jsonResponse({ draft: {
        playbook_body: { title: '订单采集模板' }, generation_summary: { summary: '采集订单业务字段' },
      } });
      if (url.endsWith('/start-replay')) return jsonResponse({ success: true });
      return jsonResponse(sessionResponse);
    });
    vi.stubGlobal('fetch', fetchMock);
    await startWorkspace(true, onClose);
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'result_candidate', result_contract: { task: 'orders' } }));
    await screen.findByText('正在自动重放并验证模板');
    act(() => FakeAuthoringWebSocket.latest?.message({
      type: 'validation_result', validation_type: 'replay', browser_profile_reference: 'p', draft_revision: 1, status: 'success',
    }));
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'authoring_status', status: 'ready_to_publish' }));
    fireEvent.click(await screen.findByRole('button', { name: '发布模板' }));
    expect(screen.getByRole('button', { name: '正在发布模板' })).toBeDisabled();
    act(() => FakeAuthoringWebSocket.latest?.message({ type: 'authoring_status', status: 'exploring' }));
    expect(screen.getByRole('button', { name: '正在发布模板' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '关闭模板制作工作台' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '取消制作' })).toBeDisabled();
    expect(screen.getByLabelText('给 Agent 发送消息')).toBeDisabled();
    expect(screen.getByRole('button', { name: '暂停制作' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '接管浏览器' })).toBeDisabled();
    fireEvent.keyDown(screen.getByRole('dialog', { name: '浏览器模板制作工作台' }), {
      key: 'Escape',
    });
    expect(onClose).not.toHaveBeenCalled();
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/cancel'))).toBe(false);
    await act(async () => resolvePublish?.(await jsonResponse({
      template: { template_key: 'orders', version: 3, display_name: '订单采集模板' },
    })));
    expect(await screen.findByText('模板已发布')).toBeInTheDocument();
    const publishedDialog = screen.getByRole('dialog', { name: '模板已发布' });
    expect(publishedDialog).toHaveAttribute('aria-modal', 'true');
    const doneButton = screen.getByRole('button', { name: '完成' });
    expect(doneButton).toHaveFocus();
    expect(screen.getByText('已发布')).toBeInTheDocument();
    expect(screen.getByLabelText('给 Agent 发送消息')).toBeDisabled();
    expect(screen.getByRole('button', { name: '暂停制作' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '取消制作' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '接管浏览器' })).toBeDisabled();
    expect(FakeAuthoringWebSocket.latest?.close).toHaveBeenCalled();
    expect(screen.getByText('订单采集模板')).toBeInTheDocument();
    expect(screen.getByText('版本 3')).toBeInTheDocument();
    expect(screen.queryByText(/playbook|private/i)).not.toBeInTheDocument();
    expect(fireEvent.keyDown(doneButton, { key: 'Tab' })).toBe(false);
    expect(doneButton).toHaveFocus();
    expect(fireEvent.keyDown(doneButton, { key: 'Tab', shiftKey: true })).toBe(false);
    expect(doneButton).toHaveFocus();
    fireEvent.click(doneButton);
    expect(onClose).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(publishedDialog, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/cancel'))).toBe(false);
  });
});
