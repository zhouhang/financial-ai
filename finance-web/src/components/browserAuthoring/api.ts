import type { CreateBrowserAuthoringSessionResponse } from './types';

interface ErrorPayload {
  detail?: string;
  error?: string;
  message?: string;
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
): Promise<CreateBrowserAuthoringSessionResponse> {
  const response = await fetch('/api/browser-template-authoring/sessions', {
    method: 'POST',
    headers: headers(authToken),
    body: JSON.stringify({ natural_language_goal: naturalLanguageGoal, mode: 'create' }),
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
