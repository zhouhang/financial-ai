import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { BrowserCollectionCreateDialog } from '../../src/components/browserCollection/BrowserCollectionCreateDialog';

function jsonResponse(data: unknown, status = 200): Promise<Response> {
  return Promise.resolve(
    new Response(JSON.stringify(data), {
      status,
      headers: { 'Content-Type': 'application/json' },
    }),
  );
}

const templates = [
  {
    template_key: 'pdd.order',
    version: 1,
    platform_code: 'pdd',
    platform_name: '拼多多',
    business_type: 'order',
    display_name: '拼多多订单',
    task_name_suffix: '拼多多订单',
    description: '采集拼多多店铺订单',
  },
  {
    template_key: 'jd.order',
    version: 1,
    platform_code: 'jd',
    platform_name: '京东',
    business_type: 'order',
    display_name: '京东订单',
    task_name_suffix: '京东订单',
  },
];

const configurations = {
  'pdd.order': {
    template: templates[0],
    credential_schema: { fields: [{ key: 'username' }, { key: 'password' }] },
    recommended_policy: {
      enabled: true,
      lookback_days: 15,
      force_recollect: false,
      ready_after: '11:00',
      window_minutes: 120,
      retry_until: '19:00',
      priority: 50,
    },
  },
  'jd.order': {
    template: templates[1],
    recommended_policy: {
      enabled: true,
      lookback_days: 7,
      force_recollect: false,
      ready_after: '10:30',
      window_minutes: 180,
      retry_until: '18:30',
      priority: 50,
    },
  },
};

const channels = [
  { id: 'channel-1', provider: 'dingtalk_dws', channel_code: 'ding-1', name: '钉钉一', is_enabled: true },
  { id: 'channel-2', provider: 'dingtalk_dws', channel_code: 'ding-2', name: '钉钉二', is_enabled: true },
];

function installFetch(options: { channels?: unknown[] } = {}) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
    const url = String(input);
    if (url === '/api/data-sources/browser-collection/templates') {
      return jsonResponse({ templates });
    }
    if (url.includes('/api/data-sources/browser-collection/templates/') && url.includes('/configuration')) {
      const key = decodeURIComponent(url.split('/templates/')[1].split('/configuration')[0]);
      return jsonResponse(configurations[key as keyof typeof configurations]);
    }
    if (url === '/api/collaboration-channels') {
      return jsonResponse({ channels: options.channels ?? channels });
    }
    if (url === '/api/data-sources/browser-collection/handoff-candidates/search') {
      const body = JSON.parse(String(init?.body || '{}'));
      return jsonResponse({
        candidates: body.query
          ? [{ identifier: 'user-1', display_name: '张三', disambiguation_label: '财务部' }]
          : [],
      });
    }
    if (url === '/api/data-sources/browser-playbook/registrations') {
      return jsonResponse({ success: true, source_id: 'source-1', verification_sync_job_id: 'job-1' });
    }
    return jsonResponse({}, 404);
  });
}

function renderDialog(overrides: Partial<React.ComponentProps<typeof BrowserCollectionCreateDialog>> = {}) {
  return render(
    <BrowserCollectionCreateDialog
      authToken="token-1"
      onClose={vi.fn()}
      onRegistered={vi.fn()}
      {...overrides}
    />,
  );
}

async function selectTemplateAndOwner() {
  fireEvent.change(await screen.findByLabelText('店铺名称'), { target: { value: '万游' } });
  fireEvent.change(screen.getByLabelText('系统模板'), { target: { value: 'pdd.order@1' } });
  await screen.findByText(/回看 15 天/);
  fireEvent.change(screen.getByLabelText('登录账号'), { target: { value: 'pdd-user' } });
  fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'pdd-pass' } });
  fireEvent.change(screen.getByLabelText('人工协作通道'), { target: { value: 'channel-1' } });
  fireEvent.change(screen.getByLabelText('验证码协助人'), { target: { value: '张三' } });
  fireEvent.click(screen.getByRole('button', { name: '搜索协助人' }));
  fireEvent.click(await screen.findByRole('button', { name: /选择 张三/ }));
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('BrowserCollectionCreateDialog', () => {
  it('shows grouped templates and no Playbook editor', async () => {
    installFetch();
    renderDialog();

    expect(await screen.findByRole('option', { name: '拼多多订单' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: '拼多多' })).toBeInTheDocument();
    expect(screen.queryByText(/Playbook JSON/i)).not.toBeInTheDocument();
  });

  it('generates a read-only task name and loads recommended policy', async () => {
    installFetch();
    renderDialog();

    fireEvent.change(await screen.findByLabelText('店铺名称'), { target: { value: '万游' } });
    fireEvent.change(screen.getByLabelText('系统模板'), { target: { value: 'pdd.order@1' } });

    expect(await screen.findByDisplayValue('万游拼多多订单')).toHaveAttribute('readonly');
    expect(screen.getByText(/回看 15 天/)).toBeInTheDocument();
  });

  it('clears the selected assistant when channel changes', async () => {
    installFetch();
    renderDialog();
    await selectTemplateAndOwner();

    expect(screen.getByText('已选择：张三')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('人工协作通道'), { target: { value: 'channel-2' } });
    expect(screen.queryByText('已选择：张三')).not.toBeInTheDocument();
  });

  it('blocks creation without a channel and offers channel configuration', async () => {
    installFetch({ channels: [] });
    const onOpenCollaborationChannels = vi.fn();
    renderDialog({ onOpenCollaborationChannels });

    expect(await screen.findByText('请先配置可用的协作通道')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '创建并验证' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '配置协作通道' }));
    expect(onOpenCollaborationChannels).toHaveBeenCalledOnce();
  });

  it('confirms before replacing a modified policy with another template default', async () => {
    installFetch();
    renderDialog();
    fireEvent.change(await screen.findByLabelText('系统模板'), { target: { value: 'pdd.order@1' } });
    fireEvent.click(await screen.findByRole('button', { name: '调整策略' }));
    fireEvent.change(screen.getByLabelText('回看天数'), { target: { value: '20' } });
    fireEvent.change(screen.getByLabelText('系统模板'), { target: { value: 'jd.order@1' } });

    const confirm = await screen.findByRole('alertdialog', { name: '切换系统模板' });
    expect(within(confirm).getByText(/覆盖当前已调整的采集策略/)).toBeInTheDocument();
    fireEvent.click(within(confirm).getByRole('button', { name: '继续切换' }));
    expect(await screen.findByText(/回看 7 天/)).toBeInTheDocument();
  });

  it('submits typed template payload without playbook_body', async () => {
    const fetchSpy = installFetch();
    const onRegistered = vi.fn();
    renderDialog({ onRegistered });
    await selectTemplateAndOwner();

    fireEvent.click(screen.getByRole('button', { name: '创建并验证' }));
    await waitFor(() => expect(onRegistered).toHaveBeenCalledOnce());

    const registrationCall = fetchSpy.mock.calls.find(
      ([input]) => String(input) === '/api/data-sources/browser-playbook/registrations',
    );
    expect(registrationCall).toBeDefined();
    const payload = JSON.parse(String(registrationCall?.[1]?.body));
    expect(payload).toMatchObject({
      shop_name: '万游',
      template_key: 'pdd.order',
      template_version: 1,
      credentials: { username: 'pdd-user', password: 'pdd-pass' },
      handoff: {
        channel_config_id: 'channel-1',
        owner: { identifier: 'user-1', display_name: '张三' },
      },
    });
    expect(payload).not.toHaveProperty('playbook_body');
    expect(onRegistered).toHaveBeenCalledWith(
      expect.objectContaining({ success: true, verification_sync_job_id: 'job-1' }),
    );
  });
});
