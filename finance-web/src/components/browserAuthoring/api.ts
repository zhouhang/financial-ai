import type {
  BrowserAuthoringValidationsResponse,
  CreateBrowserAuthoringSessionResponse,
  GetBrowserAuthoringSessionResponse,
} from './types';

interface ErrorPayload {
  detail?: string;
  error?: string;
  message?: string;
}

const CREATE_SESSION_TIMEOUT_MS = 30_000;

export class BrowserAuthoringCreateTimeoutError extends Error {
  constructor() {
    super('连接 browser-agent 超时，请检查本地采集端后重试');
    this.name = 'BrowserAuthoringCreateTimeoutError';
  }
}

async function fetchCreateSession(init: RequestInit): Promise<Response> {
  const controller = new AbortController();
  let timeoutId: number | undefined;
  const timeout = new Promise<never>((_resolve, reject) => {
    timeoutId = window.setTimeout(() => {
      controller.abort();
      reject(new BrowserAuthoringCreateTimeoutError());
    }, CREATE_SESSION_TIMEOUT_MS);
  });
  try {
    return await Promise.race([
      fetch('/api/browser-template-authoring/sessions', { ...init, signal: controller.signal }),
      timeout,
    ]);
  } finally {
    if (timeoutId !== undefined) window.clearTimeout(timeoutId);
  }
}

function headers(authToken: string): HeadersInit {
  return {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${authToken}`,
  };
}

async function readResponse<T>(response: Response, fallback: string): Promise<T> {
  const payload = (await response.json().catch(() => ({}))) as T & ErrorPayload;
  if (!response.ok) {
    throw new Error(payload.detail || payload.error || payload.message || fallback);
  }
  return payload;
}

export async function createBrowserAuthoringSession(
  authToken: string,
  naturalLanguageGoal: string,
  options: { mode?: 'create' | 'regenerate'; templateKey?: string; baseTemplateVersion?: number; browserProfileReference?: string } = {},
): Promise<CreateBrowserAuthoringSessionResponse> {
  const response = await fetchCreateSession({
    method: 'POST',
    headers: headers(authToken),
    body: JSON.stringify({
      natural_language_goal: naturalLanguageGoal,
      mode: options.mode || 'create',
      template_key: options.templateKey || '',
      base_template_version: options.baseTemplateVersion,
      browser_profile_reference: options.browserProfileReference || '',
    }),
  });
  return readResponse<CreateBrowserAuthoringSessionResponse>(response, '浏览器模板制作会话创建失败');
}

export async function cancelBrowserAuthoringSession(
  authToken: string,
  sessionId: string,
): Promise<void> {
  const response = await fetch(
    `/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}/cancel`,
    { method: 'POST', headers: headers(authToken) },
  );
  await readResponse<Record<string, unknown>>(response, '取消浏览器模板制作失败');
}

export async function sendBrowserAuthoringMessage(
  authToken: string,
  sessionId: string,
  message: string,
): Promise<void> {
  const response = await fetch(
    `/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}/messages`,
    {
      method: 'POST',
      headers: headers(authToken),
      body: JSON.stringify({ message }),
    },
  );
  await readResponse<Record<string, unknown>>(response, '消息发送失败');
}

export async function confirmBrowserAuthoringResult(
  authToken: string,
  sessionId: string,
  resultContract: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  const response = await fetch(
    `/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}/confirm-result`,
    {
      method: 'POST',
      headers: headers(authToken),
      body: JSON.stringify({ result_contract: resultContract }),
    },
  );
  return readResponse<Record<string, unknown>>(response, '确认结果并生成 Playbook 失败');
}

export async function startBrowserAuthoringReplay(authToken: string, sessionId: string): Promise<Record<string, unknown>> {
  const response = await fetch(`/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}/start-replay`, {
    method: 'POST', headers: headers(authToken), body: JSON.stringify({}),
  });
  return readResponse<Record<string, unknown>>(response, '启动模板验证失败');
}

export async function getBrowserAuthoringValidations(
  authToken: string,
  sessionId: string,
): Promise<BrowserAuthoringValidationsResponse> {
  const response = await fetch(
    `/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}/validations`,
    { headers: headers(authToken) },
  );
  return readResponse<BrowserAuthoringValidationsResponse>(response, '读取模板验证记录失败');
}

export async function getBrowserAuthoringSession(
  authToken: string,
  sessionId: string,
): Promise<GetBrowserAuthoringSessionResponse> {
  const response = await fetch(
    `/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}`,
    { headers: headers(authToken) },
  );
  return readResponse<GetBrowserAuthoringSessionResponse>(response, '读取模板制作会话失败');
}

export async function publishBrowserAuthoringTemplate(authToken: string, sessionId: string): Promise<Record<string, unknown>> {
  const response = await fetch(`/api/browser-template-authoring/sessions/${encodeURIComponent(sessionId)}/publish`, {
    method: 'POST', headers: headers(authToken),
  });
  return readResponse<Record<string, unknown>>(response, '发布系统模板失败');
}

export async function getBrowserTemplateLifecycle(authToken: string, templateKey: string): Promise<Record<string, unknown>> {
  const response = await fetch(`/api/browser-template-authoring/templates/${encodeURIComponent(templateKey)}/lifecycle`, { headers: headers(authToken) });
  return readResponse<Record<string, unknown>>(response, '读取模板生命周期失败');
}

export async function rollbackBrowserTemplateBatch(authToken: string, templateKey: string, batchId: string): Promise<Record<string, unknown>> {
  const response = await fetch(`/api/browser-template-authoring/templates/${encodeURIComponent(templateKey)}/rollback/${encodeURIComponent(batchId)}`, { method: 'POST', headers: headers(authToken) });
  return readResponse<Record<string, unknown>>(response, '回滚模板失败');
}
