import type { EnterpriseAiStage, EnterpriseAiStreamEvent } from './types';
import type { MessageAttachment } from '../types';

export interface EnterpriseAiStreamOptions {
  authToken: string;
  chatSessionId?: string;
  message: string;
  attachments?: MessageAttachment[];
  signal?: AbortSignal;
  onEvent(event: EnterpriseAiStreamEvent): void;
  onError(error: Error): void;
  onDone(): void;
}

const STREAM_URL = '/api/enterprise-ai/chat/stream';

const EVENT_TYPES = new Set(['stage', 'assistant_delta', 'artifact', 'trace', 'done', 'error']);
const STAGES = new Set<EnterpriseAiStage>([
  'understanding',
  'planning',
  'querying',
  'coding',
  'running',
  'summarizing',
  'done',
  'error',
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function normalizeStreamEvent(value: unknown): EnterpriseAiStreamEvent | null {
  if (!isRecord(value) || typeof value.type !== 'string' || !EVENT_TYPES.has(value.type)) {
    return null;
  }
  if (typeof value.stage === 'string' && !STAGES.has(value.stage as EnterpriseAiStage)) {
    return null;
  }
  return value as unknown as EnterpriseAiStreamEvent;
}

export function parseEnterpriseAiNdjsonChunk(chunk: string): EnterpriseAiStreamEvent[] {
  return chunk
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const event = normalizeStreamEvent(JSON.parse(line));
      if (!event) {
        throw new Error('收到无法识别的分析响应。');
      }
      return event;
    });
}

async function readErrorMessage(response: Response): Promise<string> {
  try {
    const payload = await response.json();
    if (typeof payload?.message === 'string' && payload.message.trim()) {
      return payload.message.trim();
    }
    if (typeof payload?.detail === 'string' && payload.detail.trim()) {
      return payload.detail.trim();
    }
    if (typeof payload?.detail?.message === 'string' && payload.detail.message.trim()) {
      return payload.detail.message.trim();
    }
  } catch {
    // Fall through to the generic message below.
  }
  return '企业 AI 助手暂时不可用，请稍后重试。';
}

export async function streamEnterpriseAiChat(options: EnterpriseAiStreamOptions): Promise<void> {
  const { authToken, chatSessionId, message, attachments, signal, onEvent, onError, onDone } = options;
  let doneCalled = false;

  const finish = () => {
    if (doneCalled) return;
    doneCalled = true;
    onDone();
  };

  try {
    const response = await fetch(STREAM_URL, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${authToken}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        chatSessionId,
        message,
        ...(attachments?.length ? { attachments } : {}),
      }),
      signal,
    });

    if (!response.ok) {
      onError(new Error(await readErrorMessage(response)));
      return;
    }

    if (!response.body) {
      onError(new Error('当前浏览器不支持流式响应。'));
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? '';

      for (const event of parseEnterpriseAiNdjsonChunk(lines.join('\n'))) {
        onEvent(event);
        if (event.type === 'done') {
          finish();
        }
      }
    }

    buffer += decoder.decode();
    if (buffer.trim()) {
      for (const event of parseEnterpriseAiNdjsonChunk(buffer)) {
        onEvent(event);
        if (event.type === 'done') {
          finish();
        }
      }
    }

    finish();
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      return;
    }
    onError(error instanceof Error ? error : new Error('分析请求失败，请稍后重试。'));
  }
}
