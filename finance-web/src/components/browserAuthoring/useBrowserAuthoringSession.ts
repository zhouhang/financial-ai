import { useCallback, useEffect, useRef, useState } from 'react';
import type { MutableRefObject } from 'react';

import {
  cancelBrowserAuthoringSession,
  getBrowserAuthoringValidations,
  sendBrowserAuthoringMessage,
} from './api';
import type {
  BrowserAuthoringConnectionStatus,
  BrowserAuthoringFrame,
  BrowserAuthoringMessage,
  BrowserAuthoringSession,
  BrowserAuthoringStreamEvent,
  BrowserAuthoringToolEvent,
  BrowserAuthoringValidation,
} from './types';

const RECONNECT_DELAYS = [500, 1000, 2000, 4000, 8000];
const TERMINAL_STATUSES = new Set(['completed', 'cancelled', 'failed']);
const HYDRATION_STATUSES = new Set(['validating', 'draft_ready', 'ready_to_publish']);

function streamUrl(sessionId: string, streamToken: string): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}/api/browser-template-authoring/sessions/${encodeURIComponent(
    sessionId,
  )}/stream?t=${encodeURIComponent(streamToken)}`;
}

function eventType(type: string): string {
  return type.startsWith('authoring_') ? type.slice('authoring_'.length) : type;
}

function eventId(prefix: string, counter: MutableRefObject<number>): string {
  counter.current += 1;
  return `${prefix}-${counter.current}`;
}

function validationKey(validation: BrowserAuthoringValidation): string {
  return JSON.stringify([
    validation.validation_type,
    validation.browser_profile_reference,
    validation.status,
    validation.failed_step_id || '',
    validation.draft_revision || 0,
  ]);
}

function dedupeValidations(validations: BrowserAuthoringValidation[]): BrowserAuthoringValidation[] {
  const seen = new Set<string>();
  return validations.filter((validation) => {
    const key = validationKey(validation);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function useBrowserAuthoringSession(
  authToken: string,
  initialSession: BrowserAuthoringSession | null,
  streamToken: string,
) {
  const [session, setSession] = useState<BrowserAuthoringSession | null>(initialSession);
  const [connectionStatus, setConnectionStatus] = useState<BrowserAuthoringConnectionStatus>('idle');
  const [frame, setFrame] = useState<BrowserAuthoringFrame | null>(null);
  const [messages, setMessages] = useState<BrowserAuthoringMessage[]>(() =>
    initialSession?.natural_language_goal
      ? [{ id: 'initial-goal', role: 'user', text: initialSession.natural_language_goal }]
      : [],
  );
  const [toolEvents, setToolEvents] = useState<BrowserAuthoringToolEvent[]>([]);
  const [error, setError] = useState('');
  const [resultCandidate, setResultCandidate] = useState<Record<string, unknown> | null>(null);
  const [validations, setValidations] = useState<BrowserAuthoringValidation[]>([]);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const reconnectAttemptRef = useRef(0);
  const stoppedRef = useRef(false);
  const terminalRef = useRef(false);
  const eventCounterRef = useRef(0);
  const hydrationRequestRef = useRef(0);

  const replaceValidations = useCallback((next: BrowserAuthoringValidation[]) => {
    const deduped = dedupeValidations(next);
    setValidations(deduped);
    const latestReplay = [...deduped].reverse().find((item) => item.validation_type === 'replay');
    if (!latestReplay) return;
    if (latestReplay.status === 'success') {
      setSession((current) => (current ? { ...current, status: 'ready_to_publish', error_message: '' } : current));
    } else if (latestReplay.status === 'failed') {
      setSession((current) => (current ? {
        ...current,
        status: 'validation_failed',
        error_message: latestReplay.error_message || '模板验证未通过，请告诉 Agent 需要修复的业务步骤',
      } : current));
    } else {
      setSession((current) => (current ? { ...current, status: 'validating' } : current));
    }
  }, []);

  const hydrateValidations = useCallback(async () => {
    if (!initialSession?.id) return;
    const requestId = hydrationRequestRef.current + 1;
    hydrationRequestRef.current = requestId;
    try {
      const response = await getBrowserAuthoringValidations(authToken, initialSession.id);
      if (hydrationRequestRef.current === requestId) replaceValidations(response.validations || []);
    } catch (hydrateError) {
      if (hydrationRequestRef.current === requestId) {
        setError(hydrateError instanceof Error ? hydrateError.message : '读取模板验证记录失败');
      }
    }
  }, [authToken, initialSession?.id, replaceValidations]);

  useEffect(() => {
    setSession(initialSession);
    setFrame(null);
    setToolEvents([]);
    setError('');
    setResultCandidate(null);
    setValidations([]);
    hydrationRequestRef.current += 1;
    terminalRef.current = TERMINAL_STATUSES.has(initialSession?.status || '');
    setMessages(
      initialSession?.natural_language_goal
        ? [{ id: 'initial-goal', role: 'user', text: initialSession.natural_language_goal }]
        : [],
    );
  }, [initialSession]);

  const sendControl = useCallback((type: 'pause' | 'resume' | 'cancel' | 'takeover' | 'return_control' | 'browser_input', payload?: Record<string, unknown>) => {
    const socket = wsRef.current;
    if (!socket || socket.readyState !== WebSocket.OPEN) return false;
    socket.send(JSON.stringify({ type, ...(payload || {}) }));
    return true;
  }, []);

  useEffect(() => {
    if (!initialSession?.id || !streamToken) {
      setConnectionStatus('idle');
      return undefined;
    }

    stoppedRef.current = false;

    const connect = () => {
      if (stoppedRef.current) return;
      setConnectionStatus(reconnectAttemptRef.current ? 'reconnecting' : 'connecting');
      const socket = new WebSocket(streamUrl(initialSession.id, streamToken));
      wsRef.current = socket;

      socket.onopen = () => {
        reconnectAttemptRef.current = 0;
        setConnectionStatus('connected');
        setError('');
        void hydrateValidations();
      };

      socket.onmessage = (event) => {
        let payload: BrowserAuthoringStreamEvent;
        try {
          payload = JSON.parse(String(event.data || '{}')) as BrowserAuthoringStreamEvent;
        } catch {
          setError('收到无法识别的实时消息');
          return;
        }

        const type = eventType(payload.type || '');
        if (type === 'status') {
          terminalRef.current = TERMINAL_STATUSES.has(payload.status || '');
          setSession((current) =>
            current
              ? {
                  ...current,
                  status: payload.status || current.status,
                  browser_agent_id: payload.browser_agent_id || payload.agent_id || current.browser_agent_id,
                }
              : current,
          );
          return;
        }

        if (type === 'assistant_delta') {
          const delta = payload.text || payload.message || '';
          if (!delta) return;
          setMessages((current) => {
            const latest = current[current.length - 1];
            if (latest?.role === 'assistant') {
              return [...current.slice(0, -1), { ...latest, text: `${latest.text}${delta}` }];
            }
            return [
              ...current,
              { id: eventId('assistant', eventCounterRef), role: 'assistant', text: delta },
            ];
          });
          return;
        }

        if (type === 'tool_started') {
          const tool = payload.tool || payload.tool_name || '未知工具';
          setToolEvents((current) => [
            ...current,
            {
              id: eventId('tool', eventCounterRef),
              tool,
              status: 'running',
              summary: payload.summary,
              occurredAt: Date.now(),
            },
          ]);
          return;
        }

        if (type === 'tool_completed') {
          const tool = payload.tool || payload.tool_name || '未知工具';
          setToolEvents((current) => {
            let runningIndex = -1;
            for (let index = current.length - 1; index >= 0; index -= 1) {
              if (current[index].tool === tool && current[index].status === 'running') {
                runningIndex = index;
                break;
              }
            }
            if (runningIndex < 0) {
              return [
                ...current,
                {
                  id: eventId('tool', eventCounterRef),
                  tool,
                  status: payload.error ? 'failed' : 'completed',
                  summary: payload.summary || payload.error,
                  occurredAt: Date.now(),
                },
              ];
            }
            return current.map((item, index) =>
              index === runningIndex
                ? {
                    ...item,
                    status: payload.error ? 'failed' : 'completed',
                    summary: payload.summary || payload.error || item.summary,
                  }
                : item,
            );
          });
          return;
        }

        if (type === 'frame') {
          setFrame({
            frame_id: Number(payload.frame_id || 0),
            mime: payload.mime || 'image/jpeg',
            width: Number(payload.width || 0),
            height: Number(payload.height || 0),
            data: payload.data || '',
          });
          return;
        }

        if (type === 'result_candidate') {
          setResultCandidate(payload.result_contract || null);
          setSession((current) => (
            current && !HYDRATION_STATUSES.has(current.status)
              ? { ...current, status: 'result_review' }
              : current
          ));
          return;
        }

        if (type === 'validation_result' && payload.validation_type && payload.browser_profile_reference) {
          const validation: BrowserAuthoringValidation = {
            validation_type: payload.validation_type!,
            browser_profile_reference: payload.browser_profile_reference!,
            status: payload.status === 'success' ? 'success' : payload.status === 'running' ? 'running' : 'failed',
            result_summary: payload.result_summary,
            failed_step_id: payload.failed_step_id,
            error_message: payload.error_message,
            draft_revision: payload.draft_revision,
          };
          setValidations((current) => dedupeValidations([...current, validation]));
          if (validation.validation_type === 'replay') {
            if (validation.status === 'success') {
              setSession((current) => (current ? { ...current, status: 'ready_to_publish', error_message: '' } : current));
            } else if (validation.status === 'failed') {
              setSession((current) => (current ? {
                ...current,
                status: 'validation_failed',
                error_message: validation.error_message || '模板验证未通过，请告诉 Agent 需要修复的业务步骤',
              } : current));
            } else {
              setSession((current) => (current ? { ...current, status: 'validating' } : current));
            }
          }
          return;
        }

        if (type === 'error') {
          const message = payload.error || payload.message || '浏览器模板制作发生错误';
          terminalRef.current = true;
          setError(message);
          setSession((current) => (current ? { ...current, status: 'failed', error_message: message } : current));
        }
      };

      socket.onerror = () => setError('实时连接暂时不可用，正在重试');
      socket.onclose = () => {
        if (wsRef.current === socket) wsRef.current = null;
        if (stoppedRef.current || terminalRef.current) {
          setConnectionStatus('closed');
          return;
        }
        const attempt = Math.min(reconnectAttemptRef.current, RECONNECT_DELAYS.length - 1);
        const delay = RECONNECT_DELAYS[attempt];
        reconnectAttemptRef.current += 1;
        setConnectionStatus('reconnecting');
        reconnectTimerRef.current = window.setTimeout(connect, delay);
      };
    };

    connect();
    return () => {
      stoppedRef.current = true;
      if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, [hydrateValidations, initialSession?.id, streamToken]);

  useEffect(() => {
    if (HYDRATION_STATUSES.has(session?.status || '')) void hydrateValidations();
  }, [hydrateValidations, session?.status]);

  const pause = useCallback(() => {
    if (sendControl('pause')) {
      setSession((current) => (current ? { ...current, status: 'paused' } : current));
    }
  }, [sendControl]);

  const resume = useCallback(() => {
    if (sendControl('resume')) {
      setSession((current) => (current ? { ...current, status: 'running' } : current));
    }
  }, [sendControl]);

  const takeover = useCallback(() => sendControl('takeover'), [sendControl]);
  const returnControl = useCallback(() => sendControl('return_control'), [sendControl]);
  const sendBrowserInput = useCallback((input: Record<string, unknown>) => sendControl('browser_input', { input }), [sendControl]);

  const cancel = useCallback(async () => {
    if (!session?.id) return;
    sendControl('cancel');
    await cancelBrowserAuthoringSession(authToken, session.id);
    terminalRef.current = true;
    setSession((current) => (current ? { ...current, status: 'cancelled' } : current));
  }, [authToken, sendControl, session?.id]);

  const sendMessage = useCallback(
    async (message: string) => {
      if (!session?.id) return;
      setMessages((current) => [
        ...current,
        { id: eventId('user', eventCounterRef), role: 'user', text: message },
      ]);
      await sendBrowserAuthoringMessage(authToken, session.id, message);
    },
    [authToken, session?.id],
  );

  return {
    session,
    connectionStatus,
    frame,
    messages,
    toolEvents,
    error,
    resultCandidate,
    validations,
    replaceValidations,
    hydrateValidations,
    pause,
    resume,
    takeover,
    returnControl,
    sendBrowserInput,
    cancel,
    sendMessage,
  };
}
