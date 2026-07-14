import type {
  BrowserCollectionRegistrationPayload,
  BrowserCollectionRegistrationResponse,
  BrowserHandoffCandidate,
  BrowserSystemTemplateListItem,
  BrowserTemplateConfiguration,
  CollaborationChannel,
} from './types';

function headers(authToken: string): HeadersInit {
  return {
    Authorization: `Bearer ${authToken}`,
    'Content-Type': 'application/json',
  };
}

async function requestJson<T>(response: Response, fallback: string): Promise<T> {
  const body = (await response.json().catch(() => ({}))) as T & {
    detail?: string;
    error?: string;
    message?: string;
  };
  if (!response.ok) {
    throw new Error(String(body.detail || body.error || body.message || fallback));
  }
  return body;
}

export async function listBrowserCollectionTemplates(
  authToken: string,
): Promise<BrowserSystemTemplateListItem[]> {
  const response = await fetch('/api/data-sources/browser-collection/templates', {
    headers: headers(authToken),
  });
  const body = await requestJson<{ templates?: BrowserSystemTemplateListItem[] }>(
    response,
    '系统模板加载失败',
  );
  return Array.isArray(body.templates) ? body.templates : [];
}

export async function getBrowserTemplateConfiguration(
  authToken: string,
  templateKey: string,
  version: number,
): Promise<BrowserTemplateConfiguration> {
  const response = await fetch(
    `/api/data-sources/browser-collection/templates/${encodeURIComponent(templateKey)}/configuration?version=${version}`,
    { headers: headers(authToken) },
  );
  return requestJson(response, '模板配置加载失败');
}

export async function listEnabledCollaborationChannels(
  authToken: string,
): Promise<CollaborationChannel[]> {
  const response = await fetch('/api/collaboration-channels', { headers: headers(authToken) });
  const body = await requestJson<{ channels?: CollaborationChannel[] }>(
    response,
    '协作通道加载失败',
  );
  return (Array.isArray(body.channels) ? body.channels : []).filter(
    (channel) => channel.is_enabled !== false,
  );
}

export async function searchBrowserHandoffCandidates(
  authToken: string,
  channelId: string,
  query: string,
): Promise<BrowserHandoffCandidate[]> {
  const response = await fetch('/api/data-sources/browser-collection/handoff-candidates/search', {
    method: 'POST',
    headers: headers(authToken),
    body: JSON.stringify({ channel_config_id: channelId, query }),
  });
  const body = await requestJson<{ candidates?: BrowserHandoffCandidate[] }>(
    response,
    '验证码协助人搜索失败',
  );
  return Array.isArray(body.candidates) ? body.candidates : [];
}

export async function registerBrowserCollection(
  authToken: string,
  payload: BrowserCollectionRegistrationPayload,
): Promise<BrowserCollectionRegistrationResponse> {
  const response = await fetch('/api/data-sources/browser-playbook/registrations', {
    method: 'POST',
    headers: headers(authToken),
    body: JSON.stringify(payload),
  });
  return requestJson(response, '浏览器采集任务创建失败');
}
